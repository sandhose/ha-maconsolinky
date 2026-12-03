"""Tests of the diagnostics."""

from unittest.mock import AsyncMock

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from custom_components.maconsolinky.diagnostics import _shape

from .conftest import EMAIL, PASSWORD, setup_integration


async def test_diagnostics(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    client: AsyncMock,
    config_entry: MockConfigEntry,
) -> None:
    """Diagnostics show the data, but nothing that identifies the user."""
    await setup_integration(hass, config_entry)

    diagnostics = await get_diagnostics_for_config_entry(
        hass, hass_client, config_entry
    )

    assert diagnostics["entry_data"] == {
        "email": "**REDACTED**",
        "password": "**REDACTED**",
    }
    (point,) = diagnostics["delivery_points"]
    assert point["shape"] == {
        "id": "int",
        "pointDeService": {"reference": "str", "adresses": [{}]},
    }
    assert point["data"] == {
        "last_measurement": "2026-12-02T23:00:00+00:00",
        "last_day": "2026-12-02",
        "last_day_energy": 9.6,
        "last_day_peak_power": 400.0,
    }
    text = str(diagnostics)
    assert EMAIL not in text
    assert PASSWORD not in text
    assert "secret" not in text


def test_shape_hides_keys_that_could_be_numbers() -> None:
    """A key that could be a meter number is not shown."""
    assert _shape({"compteurs": {"812064": {"actif": True}}, "liste": []}) == {
        "compteurs": {"<hidden>": {"actif": "bool"}},
        "liste": [],
    }
