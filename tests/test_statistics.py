"""Tests of the statistics the integration imports."""

from datetime import UTC, date, datetime, timedelta
import time
from typing import Any
from unittest.mock import AsyncMock, patch

from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.recorder.statistics import (
    import_statistics,
    list_statistic_ids,
    statistics_during_period,
)
from homeassistant.components.recorder.tasks import SynchronizeTask
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.recorder import get_instance
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.maconsolinky.api import (
    DeliveryPoint,
    LoadCurvePoint,
    MaConsoLinkyApiError,
    MaConsoLinkyAuthError,
)
from custom_components.maconsolinky.const import CONF_PRICE, DOMAIN, UPDATE_INTERVAL
from custom_components.maconsolinky.statistics import (
    async_import_energy,
    hourly_energy,
)

from .conftest import NOW, POINT_ID, make_curve, setup_integration

ENERGY_ID = "maconsolinky:4242_consumption"
COST_ID = "maconsolinky:4242_cost"
T0 = datetime(2026, 11, 1, tzinfo=UTC)
HOUR = timedelta(hours=1)


async def stored(
    hass: HomeAssistant, statistic_id: str
) -> list[tuple[datetime, float, float]]:
    """Return the rows of a statistic as (start, state, sum)."""
    await async_wait_recording_done(hass)
    result = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        datetime(2020, 1, 1, tzinfo=UTC),
        None,
        {statistic_id},
        "hour",
        None,
        {"state", "sum"},
    )
    return [
        (
            datetime.fromtimestamp(row["start"], UTC),
            round(row["state"], 6),
            round(row["sum"], 6),
        )
        for row in result.get(statistic_id, [])
    ]


async def load(
    hass: HomeAssistant, energy: dict[datetime, float], price: float | None = None
) -> int:
    """Import energy per hour, and wait until it is stored."""
    changed = await async_import_energy(hass, POINT_ID, "Linky", energy, price, "EUR")
    await async_wait_recording_done(hass)
    return changed


def test_hourly_energy() -> None:
    """Two slots of 30 minutes make one hour."""
    curve = [
        LoadCurvePoint(T0, 1000.0),
        LoadCurvePoint(T0 + timedelta(minutes=30), 3000.0),
        LoadCurvePoint(T0 + HOUR, 500.0),
    ]

    assert hourly_energy(curve) == {T0: 2.0, T0 + HOUR: 0.25}


async def test_import(hass: HomeAssistant) -> None:
    """New hours are stored with a running total, and only once."""
    assert await load(hass, {}) == 0
    assert await load(hass, {T0: 1.0, T0 + HOUR: 2.0}) == 2
    assert await load(hass, {T0: 1.0, T0 + HOUR: 2.0}) == 0
    assert await load(hass, {T0 + HOUR: 2.0, T0 + 2 * HOUR: 0.5}) == 1

    assert await stored(hass, ENERGY_ID) == [
        (T0, 1.0, 1.0),
        (T0 + HOUR, 2.0, 3.0),
        (T0 + 2 * HOUR, 0.5, 3.5),
    ]
    assert await stored(hass, COST_ID) == []
    ids = await get_instance(hass).async_add_executor_job(list_statistic_ids, hass)
    assert {
        "statistic_id": ENERGY_ID,
        "name": "Linky consumption",
        "source": DOMAIN,
        "statistics_unit_of_measurement": "kWh",
        "unit_class": "energy",
    }.items() <= ids[0].items()


async def test_import_after_a_gap(hass: HomeAssistant) -> None:
    """Hours after a hole continue from the last total."""
    await load(hass, {T0: 1.0})
    await load(hass, {T0 + 5 * HOUR: 2.0})

    assert await stored(hass, ENERGY_ID) == [(T0, 1.0, 1.0), (T0 + 5 * HOUR, 2.0, 3.0)]


async def test_import_fills_holes_and_corrects(hass: HomeAssistant) -> None:
    """A missing hour and a corrected one move the totals after them."""
    await load(hass, {T0: 1.0, T0 + 2 * HOUR: 1.0, T0 + 3 * HOUR: 1.0})

    assert await load(hass, {T0 + HOUR: 4.0, T0 + 2 * HOUR: 1.5}) == 2

    assert await stored(hass, ENERGY_ID) == [
        (T0, 1.0, 1.0),
        (T0 + HOUR, 4.0, 5.0),
        (T0 + 2 * HOUR, 1.5, 6.5),
        (T0 + 3 * HOUR, 1.0, 7.5),
    ]


async def test_import_older_history(hass: HomeAssistant) -> None:
    """History from before everything stored moves all totals."""
    await load(hass, {T0: 1.0, T0 + HOUR: 1.0})
    await load(hass, {T0 - 3 * HOUR: 10.0})
    # And once more with a hole just before the new hour.
    await load(hass, {T0 - HOUR: 5.0})

    assert await stored(hass, ENERGY_ID) == [
        (T0 - 3 * HOUR, 10.0, 10.0),
        (T0 - HOUR, 5.0, 15.0),
        (T0, 1.0, 16.0),
        (T0 + HOUR, 1.0, 17.0),
    ]


