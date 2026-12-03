"""The MaConsoLinky integration.

Brings the electricity use that Strasbourg Électricité Réseaux publishes on
its MaConsoLinky portal into Home Assistant.
"""

from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import MaConsoLinkyClient
from .const import DOMAIN
from .coordinator import MaConsoLinkyConfigEntry, MaConsoLinkyCoordinator
from .services import async_setup_services

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [Platform.SENSOR]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the MaConsoLinky integration."""
    async_setup_services(hass)
    return True


async def async_setup_entry(
    hass: HomeAssistant, entry: MaConsoLinkyConfigEntry
) -> bool:
    """Set up MaConsoLinky from a config entry."""
    client = MaConsoLinkyClient(
        # The login of the portal needs cookies, so not the shared session.
        async_create_clientsession(hass),
        entry.data[CONF_EMAIL],
        entry.data[CONF_PASSWORD],
    )
    coordinator = MaConsoLinkyCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    # Remove the devices of delivery points that left the account.
    device_registry = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(device_registry, entry.entry_id):
        if not any(
            domain == DOMAIN and point_id in coordinator.points
            for domain, point_id in device.identifiers
        ):
            device_registry.async_remove_device(device.id)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: MaConsoLinkyConfigEntry
) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
