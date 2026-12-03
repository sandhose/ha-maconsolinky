"""Tests of the config flow."""

from unittest.mock import AsyncMock

from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.maconsolinky.api import (
    MaConsoLinkyApiError,
    MaConsoLinkyAuthError,
    MaConsoLinkyConnectionError,
)
from custom_components.maconsolinky.const import CONF_PRICE, DOMAIN

from .conftest import EMAIL, PASSWORD, POINT

USER_INPUT = {CONF_EMAIL: EMAIL, CONF_PASSWORD: PASSWORD}
ERRORS = [
    (MaConsoLinkyAuthError("no"), "invalid_auth"),
    (MaConsoLinkyConnectionError("down"), "cannot_connect"),
    (MaConsoLinkyApiError("odd"), "unknown"),
]


async def test_user_flow(hass: HomeAssistant, client: AsyncMock) -> None:
    """A working login creates an entry."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EMAIL: f" {EMAIL.upper()} ", CONF_PASSWORD: PASSWORD}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == EMAIL.upper()
    assert result["data"] == {CONF_EMAIL: EMAIL.upper(), CONF_PASSWORD: PASSWORD}
    assert result["result"].unique_id == EMAIL


@pytest.mark.parametrize(("exc", "error"), ERRORS)
async def test_user_flow_errors(
    hass: HomeAssistant, client: AsyncMock, exc: Exception, error: str
) -> None:
    """A failed login shows an error, and the user can try again."""
    client.async_login.side_effect = exc
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}, data=USER_INPUT
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}

    client.async_login.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_user_flow_no_delivery_point(
    hass: HomeAssistant, client: AsyncMock
) -> None:
    """An account without a meter is refused until it has one."""
    client.async_get_delivery_points.return_value = []
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}, data=USER_INPUT
    )
    assert result["errors"] == {"base": "no_delivery_point"}

    client.async_get_delivery_points.return_value = [POINT]
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_user_flow_already_configured(
    hass: HomeAssistant, client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    """The same account can not be added twice."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}, data=USER_INPUT
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth_flow(
    hass: HomeAssistant, client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    """A new password updates the entry, after a wrong one was refused."""
    result = await config_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"

    client.async_login.side_effect = MaConsoLinkyAuthError("no")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "wrong"}
    )
    assert result["errors"] == {"base": "invalid_auth"}

    client.async_login.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "new"}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert config_entry.data == {CONF_EMAIL: EMAIL, CONF_PASSWORD: "new"}


async def test_reconfigure_flow(
    hass: HomeAssistant, client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    """Reconfiguring updates the login of the same account."""
    result = await config_entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"

    client.async_login.side_effect = MaConsoLinkyConnectionError("down")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EMAIL: EMAIL, CONF_PASSWORD: "new"}
    )
    assert result["step_id"] == "reconfigure"
    assert result["errors"] == {"base": "cannot_connect"}

    client.async_login.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EMAIL: EMAIL, CONF_PASSWORD: "new"}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert config_entry.data[CONF_PASSWORD] == "new"


async def test_reconfigure_flow_other_account(
    hass: HomeAssistant, client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    """Reconfiguring can not take the email address of another entry."""
    other = MockConfigEntry(domain=DOMAIN, unique_id="other@example.com")
    other.add_to_hass(hass)
    result = await config_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EMAIL: "Other@example.com", CONF_PASSWORD: "x"}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert config_entry.data[CONF_EMAIL] == EMAIL


async def test_reconfigure_flow_new_email(
    hass: HomeAssistant, client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    """Reconfiguring follows a changed email address."""
    result = await config_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EMAIL: "New@example.com", CONF_PASSWORD: "x"}
    )
    await hass.async_block_till_done()

    assert result["reason"] == "reconfigure_successful"
    assert config_entry.data == {CONF_EMAIL: "New@example.com", CONF_PASSWORD: "x"}
    assert config_entry.unique_id == "new@example.com"
    assert config_entry.title == "New@example.com"


async def test_options_flow(
    hass: HomeAssistant, client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    """The price is stored in the options, and can be removed again."""
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    assert result["step_id"] == "init"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_PRICE: 0.2001}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.options == {CONF_PRICE: 0.2001}

    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert config_entry.options == {}
