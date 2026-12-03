"""Fixtures for the MaConsoLinky tests."""

from collections.abc import Generator
from datetime import UTC, date, datetime, time, timedelta
from unittest.mock import AsyncMock, patch

from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.maconsolinky.api import (
    PORTAL_TIME_ZONE,
    SLOT,
    DeliveryPoint,
    LoadCurvePoint,
    MaConsoLinkyClient,
)
from custom_components.maconsolinky.const import DOMAIN

EMAIL = "resident@example.com"
PASSWORD = "correct horse"
POINT_ID = "4242"
NOW = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
POINT = DeliveryPoint(
    id=POINT_ID,
    raw={"id": 4242, "pointDeService": {"reference": "secret", "adresses": [{}]}},
)


def make_curve(first: date, days: int, watts: float = 400.0) -> list[LoadCurvePoint]:
    """Make a load curve of whole days, in the time zone of the portal."""
    start = datetime.combine(first, time.min, tzinfo=PORTAL_TIME_ZONE).astimezone(UTC)
    end = datetime.combine(
        first + timedelta(days=days), time.min, tzinfo=PORTAL_TIME_ZONE
    ).astimezone(UTC)
    curve = []
    while start < end:
        curve.append(LoadCurvePoint(start, watts))
        start += SLOT
    return curve


@pytest.fixture(autouse=True)
def setup_environment(
    recorder_mock: None,
    enable_custom_integrations: None,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Give every test a recorder, custom integrations and a fixed clock."""
    freezer.move_to(NOW)


@pytest.fixture
def config_entry(hass: HomeAssistant) -> MockConfigEntry:
    """Add a config entry, without setting it up."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=EMAIL,
        unique_id=EMAIL,
        data={CONF_EMAIL: EMAIL, CONF_PASSWORD: PASSWORD},
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
def client() -> Generator[AsyncMock]:
    """Replace the client of the portal.

    The portal has data up to the end of yesterday: seven whole days.
    """
    mock = AsyncMock(spec=MaConsoLinkyClient)
    mock.async_get_delivery_points.return_value = [POINT]
    mock.async_get_load_curve.return_value = make_curve(date(2026, 11, 26), 7)
    with (
        patch("custom_components.maconsolinky.MaConsoLinkyClient", return_value=mock),
        patch(
            "custom_components.maconsolinky.config_flow.MaConsoLinkyClient",
            return_value=mock,
        ),
    ):
        yield mock


async def setup_integration(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Set up the integration with a config entry."""
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
