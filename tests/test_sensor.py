"""Tests of the sensors."""

from datetime import date, timedelta
from unittest.mock import AsyncMock

from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.maconsolinky.api import (
    LoadCurvePoint,
    MaConsoLinkyConnectionError,
)
from custom_components.maconsolinky.const import UPDATE_INTERVAL
from custom_components.maconsolinky.coordinator import summarize

from .conftest import make_curve, setup_integration

ENERGY = "sensor.linky_last_day_consumption"
PEAK = "sensor.linky_last_day_peak_power"
LAST = "sensor.linky_last_measurement"


async def test_sensors(
    hass: HomeAssistant,
    client: AsyncMock,
    config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """The sensors show the last complete day."""
    curve = make_curve(date(2026, 12, 1), 2)
    curve[-10] = LoadCurvePoint(curve[-10].start, 3100.0)
    # A few slots of today: not a complete day.
    client.async_get_load_curve.return_value = (
        curve + make_curve(date(2026, 12, 3), 1)[:4]
    )

    await setup_integration(hass, config_entry)

    # 47 slots of 400 W and one of 3100 W.
    assert float(hass.states.get(ENERGY).state) == 10.95
    assert float(hass.states.get(PEAK).state) == 3100.0
    assert hass.states.get(LAST).state == "2026-12-03T01:00:00+00:00"
    assert entity_registry.async_get(ENERGY).unique_id == "4242_last_day_energy"


async def test_sensors_without_data(
    hass: HomeAssistant, client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    """Without a load curve the sensors have no value."""
    client.async_get_load_curve.return_value = []

    await setup_integration(hass, config_entry)

    assert hass.states.get(ENERGY).state == STATE_UNKNOWN
    assert hass.states.get(LAST).state == STATE_UNKNOWN


@pytest.mark.parametrize(
    ("day", "slots", "energy"),
    [
        (date(2026, 12, 1), 48, 9.6),
        # The clocks go forward, and back.
        (date(2026, 3, 29), 46, 9.2),
        (date(2026, 10, 25), 50, 10.0),
    ],
)
def test_summarize_whole_days(day: date, slots: int, energy: float) -> None:
    """A day is complete with all its slots, however long it is."""
    curve = make_curve(day - timedelta(days=1), 2)
    assert len(curve) == 48 + slots

    assert summarize(curve).last_day == day
    assert summarize(curve).last_day_energy == energy
    # Without its last slots the day does not count, and the one before does.
    meter = summarize(curve[:-2])
    assert meter.last_day == day - timedelta(days=1)
    assert meter.last_day_energy == 9.6


def test_summarize_no_complete_day() -> None:
    """A day that is not over does not count."""
    meter = summarize(make_curve(date(2026, 12, 3), 1)[:10])

    assert meter.last_day is None
    assert meter.last_day_energy is None
    assert meter.last_measurement is not None


async def test_sensors_unavailable(
    hass: HomeAssistant,
    client: AsyncMock,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The sensors are unavailable while the portal is down, and come back."""
    await setup_integration(hass, config_entry)
    assert hass.states.get(ENERGY).state == "9.6"

    client.async_get_load_curve.side_effect = MaConsoLinkyConnectionError("down")
    freezer.tick(UPDATE_INTERVAL + timedelta(seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(ENERGY).state == STATE_UNAVAILABLE

    client.async_get_load_curve.side_effect = None
    freezer.tick(UPDATE_INTERVAL + timedelta(seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(ENERGY).state == "9.6"
