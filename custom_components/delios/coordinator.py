"""Delios coordinator."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.binary_sensor import DOMAIN as BINARY_SENSOR_DOMAIN
from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.components.sensor import (
    RestoreSensor,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
)
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

from .client import DeliosClient, InvalidAttribute, UnauthorizedClient
from .const import DOMAIN, SYSTEM_UPDATE_INTERVAL
from .entity import SENSORS, SETTINGS, DeliosEntityType, DeliosInverterAttribute
from .inverter import DeliosInverter

_LOGGER = logging.getLogger(__name__)

ENTITY_ID_SENSOR_FORMAT = SENSOR_DOMAIN + ".{}_{}"
ENTITY_ID_BINARY_SENSOR_FORMAT = BINARY_SENSOR_DOMAIN + ".{}_{}"

# Longest gap between two power readings still integrated into the energy
ENERGY_MAX_GAP = timedelta(minutes=10)


class DeliosBinarySensor(CoordinatorEntity, BinarySensorEntity):
    """Delios inverter binary sensor."""

    def __init__(
        self, coordinator: DeliosCoordinator, attribute: DeliosInverterAttribute
    ) -> None:
        """Initializebinary sensor."""

        super().__init__(coordinator, context=attribute)
        self._attribute = attribute
        inverter = self.coordinator.inverter
        self.entity_id = ENTITY_ID_BINARY_SENSOR_FORMAT.format(
            slugify(inverter.name), attribute.key
        )
        self.entity_description = BinarySensorEntityDescription(
            key=attribute.key,
            name=attribute.name,
            device_class=attribute.device_class,
        )
        self._attr_unique_id = f"{inverter.unique_id}-{attribute.key}"
        self._attr_device_info = DeviceInfo(
            name=inverter.name,
            identifiers={(DOMAIN, inverter.unique_id)},
            manufacturer="Delios",
            model=inverter.model,
        )
        if self.coordinator.data:
            self._attr_is_on = self._attribute.value(self.coordinator.data)
            self._internal_attributes = {
                attribute: value(self.coordinator.data)
                for attribute, value in self._attribute.attributes.items()
            }

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return attributes of sensor."""

        return self._internal_attributes

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""

        try:
            self._attr_is_on = self._attribute.value(self.coordinator.data)
            self._internal_attributes = {
                attribute: value(self.coordinator.data)
                for attribute, value in self._attribute.attributes.items()
            }
            self.async_write_ha_state()
        except KeyError:
            pass


