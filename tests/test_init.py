"""Tests of setting up and unloading the integration."""

from unittest.mock import AsyncMock

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.maconsolinky.api import (
    DeliveryPoint,
    MaConsoLinkyApiError,
    MaConsoLinkyAuthError,
    MaConsoLinkyConnectionError,
)
from custom_components.maconsolinky.const import DOMAIN

from .conftest import POINT, POINT_ID, setup_integration


async def test_setup_and_unload(
    hass: HomeAssistant,
    client: AsyncMock,
    config_entry: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
) -> None:
    """The entry loads, makes a device for the meter, and unloads."""
    await setup_integration(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED

    (device,) = dr.async_entries_for_config_entry(
        device_registry, config_entry.entry_id
    )
    assert device.identifiers == {(DOMAIN, POINT_ID)}
    assert device.name == "Linky"

    assert await hass.config_entries.async_unload(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.NOT_LOADED


@pytest.mark.parametrize(
    "method", ["async_get_delivery_points", "async_get_load_curve"]
)
@pytest.mark.parametrize(
    ("exc", "state"),
    [
        (MaConsoLinkyAuthError("no"), ConfigEntryState.SETUP_ERROR),
        (MaConsoLinkyConnectionError("down"), ConfigEntryState.SETUP_RETRY),
        (MaConsoLinkyApiError("odd"), ConfigEntryState.SETUP_RETRY),
    ],
)
async def test_setup_fails(
    hass: HomeAssistant,
    client: AsyncMock,
    config_entry: MockConfigEntry,
    method: str,
    exc: Exception,
    state: ConfigEntryState,
) -> None:
    """A failing portal leads to a retry, a refused login to reauthentication."""
    getattr(client, method).side_effect = exc

    await setup_integration(hass, config_entry)

    assert config_entry.state is state
    reauth = [
        flow
        for flow in hass.config_entries.flow.async_progress()
        if flow["context"]["source"] == SOURCE_REAUTH
    ]
    assert len(reauth) == (1 if state is ConfigEntryState.SETUP_ERROR else 0)


async def test_setup_no_delivery_point(
    hass: HomeAssistant, client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    """An account that lost its meter does not load."""
    client.async_get_delivery_points.return_value = []

    await setup_integration(hass, config_entry)

    assert config_entry.state is ConfigEntryState.SETUP_ERROR
    assert not hass.config_entries.flow.async_progress()


async def test_devices(
    hass: HomeAssistant,
    client: AsyncMock,
    config_entry: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
) -> None:
    """Every delivery point has a device, and old ones are removed."""
    old = device_registry.async_get_or_create(
        config_entry_id=config_entry.entry_id, identifiers={(DOMAIN, "gone")}
    )
    client.async_get_delivery_points.return_value = [
        POINT,
        DeliveryPoint(id="77", raw={"id": 77}),
    ]

    await setup_integration(hass, config_entry)

    assert device_registry.async_get(old.id) is None
    names = {
        device.name
        for device in dr.async_entries_for_config_entry(
            device_registry, config_entry.entry_id
        )
    }
    assert names == {"Linky 4242", "Linky 77"}
