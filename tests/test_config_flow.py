"""Tests for the config flow."""

import hashlib
from unittest.mock import ANY, AsyncMock, patch

import pytest
import voluptuous as vol
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.delios import async_setup_entry
from custom_components.delios.client import DeliosClient
from custom_components.delios.const import (
    CONF_HOST,
    CONF_MODEL,
    CONF_NAME,
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_USERNAME,
    DOMAIN,
)


@pytest.fixture(autouse=True)
# pylint: disable=unused-argument
def auto_enable_custom_integrations(enable_custom_integrations):
    """Auto enable custom integrations."""


@pytest.fixture
def bypass_setup():
    """Prevent actual setup of the integration after config flow."""
    with patch(
        "custom_components.delios.async_setup_entry",
        return_value=True,
    ):
        yield


@pytest.mark.asyncio
async def test_init_entry(hass):
    """Test initialization of the config flow."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=1,
        title="test",
        data={
            CONF_NAME: "test",
            CONF_MODEL: "IBRIDO DLS",
            CONF_HOST: "localhost",
            CONF_USERNAME: "user",
            CONF_PASSWORD: "user",
            CONF_SCAN_INTERVAL: 10,
        },
        options={},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


@pytest.mark.asyncio
async def test_flow_user_init(hass):
    """Test the initialization of the form in the first step of the config flow."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    expected = {
        "data_schema": ANY,
        "description_placeholders": None,
        "errors": {},
        "flow_id": ANY,
        "handler": DOMAIN,
        "step_id": "user",
        "type": "form",
        "last_step": ANY,
        "preview": ANY,
    }
    assert expected == result
    # Check the schema.  Simple comparison does not work since they are not
    # the same object
    try:
        result["data_schema"](
            {
                CONF_NAME: "test",
                CONF_MODEL: "IBRIDO DLS",
                CONF_HOST: "localhost",
                CONF_USERNAME: "user",
                CONF_PASSWORD: "user",
                CONF_SCAN_INTERVAL: 10,
            }
        )
    except vol.MultipleInvalid:
        assert False
    try:
        result["data_schema"]({CONF_NAME: "missing_some"})
        assert False
    except vol.MultipleInvalid:
        pass


USER_INPUT = {
    CONF_NAME: "Inverter",
    CONF_MODEL: "IBRIDO DLS",
    CONF_HOST: "192.168.1.107",
    CONF_USERNAME: "user",
    CONF_PASSWORD: "pass",
    CONF_SCAN_INTERVAL: 10,
}
OPTIONS_INPUT = {
    CONF_HOST: "192.168.1.108",
    CONF_USERNAME: "admin",
    CONF_PASSWORD: "secret",
    CONF_SCAN_INTERVAL: 30,
}


@pytest.fixture
def mock_client():
    """Mock the inverter checks done by the flows."""
    validate = AsyncMock(return_value=True)
    login = AsyncMock(return_value=True)
    with patch.multiple(DeliosClient, validate=validate, login=login):
        yield validate, login


def config_entry(hass) -> MockConfigEntry:
    """Add a configured inverter."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=USER_INPUT[CONF_NAME],
        data=USER_INPUT,
        unique_id=hashlib.sha1(USER_INPUT[CONF_NAME].encode()).hexdigest(),
    )
    entry.add_to_hass(hass)
    return entry


async def configure_user(hass, user_input):
    """Start the user flow and submit the form."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input
    )


async def test_flow_user_create_entry(hass, mock_client, bypass_setup):
    """A reachable inverter with valid credentials creates the entry."""
    result = await configure_user(hass, USER_INPUT)
    unique_id = hashlib.sha1(b"Inverter").hexdigest()
    assert result["type"] == "create_entry"
    assert result["title"] == "Inverter"
    assert result["data"] == {**USER_INPUT, "unique_id": unique_id}
    assert result["result"].unique_id == unique_id
    mock_client[1].assert_awaited_once_with("user", "pass")


async def test_flow_user_name_too_short(hass, mock_client):
    """A short name is rejected before contacting the inverter."""
    result = await configure_user(hass, {**USER_INPUT, CONF_NAME: "ab"})
    assert result["type"] == "form"
    assert result["errors"] == {CONF_NAME: "name_too_short"}
    mock_client[0].assert_not_awaited()


async def test_flow_user_invalid_device(hass, mock_client):
    """An unreachable host is reported on the host field."""
    mock_client[0].return_value = False
    result = await configure_user(hass, USER_INPUT)
    assert result["type"] == "form"
    assert result["errors"] == {CONF_HOST: "invalid_device"}
    mock_client[1].assert_not_awaited()


async def test_flow_user_invalid_credentials(hass, mock_client):
    """Rejected credentials are reported on both fields."""
    mock_client[1].return_value = False
    result = await configure_user(hass, USER_INPUT)
    assert result["type"] == "form"
    assert result["errors"] == {
        CONF_USERNAME: "invalid_username",
        CONF_PASSWORD: "invalid_password",
    }


async def test_flow_user_already_configured(hass, mock_client):
    """The same inverter name cannot be added twice."""
    config_entry(hass)
    result = await configure_user(hass, USER_INPUT)
    assert result["type"] == "abort"
    assert result["reason"] == "already_configured"


async def test_options_flow_form(hass):
    """The options form starts from the current settings."""
    entry = config_entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] == "form"
    assert result["step_id"] == "user"
    assert result["errors"] == {}
    defaults = {
        str(key): key.default() for key in result["data_schema"].schema.keys()
    }
    assert defaults == {
        CONF_HOST: "192.168.1.107",
        CONF_USERNAME: "user",
        CONF_PASSWORD: "pass",
        CONF_SCAN_INTERVAL: 10,
    }


async def test_options_flow_save(hass, mock_client):
    """Valid options are saved on the entry."""
    entry = config_entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], OPTIONS_INPUT
    )
    assert result["type"] == "create_entry"
    assert entry.options == OPTIONS_INPUT
    mock_client[1].assert_awaited_once_with("admin", "secret")


async def test_options_flow_invalid_device(hass, mock_client):
    """An unreachable host keeps the options form open."""
    mock_client[0].return_value = False
    entry = config_entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], OPTIONS_INPUT
    )
    assert result["type"] == "form"
    assert result["errors"] == {CONF_HOST: "invalid_device"}
    assert entry.options == {}


async def test_options_flow_invalid_credentials(hass, mock_client):
    """Rejected credentials keep the options form open."""
    mock_client[1].return_value = False
    entry = config_entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], OPTIONS_INPUT
    )
    assert result["type"] == "form"
    assert result["errors"] == {
        CONF_USERNAME: "invalid_username",
        CONF_PASSWORD: "invalid_password",
    }


async def test_options_update_reloads_entry(hass):
    """Saving new options reloads the integration."""
    entry = config_entry(hass)
    reload = AsyncMock()
    with patch.multiple(
        hass.config_entries,
        async_forward_entry_setups=AsyncMock(),
        async_reload=reload,
    ):
        assert await async_setup_entry(hass, entry)
        hass.config_entries.async_update_entry(entry, options=OPTIONS_INPUT)
        await hass.async_block_till_done()
    reload.assert_awaited_once_with(entry.entry_id)