async def test_imports_right_after_each_other(hass: HomeAssistant) -> None:
    """An import sees what the one before it stored, however slow that is."""

    def slow_import(*args: Any) -> bool:
        time.sleep(0.05)
        return import_statistics(*args)

    expected: dict[datetime, float] = {}
    with patch(
        "homeassistant.components.recorder.tasks.statistics.import_statistics",
        slow_import,
    ):
        for step in range(6):
            energy = {
                T0 + ((step * 7 + i * 3) % 30) * HOUR: float((step + i) % 5 + 1)
                for i in range(6)
            }
            expected |= energy
            await async_import_energy(hass, POINT_ID, "Linky", energy, 0.5, "EUR")
        await async_wait_recording_done(hass)

    total = 0.0
    rows = []
    for hour in sorted(expected):
        total += expected[hour]
        rows.append((hour, expected[hour], total))
    assert await stored(hass, ENERGY_ID) == rows


async def test_other_kind_of_id(hass: HomeAssistant) -> None:
    """An ID with other characters still gives a statistic."""
    await async_import_energy(hass, "PDL-67/A_1", "Linky", {T0: 1.0}, None, "EUR")

    assert await stored(hass, "maconsolinky:pdl_67_a_1_consumption") == [(T0, 1.0, 1.0)]


async def test_import_cost(hass: HomeAssistant) -> None:
    """An hour gets the price of the moment it is imported, and keeps it."""
    await load(hass, {T0: 1.0, T0 + HOUR: 2.0}, price=0.2)
    # The price goes up: the stored hours keep their cost.
    await load(hass, {T0 + HOUR: 2.0, T0 + 2 * HOUR: 1.0}, price=0.5)
    # A corrected hour is priced again.
    await load(hass, {T0: 3.0}, price=0.5)

    assert await stored(hass, COST_ID) == [
        (T0, 1.5, 1.5),
        (T0 + HOUR, 0.4, 1.9),
        (T0 + 2 * HOUR, 0.5, 2.4),
    ]


async def test_cost_added_later(hass: HomeAssistant) -> None:
    """Setting a price later prices the hours that are fetched again."""
    await load(hass, {T0: 1.0, T0 + HOUR: 2.0})
    assert await load(hass, {T0 + HOUR: 2.0}, price=0.2) == 0

    assert await stored(hass, COST_ID) == [(T0 + HOUR, 0.4, 0.4)]


