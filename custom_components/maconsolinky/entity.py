"""Base entity for the MaConsoLinky integration."""

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER, PORTAL_URL
from .coordinator import MaConsoLinkyCoordinator, MeterData


class MaConsoLinkyEntity(CoordinatorEntity[MaConsoLinkyCoordinator]):
    """An entity of one delivery point."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: MaConsoLinkyCoordinator, point_id: str, key: str
    ) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self._point_id = point_id
        self._attr_unique_id = f"{point_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, point_id)},
            name=coordinator.point_name(point_id),
            manufacturer=MANUFACTURER,
            model="Linky",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=PORTAL_URL,
        )

    @property
    def meter(self) -> MeterData:
        """Return the data of the delivery point of this entity."""
        return self.coordinator.data[self._point_id]
