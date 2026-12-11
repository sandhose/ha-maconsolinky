"""Import the load curve as long-term statistics.

The portal publishes data a day late, so the energy can not be a normal
sensor: its values belong to hours that are already over. They go into
external statistics instead, which the energy dashboard can use.
"""

import asyncio
from collections import defaultdict
from datetime import UTC, datetime, timedelta

from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    get_last_statistics,
    statistics_during_period,
)
from homeassistant.components.recorder.tasks import SynchronizeTask
from homeassistant.const import UnitOfEnergy
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers.recorder import get_instance
from homeassistant.util import dt as dt_util, slugify

from .api import LoadCurvePoint
from .const import DOMAIN

HOUR = timedelta(hours=1)
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_TOLERANCE = 1e-6


def consumption_statistic_id(point_id: str) -> str:
    """Return the ID of the consumption statistic of a delivery point."""
    return f"{DOMAIN}:{slugify(point_id)}_consumption"


def cost_statistic_id(point_id: str) -> str:
    """Return the ID of the cost statistic of a delivery point."""
    return f"{DOMAIN}:{slugify(point_id)}_cost"


def hourly_energy(points: list[LoadCurvePoint]) -> dict[datetime, float]:
    """Add up the slots of the load curve to kWh per hour, keyed by UTC hour."""
    hours: dict[datetime, float] = defaultdict(float)
    for point in points:
        hours[point.start.replace(minute=0, second=0, microsecond=0)] += point.kwh
    return dict(hours)


async def _async_wait_for_writes(hass: HomeAssistant) -> None:
    """Wait until the recorder has stored everything that was queued.

    Statistics are written from a queue. Reading before an earlier import is
    stored would continue from old totals.

    The recorder leaves its queue alone until Home Assistant has started, so
    waiting during startup would block the setup until it is cancelled. There
    is nothing to wait for then: the integration has not written yet.
    """
    if hass.state is not CoreState.running:
        return
    future: asyncio.Future[None] = hass.loop.create_future()
    get_instance(hass).queue_task(SynchronizeTask(future))
    await future


async def _async_load(
    hass: HomeAssistant, statistic_id: str, first: datetime
) -> tuple[float, dict[datetime, float]]:
    """Read what is stored for a statistic from a given hour on.

    Returns the running total just before that hour, and the amount of every
    stored hour from that hour on.
    """
    recorder = get_instance(hass)

    async def rows(
        start: datetime, end: datetime | None
    ) -> list[tuple[datetime, float]]:
        result = await recorder.async_add_executor_job(
            statistics_during_period,
            hass,
            start,
            end,
            {statistic_id},
            "hour",
            None,
            {"sum"},
        )
        return [
            (dt_util.utc_from_timestamp(row["start"]), row["sum"] or 0.0)
            for row in result.get(statistic_id, [])
        ]

    stored = await rows(first - HOUR, None)
    if stored and stored[0][0] < first:
        anchor = stored.pop(0)[1]
    elif stored:
        # Nothing stored for the hour before: look for the last older hour.
        older = await rows(_EPOCH, first)
        anchor = older[-1][1] if older else 0.0
    else:
        last = await recorder.async_add_executor_job(
            get_last_statistics, hass, 1, statistic_id, False, {"sum"}
        )
        anchor = (
            (last[statistic_id][0]["sum"] or 0.0) if last.get(statistic_id) else 0.0
        )

    amounts: dict[datetime, float] = {}
    total = anchor
    for start, value in stored:
        amounts[start] = value - total
        total = value
    return anchor, amounts


def _rows(anchor: float, amounts: dict[datetime, float]) -> list[StatisticData]:
    """Turn amounts per hour into statistics rows with a running total."""
    rows: list[StatisticData] = []
    total = anchor
    for start in sorted(amounts):
        total += amounts[start]
        rows.append(StatisticData(start=start, state=amounts[start], sum=total))
    return rows


def _metadata(
    statistic_id: str, name: str, unit: str, unit_class: str | None
) -> StatisticMetaData:
    return StatisticMetaData(
        mean_type=StatisticMeanType.NONE,
        has_sum=True,
        name=name,
        source=DOMAIN,
        statistic_id=statistic_id,
        unit_class=unit_class,
        unit_of_measurement=unit,
    )


async def async_import_energy(
    hass: HomeAssistant,
    point_id: str,
    name: str,
    energy: dict[datetime, float],
    price: float | None,
    currency: str,
) -> int:
    """Store the energy per hour of a delivery point, and what it cost.

    Hours that are already stored are overwritten when the portal now gives
    another value, and missing hours are filled in. Everything stored after
    the first hour given is written again, so the running total stays right.
    The cost of an hour is set once, with the price at that moment: a later
    price change does not rewrite history.

    Returns the number of hours that were added or changed.
    """
    if not energy:
        return 0
    first = min(energy)
    await _async_wait_for_writes(hass)

    energy_id = consumption_statistic_id(point_id)
    anchor, stored = await _async_load(hass, energy_id, first)
    changed = {
        hour
        for hour, value in energy.items()
        if hour not in stored or abs(stored[hour] - value) > _TOLERANCE
    }
    if changed:
        async_add_external_statistics(
            hass,
            _metadata(
                energy_id, f"{name} consumption", UnitOfEnergy.KILO_WATT_HOUR, "energy"
            ),
            _rows(anchor, stored | energy),
        )

    if price is not None:
        cost_id = cost_statistic_id(point_id)
        cost_anchor, stored_cost = await _async_load(hass, cost_id, first)
        new_cost = {
            hour: value * price
            for hour, value in energy.items()
            if hour in changed or hour not in stored_cost
        }
        if new_cost:
            async_add_external_statistics(
                hass,
                _metadata(cost_id, f"{name} cost", currency, None),
                _rows(cost_anchor, stored_cost | new_cost),
            )

    return len(changed)


async def async_last_hour(hass: HomeAssistant, point_id: str) -> datetime | None:
    """Return the last hour that has consumption stored, if any."""
    await _async_wait_for_writes(hass)
    statistic_id = consumption_statistic_id(point_id)
    last = await get_instance(hass).async_add_executor_job(
        get_last_statistics, hass, 1, statistic_id, False, {"sum"}
    )
    if not last.get(statistic_id):
        return None
    return dt_util.utc_from_timestamp(last[statistic_id][0]["start"])
