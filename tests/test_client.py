"""Tests for the Delios client."""

import asyncio

import aiohttp
import pytest

from custom_components.delios.client import (
    AccessToken,
    AlarmsData,
    DeliosClient,
    FirmwareData,
    InvalidAttribute,
    ParametersData,
    SensorsData,
    StatusData,
    TotalizerData,
    UnauthorizedClient,
)

from . import REAL_LOGIN

HOST = "inverter.local"
BASE_URL = f"http://{HOST}/"
API_URL = f"http://{HOST}/api/v1/"
TOKEN = {"api_key": "key", "expire": 3600, "level": 1, "username": "user"}


def authorized_client(hass) -> DeliosClient:
    """Return a client that already holds a token."""
    client = DeliosClient(hass, HOST)
    client._token = AccessToken(api_key="key")
    return client


async def test_validate_ok(hass, aioclient_mock):
    """A reachable web server is valid."""
    aioclient_mock.get(BASE_URL, status=200)
    assert await DeliosClient(hass, HOST).validate() is True


async def test_validate_bad_status(hass, aioclient_mock):
    """A non 200 answer is not valid."""
    aioclient_mock.get(BASE_URL, status=404)
    assert await DeliosClient(hass, HOST).validate() is False


@pytest.mark.parametrize(
    "exc", [asyncio.TimeoutError(), aiohttp.ClientError("unreachable")]
)
async def test_validate_errors(hass, aioclient_mock, exc):
    """Network errors make the host invalid."""
    aioclient_mock.get(BASE_URL, exc=exc)
    assert await DeliosClient(hass, HOST).validate() is False


async def test_login_ok(hass, aioclient_mock):
    """A successful login stores the token used by the next requests."""
    aioclient_mock.get(f"{API_URL}token", json=TOKEN)
    aioclient_mock.get(f"{API_URL}system/status", json={"usb": 0, "wifi": 1, "lan": 0})
    client = DeliosClient(hass, HOST)
    assert await REAL_LOGIN(client, "user", "pass") is True
    assert client._token == AccessToken(
        api_key="key", expire=3600, level=1, username="user"
    )
    await client.status()
    assert aioclient_mock.mock_calls[-1][3] == {"x-access-token": "key"}


async def test_login_rejected(hass, aioclient_mock):
    """Wrong credentials leave the client without a token."""
    aioclient_mock.get(f"{API_URL}token", status=401)
    client = DeliosClient(hass, HOST)
    assert await REAL_LOGIN(client, "user", "wrong") is False
    assert client._token is None


@pytest.mark.parametrize(
    "exc", [asyncio.TimeoutError(), aiohttp.ClientError("unreachable")]
)
async def test_login_errors(hass, aioclient_mock, exc):
    """Network errors make the login fail."""
    aioclient_mock.get(f"{API_URL}token", exc=exc)
    assert await REAL_LOGIN(DeliosClient(hass, HOST), "user", "pass") is False


async def test_request_without_token(hass):
    """A request before the login is unauthorized."""
    client = DeliosClient(hass, HOST)
    with pytest.raises(UnauthorizedClient):
        await client.sensors()


async def test_request_expired_token(hass, aioclient_mock):
    """A 401 answer means the token has expired."""
    aioclient_mock.get(f"{API_URL}dashboard", status=401)
    client = authorized_client(hass)
    with pytest.raises(UnauthorizedClient):
        await client.sensors()


@pytest.mark.parametrize(
    "method",
    ["sensors", "status", "parameters", "totalizer", "firmware", "alarms"],
)
async def test_request_server_error(hass, aioclient_mock, method):
    """Any other error answer returns no data."""
    aioclient_mock.get(f"{API_URL}dashboard", status=500)
    aioclient_mock.get(f"{API_URL}system/status", status=500)
    aioclient_mock.get(f"{API_URL}info/system", status=500)
    aioclient_mock.get(f"{API_URL}info/totalizer", status=500)
    aioclient_mock.get(f"{API_URL}info/firmware", status=500)
    aioclient_mock.get(f"{API_URL}alarms", status=500)
    assert await getattr(authorized_client(hass), method)() is None


async def test_sensors(hass, aioclient_mock):
    """Dashboard variables are read by control name."""
    aioclient_mock.get(
        f"{API_URL}dashboard",
        json={"variables": [{"ctrl_name": "GridVoltage", "value": "232.7"}]},
    )
    data = await authorized_client(hass).sensors()
    assert isinstance(data, SensorsData)
    assert data.get("GridVoltage") == 232.7
    with pytest.raises(InvalidAttribute) as err:
        data.get("Missing")
    assert err.value.name == "Missing"
    assert err.value.message == "Invalid attribute (Missing)"


