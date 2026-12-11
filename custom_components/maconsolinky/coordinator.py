"""Data update coordinator for the MaConsoLinky integration."""

import asyncio
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryError
from homeassistant.helpers import update_coordinator
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    PORTAL_TIME_ZONE,
    SLOT,
    DeliveryPoint,
    LoadCurvePoint,
    MaConsoLinkyAuthError,
    MaConsoLinkyClient,
    MaConsoLinkyConnectionError,
    MaConsoLinkyError,
)
from .const import (
    CONF_PRICE,
    DOMAIN,
    HISTORY_CHUNK_DAYS,
    HISTORY_MAX_EMPTY_CHUNKS,
    HISTORY_PAUSE,
    MAX_UPDATE_DAYS,
    REFRESH_DAYS,
    UPDATE_INTERVAL,
)
from .statistics import async_import_energy, async_last_hour, hourly_energy

# Home Assistant before 2026.11 has no UpdateFailedUnreachable.
UpdateFailedUnreachable: type[UpdateFailed] = getattr(
    update_coordinator, "UpdateFailedUnreachable", UpdateFailed
)

_LOGGER = logging.getLogger(__name__)

type MaConsoLinkyConfigEntry = ConfigEntry[MaConsoLinkyCoordinator]


@dataclass(frozen=True, slots=True)
class MeterData:
    """What the sensors of one delivery point show."""

    last_measurement: datetime | None = None
    """End of the most recent 30-minute slot the portal has."""
    last_day: date | None = None
    """The most recent day with a complete load curve."""
    last_day_energy: float | None = None
    """Energy used on that day, in kWh."""
    last_day_peak_power: float | None = None
    """Highest 30-minute average power of that day, in W."""


def summarize(points: list[LoadCurvePoint]) -> MeterData:
    """Work out the sensor values from a load curve."""
    if not points:
        return MeterData()

    days: dict[date, list[LoadCurvePoint]] = defaultdict(list)
    for point in points:
        days[point.start.astimezone(PORTAL_TIME_ZONE).date()].append(point)
    last_measurement = points[-1].start + SLOT

    for day in sorted(days, reverse=True):
        if len(days[day]) >= _slots_in(day):
            return MeterData(
                last_measurement=last_measurement,
                last_day=day,
                last_day_energy=round(sum(point.kwh for point in days[day]), 3),
                last_day_peak_power=max(point.watts for point in days[day]),
            )
    return MeterData(last_measurement=last_measurement)


def _midnight(day: date) -> datetime:
    """Return the start of a day in the time zone of the portal."""
    return datetime.combine(day, time.min, tzinfo=PORTAL_TIME_ZONE)


def _slots_in(day: date) -> int:
    """Return how many slots a day has: 48, or 46 or 50 when the clocks change."""
    length = _midnight(day + timedelta(days=1)).astimezone(UTC) - _midnight(
        day
    ).astimezone(UTC)
    return int(length.total_seconds() // SLOT.total_seconds())


def _days_ago(now: datetime, days: int) -> datetime:
    """Return midnight in the time zone of the portal, a number of days ago."""
    return _midnight(now.astimezone(PORTAL_TIME_ZONE).date() - timedelta(days=days))


class MaConsoLinkyCoordinator(DataUpdateCoordinator[dict[str, MeterData]]):
    """Fetch the load curve of every delivery point of an account."""

    config_entry: MaConsoLinkyConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: MaConsoLinkyConfigEntry,
        client: MaConsoLinkyClient,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
        )
        self.client = client
        self.points: dict[str, DeliveryPoint] = {}
        self._lock = asyncio.Lock()

    def point_name(self, point_id: str) -> str:
        """Return the name of the device of a delivery point."""
        return "Linky" if len(self.points) == 1 else f"Linky {point_id}"

    def _update_error(self, err: MaConsoLinkyError) -> Exception:
        """Translate a client error into what the coordinator expects."""
        if isinstance(err, MaConsoLinkyAuthError):
            return ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            )
        if isinstance(err, MaConsoLinkyConnectionError):
            return UpdateFailedUnreachable(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"error": str(err)},
            )
        return UpdateFailed(
            translation_domain=DOMAIN,
            translation_key="api_error",
            translation_placeholders={"error": str(err)},
        )

    async def _async_setup(self) -> None:
        """Look up the delivery points of the account, once."""
        try:
            points = await self.client.async_get_delivery_points()
        except MaConsoLinkyError as err:
            raise self._update_error(err) from err
        if not points:
            raise ConfigEntryError(
                translation_domain=DOMAIN, translation_key="no_delivery_point"
            )
        self.points = {point.id: point for point in points}

    async def _async_import(
        self, point: DeliveryPoint, curve: list[LoadCurvePoint]
    ) -> int:
        return await async_import_energy(
            self.hass,
            point.id,
            self.point_name(point.id),
            hourly_energy(curve),
            self.config_entry.options.get(CONF_PRICE),
            self.hass.config.currency,
        )

    async def _async_update_data(self) -> dict[str, MeterData]:
        """Fetch the last days of every delivery point."""
        now = dt_util.utcnow()
        data: dict[str, MeterData] = {}
        async with self._lock:
            # The portal gives a point another ID in every answer. Old ones
            # work for a while, how long is not known: take the new ones.
            try:
                points = await self.client.async_get_delivery_points()
            except MaConsoLinkyError as err:
                raise self._update_error(err) from err
            for point in points:
                if point.id in self.points:
                    self.points[point.id] = point
            for point in self.points.values():
                # Go back a week, or to where the statistics stop if that is
                # longer ago, for example after a long time without updates.
                oldest = _days_ago(now, MAX_UPDATE_DAYS)
                last = await async_last_hour(self.hass, point.id)
                start = (
                    max(oldest, min(_days_ago(now, REFRESH_DAYS), last))
                    if last
                    else oldest
                )
                try:
                    curve = await self.client.async_get_load_curve(point, start, now)
                except MaConsoLinkyError as err:
                    raise self._update_error(err) from err
                changed = await self._async_import(point, curve)
                _LOGGER.debug(
                    "Delivery point %s: %s slots fetched, %s hours added or changed",
                    point.id,
                    len(curve),
                    changed,
                )
                data[point.id] = summarize(curve)
        return data

    async def async_import_history(self, days: int) -> int:
        """Import older data, and return the number of hours added or changed.

        Goes back in time in steps, and stops early when the portal has
        nothing older. When a step fails, what was fetched until then is
        still imported before the error is raised.
        """
        now = dt_util.utcnow()
        oldest = _days_ago(now, days)
        changed = 0
        async with self._lock:
            for point in self.points.values():
                curve: dict[datetime, LoadCurvePoint] = {}
                end = now
                empty = 0
                error: MaConsoLinkyError | None = None
                while end > oldest and empty < HISTORY_MAX_EMPTY_CHUNKS:
                    start = max(oldest, end - timedelta(days=HISTORY_CHUNK_DAYS))
                    try:
                        chunk = await self.client.async_get_load_curve(
                            point, start, end
                        )
                    except MaConsoLinkyError as err:
                        error = err
                        break
                    empty = 0 if chunk else empty + 1
                    curve.update({slot.start: slot for slot in chunk})
                    end = start
                    if end > oldest:
                        await asyncio.sleep(HISTORY_PAUSE)
                changed += await self._async_import(
                    point, [curve[start] for start in sorted(curve)]
                )
                if error:
                    raise error
        return changed
