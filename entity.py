"""Entity base class for XPeng integration."""
from __future__ import annotations

from homeassistant.helpers.entity import Entity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN


class XpengEntity(CoordinatorEntity, Entity):
    """Base entity for XPeng integration."""

    def __init__(self, coordinator, device_info):
        """Initialize the entity."""
        super().__init__(coordinator)
        self._device_info = device_info

    @property
    def device_info(self):
        """Return device info."""
        return self._device_info

    @property
    def available(self):
        """Return True if entity is available."""
        return self.coordinator.last_update_success