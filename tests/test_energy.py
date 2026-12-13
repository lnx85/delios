"""Tests for the energy dashboard sensors."""

from datetime import timedelta
from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.util import dt as dt_util

from custom_components.delios.client import SensorsData
from custom_components.delios.coordinator import (
    DeliosEnergySensor,
    DeliosSensor,
    DeliosSensorsCoordinator,
)
from custom_components.delios.entity import SENSORS, SETTINGS
from custom_components.delios.inverter import DeliosInverter

EXISTING_KEYS = {
    "battery_power",
    "grid_power",
    "photovoltaic_power",
    "house_power",
    "photovoltaic_energy_total",
    "buyed_energy_total",
    "injected_energy_total",
    "self_consumed_energy_total",
}


def sensors_data(**values):
    """Return coordinator data with the given sensor values (kW)."""
    return {
        "sensors": SensorsData(
            {
                "variables": [
                    {"ctrl_name": name, "value": str(value)}
                    for name, value in values.items()
                ]
            }
        )
    }


def attribute(key):
    """Return the sensor attribute with the given key."""
    return next(sensor for sensor in SENSORS + SETTINGS if sensor.key == key)


@pytest.fixture
def coordinator(hass):
    """Return a sensors coordinator with no data."""
    coordinator = DeliosSensorsCoordinator(
        hass, DeliosInverter(name="test", username="user", password="pass")
    )
    coordinator.data = None
    return coordinator


def energy_sensor(coordinator, key):
    """Return an energy sensor ready to receive updates."""
    sensor = DeliosEnergySensor(coordinator, attribute(key))
    sensor.async_write_ha_state = Mock()
    return sensor


def test_existing_sensors_unchanged():
    """The previous sensors keep their key, unit and source."""
    keys = [sensor.key for sensor in SENSORS + SETTINGS]
    assert len(keys) == len(set(keys))
    assert EXISTING_KEYS <= set(keys)
    for key in EXISTING_KEYS:
        assert not attribute(key).integrate
    assert attribute("grid_power").unit_of_measurement == "W"
    assert attribute("grid_power").value(sensors_data(PowerGrid=-1.5)) == -1500


@pytest.mark.parametrize(
    ("key", "values", "expected"),
    [
        ("battery_charge_power", {"PowerBatt": -2}, 2000),
        ("battery_charge_power", {"PowerBatt": 2}, 0),
        ("battery_discharge_power", {"PowerBatt": 2}, 2000),
        ("battery_discharge_power", {"PowerBatt": -2}, 0),
        ("buyed_power", {"PowerGrid": 1.5}, 1500),
        ("buyed_power", {"PowerGrid": -1.5}, 0),
        ("injected_power", {"PowerGrid": -1.5}, 1500),
        ("injected_power", {"PowerGrid": 1.5}, 0),
        ("photovoltaic_energy", {"PowerPV": 3}, 3000),
    ],
)
def test_power_flows(key, values, expected):
    """Each flow reads one direction of the signed power, in watts."""
    assert attribute(key).value(sensors_data(**values)) == expected


def test_power_flow_without_data():
    """No sensors data gives no value."""
    assert attribute("buyed_power").value({"sensors": None}) is None


def test_energy_sensors():
    """Energy sensors are integrated kWh totals for the Energy dashboard."""
    for key in (
        "photovoltaic_energy",
        "buyed_energy",
        "injected_energy",
        "battery_charge_energy",
        "battery_discharge_energy",
    ):
        sensor = attribute(key)
        assert sensor.integrate
        assert sensor.unit_of_measurement == "kWh"
        assert sensor.state_class == "total_increasing"


def test_add_entities(coordinator):
    """Integrated attributes become energy sensors, the others plain sensors."""
    coordinator.hass.data["delios"] = {coordinator.inverter.unique_id: {"sensor": {}}}
    add_entities = Mock()
    coordinator.add_entities(add_entities, attribute("buyed_energy").type)
    entities = {
        entity.entity_description.key: entity
        for entity in add_entities.call_args.args[0]
    }
    assert type(entities["buyed_energy"]) is DeliosEnergySensor
    assert type(entities["buyed_power"]) is DeliosSensor


def test_integration(coordinator):
    """Power is integrated with the trapezoidal rule."""
    sensor = energy_sensor(coordinator, "buyed_energy")
    now = dt_util.utcnow()
    with patch("custom_components.delios.coordinator.dt_util.utcnow") as utcnow:
        for minutes, power in ((0, 1), (5, 2), (10, 2)):
            utcnow.return_value = now + timedelta(minutes=minutes)
            coordinator.data = sensors_data(PowerGrid=power)
            sensor._handle_coordinator_update()
    assert sensor.native_value == pytest.approx(1.5 / 12 + 2 / 12)
    assert sensor.async_write_ha_state.call_count == 3


def test_integration_skips_gaps(coordinator):
    """Missing data and long gaps restart the integration."""
    sensor = energy_sensor(coordinator, "buyed_energy")
    now = dt_util.utcnow()
    with patch("custom_components.delios.coordinator.dt_util.utcnow") as utcnow:
        for minutes, data in (
            (0, sensors_data(PowerGrid=1)),
            (1, {"sensors": None}),
            (2, sensors_data(PowerGrid=1)),
            (30, sensors_data(PowerGrid=1)),
            (31, sensors_data()),
        ):
            utcnow.return_value = now + timedelta(minutes=minutes)
            coordinator.data = data
            sensor._handle_coordinator_update()
    assert sensor.native_value == 0


@pytest.mark.parametrize(("state", "expected"), [("12.5", 12.5), ("abc", 0), (None, 0)])
async def test_restore(coordinator, state, expected):
    """The accumulated energy is restored after a restart."""
    sensor = energy_sensor(coordinator, "photovoltaic_energy")
    last_data = None if state is None else Mock(native_value=state)
    with (
        patch(
            "custom_components.delios.coordinator.CoordinatorEntity.async_added_to_hass",
            AsyncMock(),
        ),
        patch.object(
            DeliosEnergySensor,
            "async_get_last_sensor_data",
            AsyncMock(return_value=last_data),
        ),
    ):
        await sensor.async_added_to_hass()
    assert sensor.native_value == expected
