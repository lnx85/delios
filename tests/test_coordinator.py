"""Tests for the coordinator requests."""

from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.delios.client import UnauthorizedClient
from custom_components.delios.coordinator import DeliosSensorsCoordinator
from custom_components.delios.inverter import DeliosInverter


@pytest.fixture
def coordinator(hass):
    """Return a coordinator with a mocked client."""
    coordinator = DeliosSensorsCoordinator(
        hass, DeliosInverter(name="test", username="user", password="pass")
    )
    coordinator._client = Mock()
    coordinator._client.login = AsyncMock(return_value=True)
    return coordinator


async def test_request_ok(coordinator):
    """A valid token returns the data without a new login."""
    request = AsyncMock(return_value="data")
    assert await coordinator._request("sensors", request) == "data"
    coordinator._client.login.assert_not_awaited()


async def test_request_relogin(coordinator):
    """An expired token is renewed once and the request repeated."""
    request = AsyncMock(side_effect=[UnauthorizedClient, "data"])
    assert await coordinator._request("sensors", request) == "data"
    coordinator._client.login.assert_awaited_once_with("user", "pass")
    assert request.await_count == 2


async def test_request_login_failed(coordinator, caplog):
    """If the new login fails no data is returned."""
    coordinator._client.login.return_value = False
    request = AsyncMock(side_effect=UnauthorizedClient)
    assert await coordinator._request("alarms", request) is None
    assert request.await_count == 1
    assert "Unable to retreive alarms data" in caplog.text


async def test_request_still_unauthorized(coordinator, caplog):
    """A request rejected after the new login returns no data."""
    request = AsyncMock(side_effect=UnauthorizedClient)
    assert await coordinator._request("status", request) is None
    assert request.await_count == 2
    assert "Unable to retreive status data" in caplog.text
