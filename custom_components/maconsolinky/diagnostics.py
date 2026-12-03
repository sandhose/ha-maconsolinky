"""Diagnostics for the MaConsoLinky integration."""

from dataclasses import asdict
from datetime import date
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant

from .coordinator import MaConsoLinkyConfigEntry, MeterData

TO_REDACT = {CONF_EMAIL, CONF_PASSWORD}


def _shape(value: Any) -> Any:
    """Describe the structure of an answer of the portal, without its values.

    The answers hold names, addresses and meter numbers, under keys that are
    not all known. The structure alone is enough to work on the integration.
    A key with a digit in it could be such a number itself, so it is hidden.
    """
    if isinstance(value, dict):
        return {
            "<hidden>" if any(char.isdigit() for char in str(key)) else key: _shape(
                item
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_shape(value[0])] if value else []
    return type(value).__name__


def _data(meter: MeterData) -> dict[str, Any]:
    """Return the data of a delivery point, with dates as text."""
    return {
        key: value.isoformat() if isinstance(value, date) else value
        for key, value in asdict(meter).items()
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: MaConsoLinkyConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator = entry.runtime_data
    return {
        "entry_data": async_redact_data(dict(entry.data), TO_REDACT),
        "options": dict(entry.options),
        "delivery_points": [
            {
                "shape": _shape(point.raw),
                "data": _data(coordinator.data[point_id]),
            }
            for point_id, point in coordinator.points.items()
        ],
    }