class DeliosSensor(CoordinatorEntity, SensorEntity):
    """Delios inverter sensor."""

    def __init__(
        self, coordinator: DeliosCoordinator, attribute: DeliosInverterAttribute
    ) -> None:
        """Initialize sensor."""

        super().__init__(coordinator, context=attribute)
        self._attribute = attribute
        self._internal_value = None
        inverter = self.coordinator.inverter
        self.entity_id = ENTITY_ID_SENSOR_FORMAT.format(
            slugify(inverter.name), attribute.key
        )
        self.entity_description = SensorEntityDescription(
            key=attribute.key,
            name=attribute.name,
            state_class=attribute.state_class,
            device_class=attribute.device_class,
            native_unit_of_measurement=attribute.unit_of_measurement,
            suggested_display_precision=attribute.suggested_display_precision,
        )
        self._attr_unique_id = f"{inverter.unique_id}-{attribute.key}"
        self._attr_device_info = DeviceInfo(
            name=inverter.name,
            identifiers={(DOMAIN, inverter.unique_id)},
            manufacturer="Delios",
            model=inverter.model,
        )
        if self.coordinator.data:
            self._internal_value = self._attribute.value(self.coordinator.data)
            self._internal_attributes = {
                attribute: value(self.coordinator.data)
                for attribute, value in self._attribute.attributes.items()
            }

    @property
    def native_value(self) -> str | int | None:
        """Return value of sensor."""

        return self._internal_value

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return attributes of sensor."""

        return self._internal_attributes

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""

        try:
            self._internal_value = self._attribute.value(self.coordinator.data)
            self._internal_attributes = {
                attribute: value(self.coordinator.data)
                for attribute, value in self._attribute.attributes.items()
            }
            self.async_write_ha_state()
        except KeyError:
            pass


class DeliosEnergySensor(DeliosSensor, RestoreSensor):
    """Delios energy sensor integrating a power (W) over time into kWh."""

    def __init__(
        self, coordinator: DeliosCoordinator, attribute: DeliosInverterAttribute
    ) -> None:
        """Initialize energy sensor."""

        super().__init__(coordinator, attribute)
        self._energy = 0.0
        self._last_power: float | None = None
        self._last_update: datetime | None = None

    @property
    def native_value(self) -> float:
        """Return the accumulated energy."""

        return self._energy

    async def async_added_to_hass(self) -> None:
        """Restore the accumulated energy."""

        await super().async_added_to_hass()
        last_data = await self.async_get_last_sensor_data()
        if last_data is not None and last_data.native_value is not None:
            try:
                self._energy = float(last_data.native_value)
            except (TypeError, ValueError):
                self._energy = 0.0
        self._integrate()

    def _power(self) -> float | None:
        """Return the current power, if available."""

        try:
            return self._attribute.value(self.coordinator.data)
        except (KeyError, TypeError, ValueError, InvalidAttribute):
            return None

    def _integrate(self) -> None:
        """Add the energy since the last reading using the trapezoidal rule."""

        now = dt_util.utcnow()
        power = self._power()
        if (
            power is not None
            and self._last_power is not None
            and self._last_update is not None
            and now - self._last_update <= ENERGY_MAX_GAP
        ):
            hours = (now - self._last_update).total_seconds() / 3600
            self._energy += (power + self._last_power) / 2 * hours / 1000
        self._last_power = power
        self._last_update = now if power is not None else None

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""

        self._integrate()
        self.async_write_ha_state()


class DeliosCoordinator(DataUpdateCoordinator):
    """Delios coordinator."""

    def __init__(self, hass: HomeAssistant, inverter: DeliosInverter) -> None:
        """Initialize coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name="Delios",
            update_interval=timedelta(seconds=inverter.scan_interval),
        )
        self._inverter = inverter
        self._client = None

    @property
    def inverter(self) -> DeliosInverter:
        """Return inverter."""
        return self._inverter

    @property
    def entities(self) -> list[DeliosSensor]:
        """Return coordinator entities."""
        return []

    async def setup(self) -> None:
        """Configure coordinator client."""
        self._client = DeliosClient(self.hass, self._inverter.host)
        await self._client.login(self._inverter.username, self._inverter.password)

    # Run a request, logging in again once when the token is missing or expired
    async def _request(self, name: str, request) -> Any:
        """Run a client request, retrying once after a new login."""
        try:
            return await request()
        except UnauthorizedClient:
            pass
        if await self._client.login(self._inverter.username, self._inverter.password):
            try:
                return await request()
            except UnauthorizedClient:
                pass
        _LOGGER.error("Unable to retreive %s data", name)
        return None

    def add_entities(
        self,
        async_add_entities: AddEntitiesCallback,
        attribute_type: DeliosEntityType,
    ) -> None:
        """Add entities."""
        if self.entities:
            entities = []
            for entity in self.entities:
                if entity.type == attribute_type:
                    if entity.type == DeliosEntityType.SENSOR:
                        self.hass.data[DOMAIN][self._inverter.unique_id][SENSOR_DOMAIN][
                            entity.key
                        ] = (DeliosEnergySensor if entity.integrate else DeliosSensor)(
                            self, entity
                        )
                        entities.append(
                            self.hass.data[DOMAIN][self._inverter.unique_id][
                                SENSOR_DOMAIN
                            ][entity.key]
                        )
                    elif entity.type == DeliosEntityType.BINARY_SENSOR:
                        self.hass.data[DOMAIN][self._inverter.unique_id][
                            BINARY_SENSOR_DOMAIN
                        ][entity.key] = DeliosBinarySensor(self, entity)
                        entities.append(
                            self.hass.data[DOMAIN][self._inverter.unique_id][
                                BINARY_SENSOR_DOMAIN
                            ][entity.key]
                        )
            async_add_entities(entities)


class DeliosSensorsCoordinator(DeliosCoordinator):
    """Sensors coordinator."""

    @property
    def entities(self) -> list[DeliosSensor]:
        """Return coordinator entities."""
        return SENSORS

    async def _async_update_data(self):
        """Fetch data from API endpoint."""
        data: dict[str, Any] = {
            "sensors": None,
            "parameters": None,
            "alarms": None,
        }
        # sensors
        data["sensors"] = await self._request("sensors", self._client.sensors)
        # parameters
        data["parameters"] = await self._request("parameters", self._client.parameters)
        # alarms
        data["alarms"] = await self._request("alarms", self._client.alarms)
        # return
        return data


class DeliosSystemCoordinator(DeliosCoordinator):
    """System coordinator."""

    def __init__(self, hass: HomeAssistant, inverter: DeliosInverter) -> None:
        """Initialize System coordinator."""
        super().__init__(hass, inverter)
        self.update_interval = timedelta(seconds=SYSTEM_UPDATE_INTERVAL)

    @property
    def entities(self) -> list[DeliosSensor]:
        """Return coordinator entities."""
        return SETTINGS

    async def _async_update_data(self):
        """Fetch data from API endpoint."""
        data: dict[str, Any] = {
            "status": None,
            "totalizer": None,
            "alarms": None,
        }
        # status
        data["status"] = await self._request("status", self._client.status)
        # totalizer
        data["totalizer"] = await self._request("totalizer", self._client.totalizer)
        # firmware
        data["firmware"] = await self._request("firmware", self._client.firmware)
        # return
        return data