async def test_first_update_imports_a_month(
    hass: HomeAssistant, client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    """The first update asks for 30 days, and stores what it gets."""
    hass.config_entries.async_update_entry(config_entry, options={CONF_PRICE: 0.25})

    await setup_integration(hass, config_entry)

    point, start, end = client.async_get_load_curve.call_args.args
    assert point.id == POINT_ID
    assert start.astimezone(UTC) == datetime(2026, 11, 2, 23, tzinfo=UTC)
    assert end == NOW
    rows = await stored(hass, ENERGY_ID)
    assert len(rows) == 7 * 24
    assert rows[0] == (datetime(2026, 11, 25, 23, tzinfo=UTC), 0.4, 0.4)
    assert rows[-1][2] == pytest.approx(67.2)
    assert (await stored(hass, COST_ID))[-1][2] == pytest.approx(16.8)


async def test_later_updates_fetch_a_week(
    hass: HomeAssistant,
    client: AsyncMock,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Later updates ask for 7 days, and add the new day."""
    await setup_integration(hass, config_entry)
    await async_wait_recording_done(hass)

    client.async_get_load_curve.return_value = make_curve(date(2026, 11, 27), 7)
    freezer.tick(UPDATE_INTERVAL + timedelta(seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)

    start = client.async_get_load_curve.call_args.args[1]
    assert start.astimezone(UTC) == datetime(2026, 11, 25, 23, tzinfo=UTC)
    rows = await stored(hass, ENERGY_ID)
    assert len(rows) == 8 * 24
    assert rows[-1][2] == pytest.approx(76.8)


async def test_update_after_a_long_break(
    hass: HomeAssistant, client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    """After days without updates, the update starts where the data stops."""
    await load(hass, {datetime(2026, 11, 20, 14, tzinfo=UTC): 1.0})
    await setup_integration(hass, config_entry)
    assert client.async_get_load_curve.call_args.args[1] == datetime(
        2026, 11, 20, 14, tzinfo=UTC
    )

    # But not further back than 30 days.
    await hass.config_entries.async_unload(config_entry.entry_id)
    await async_import_energy(
        hass, "77", "Linky", {datetime(2026, 9, 1, tzinfo=UTC): 1.0}, None, "EUR"
    )
    client.async_get_delivery_points.return_value = [DeliveryPoint("77", {"id": 77})]
    await setup_integration(hass, config_entry)
    assert client.async_get_load_curve.call_args.args[1].astimezone(UTC) == datetime(
        2026, 11, 2, 23, tzinfo=UTC
    )


async def test_import_history(
    hass: HomeAssistant, client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    """The action goes back in steps of 30 days, and stops when data runs out."""
    await setup_integration(hass, config_entry)
    await async_wait_recording_done(hass)
    client.async_get_load_curve.reset_mock()
    client.async_get_load_curve.side_effect = [
        make_curve(date(2026, 11, 20), 13),
        make_curve(date(2026, 10, 30), 2),
        [],
        [],
        make_curve(date(2026, 1, 1), 1),
    ]

    with patch("custom_components.maconsolinky.coordinator.HISTORY_PAUSE", 0):
        response = await hass.services.async_call(
            DOMAIN,
            "import_history",
            {"config_entry_id": config_entry.entry_id, "days": 365},
            blocking=True,
            return_response=True,
        )

    # 6 new days of November and 2 of October.
    assert response == {"hours": 8 * 24}
    assert client.async_get_load_curve.call_count == 4
    periods = [call.args[1:] for call in client.async_get_load_curve.call_args_list]
    assert periods[0] == (NOW - timedelta(days=30), NOW)
    assert periods[1] == (NOW - timedelta(days=60), NOW - timedelta(days=30))
    rows = await stored(hass, ENERGY_ID)
    assert len(rows) == 15 * 24
    assert rows[-1][2] == pytest.approx(15 * 9.6)


async def test_import_history_fails_halfway(
    hass: HomeAssistant, client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    """What was fetched before a failure is still imported."""
    await setup_integration(hass, config_entry)
    client.async_get_load_curve.side_effect = [
        make_curve(date(2026, 11, 20), 13),
        MaConsoLinkyApiError("odd"),
    ]

    with (
        patch("custom_components.maconsolinky.coordinator.HISTORY_PAUSE", 0),
        pytest.raises(HomeAssistantError, match="odd"),
    ):
        await hass.services.async_call(
            DOMAIN,
            "import_history",
            {"config_entry_id": config_entry.entry_id, "days": 365},
            blocking=True,
        )

    assert len(await stored(hass, ENERGY_ID)) == 13 * 24


async def test_import_history_short(
    hass: HomeAssistant, client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    """A short import is one request, and needs no answer."""
    await setup_integration(hass, config_entry)
    client.async_get_load_curve.reset_mock()

    await hass.services.async_call(
        DOMAIN,
        "import_history",
        {"config_entry_id": config_entry.entry_id, "days": 10},
        blocking=True,
    )

    assert client.async_get_load_curve.call_count == 1
    assert client.async_get_load_curve.call_args.args[1].astimezone(UTC) == datetime(
        2026, 11, 22, 23, tzinfo=UTC
    )


async def test_import_history_fails(
    hass: HomeAssistant, client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    """A failing portal and a wrong entry are reported to the user."""
    await setup_integration(hass, config_entry)
    client.async_get_load_curve.side_effect = MaConsoLinkyApiError("odd")

    with pytest.raises(HomeAssistantError, match="odd"):
        await hass.services.async_call(
            DOMAIN,
            "import_history",
            {"config_entry_id": config_entry.entry_id, "days": 10},
            blocking=True,
        )
    assert not hass.config_entries.flow.async_progress()

    client.async_get_load_curve.side_effect = MaConsoLinkyAuthError("no")
    with pytest.raises(HomeAssistantError, match="no longer accepts"):
        await hass.services.async_call(
            DOMAIN,
            "import_history",
            {"config_entry_id": config_entry.entry_id, "days": 10},
            blocking=True,
        )
    (flow,) = hass.config_entries.flow.async_progress()
    assert flow["context"]["source"] == SOURCE_REAUTH
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "import_history",
            {"config_entry_id": "nope", "days": 10},
            blocking=True,
        )


async def test_update_takes_the_new_ids(
    hass: HomeAssistant,
    client: AsyncMock,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The portal gives a point another ID in every answer: the last is used."""
    await setup_integration(hass, config_entry)
    again = DeliveryPoint(POINT_ID, {"id": "another"})
    client.async_get_delivery_points.return_value = [
        again,
        DeliveryPoint("new", {"id": "only after a reload"}),
    ]

    freezer.tick(UPDATE_INTERVAL + timedelta(seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert client.async_get_load_curve.call_args.args[0] is again
    assert list(config_entry.runtime_data.points) == [POINT_ID]

    client.async_get_delivery_points.side_effect = MaConsoLinkyApiError("odd")
    freezer.tick(UPDATE_INTERVAL + timedelta(seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert not config_entry.runtime_data.last_update_success


async def test_setup_while_home_assistant_starts(
    hass: HomeAssistant, client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    """During startup the recorder does not work on its queue: do not wait."""
    hass.set_state(CoreState.starting)
    with patch.object(get_instance(hass), "queue_task") as queue_task:
        await setup_integration(hass, config_entry)

    assert config_entry.state is ConfigEntryState.LOADED
    # The import itself is queued, nothing that the setup waits for.
    assert not any(
        isinstance(call.args[0], SynchronizeTask) for call in queue_task.call_args_list
    )