async def test_parameters(hass, aioclient_mock):
    """System info variables are read by control name."""
    aioclient_mock.get(
        f"{API_URL}info/system",
        json={"variables": [{"ctrl_name": "BattCapacity", "value": "10"}]},
    )
    data = await authorized_client(hass).parameters()
    assert isinstance(data, ParametersData)
    assert data.get("BattCapacity") == 10.0
    with pytest.raises(InvalidAttribute):
        data.get("Missing")


async def test_status(hass, aioclient_mock):
    """System status flags are converted to booleans."""
    aioclient_mock.get(
        f"{API_URL}system/status", json={"usb": "none", "wifi": "1", "lan": "0"}
    )
    data = await authorized_client(hass).status()
    assert isinstance(data, StatusData)
    assert (data.usb, data.wifi, data.lan) == ("none", True, False)


async def test_totalizer(hass, aioclient_mock):
    """Energy totals are converted to floats."""
    aioclient_mock.get(
        f"{API_URL}info/totalizer",
        json={
            "totalizers": {
                "TotalEnergyPV": "9927.005",
                "TotalEnergyBuyed": "100",
                "TotalEnergyInjected": "200",
                "TotalEnergySelfConsumed": "300",
            }
        },
    )
    data = await authorized_client(hass).totalizer()
    assert isinstance(data, TotalizerData)
    assert (data.photovoltaic, data.buyed, data.injected, data.self_consumed) == (
        9927.005,
        100.0,
        200.0,
        300.0,
    )


async def test_firmware(hass, aioclient_mock):
    """Firmware versions are read by control name."""
    aioclient_mock.get(
        f"{API_URL}info/firmware",
        json={
            "variables": [
                {"ctrl_name": "MachineFW", "value": "1"},
                {"ctrl_name": "INVacFW", "value": "2"},
                {"ctrl_name": "INVpvFW", "value": "3"},
                {"ctrl_name": "INVbattFW", "value": "4"},
                {"ctrl_name": "firmware", "value": "1.2.3"},
                {"ctrl_name": "Other", "value": "5"},
            ]
        },
    )
    data = await authorized_client(hass).firmware()
    assert isinstance(data, FirmwareData)
    assert (data.machine, data.grid, data.photovoltaic, data.battery) == (1, 2, 3, 4)
    assert data.firmware == "1.2.3"


async def test_alarms(hass, aioclient_mock):
    """Alarms are parsed and the most recent one comes first."""
    aioclient_mock.get(
        f"{API_URL}alarms",
        json={
            "variables": [],
            "alarms": [
                {"desc": "E024", "timestamp": 1765460000000},
                {"desc": " E004 ", "timestamp": 1765460453235},
                {"desc": "Battery Balanc.", "timestamp": 1765400000000},
            ],
        },
    )
    data = await authorized_client(hass).alarms()
    assert isinstance(data, AlarmsData)
    assert [alarm["code"] for alarm in data.alarms] == [
        "E004",
        "E024",
        "Battery Balanc.",
    ]
    assert data.last_alarm_code == "E004"
    assert data.last_alarm_description == "High current C"
    assert data.last_alarm_date.isoformat() == "2025-12-11T13:40:53.235000+00:00"
    assert data.alarms[2]["description"] == "Unknown error"


def test_alarms_skip_invalid_entries():
    """Malformed and hidden entries are ignored."""
    data = AlarmsData(
        {
            "alarms": [
                {"timestamp": 1765460000000},
                {"desc": "E004"},
                {"desc": "E004", "timestamp": "not a number"},
                {"desc": "E004", "timestamp": None},
                {"desc": "  ", "timestamp": 1765460000000},
                {"desc": "Code 12", "timestamp": 1765460000000},
                {"desc": "E024", "timestamp": "1765460000000"},
            ]
        }
    )
    assert [alarm["code"] for alarm in data.alarms] == ["E024"]


@pytest.mark.parametrize("payload", [{}, {"alarms": None}, {"alarms": {}}])
def test_alarms_missing(payload):
    """Without an alarm list there is no last alarm."""
    data = AlarmsData(payload)
    assert data.alarms == []
    assert data.last_alarm_code is None
    assert data.last_alarm_description is None
    assert data.last_alarm_date is None
