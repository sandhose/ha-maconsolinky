"""Sensors of the MaConsoLinky integration."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.const import EntityCategory, UnitOfEnergy, UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import MaConsoLinkyConfigEntry, MaConsoLinkyCoordinator, MeterData
from .entity import MaConsoLinkyEntity

# The coordinator fetches the data for all sensors at once.
PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class MaConsoLinkySensorDescription(SensorEntityDescription):
    """Describe a MaConsoLinky sensor."""

    value_fn: Callable[[MeterData], float | datetime | None]


# The energy and power sensors have no state class on purpose: their values
# are about a day that is over, so statistics made from their state would put
# the energy on the wrong day. The statistics this integration imports do it
# right.
SENSORS: tuple[MaConsoLinkySensorDescription, ...] = (
    MaConsoLinkySensorDescription(
        key="last_day_energy",
        translation_key="last_day_energy",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        value_fn=lambda meter: meter.last_day_energy,
    ),
    MaConsoLinkySensorDescription(
        key="last_day_peak_power",
        translation_key="last_day_peak_power",
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement=UnitOfPower.WATT,
        suggested_display_precision=0,
        value_fn=lambda meter: meter.last_day_peak_power,
    ),
    MaConsoLinkySensorDescription(
        key="last_measurement",
        translation_key="last_measurement",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda meter: meter.last_measurement,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MaConsoLinkyConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors of a config entry."""
    coordinator = entry.runtime_data
    async_add_entities(
        MaConsoLinkySensor(coordinator, point_id, description)
        for point_id in coordinator.points
        for description in SENSORS
    )


class MaConsoLinkySensor(MaConsoLinkyEntity, SensorEntity):
    """A sensor of a delivery point."""

    entity_description: MaConsoLinkySensorDescription

    def __init__(
        self,
        coordinator: MaConsoLinkyCoordinator,
        point_id: str,
        description: MaConsoLinkySensorDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, point_id, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> float | datetime | None:
        """Return the value of the sensor."""
        return self.entity_description.value_fn(self.meter)
