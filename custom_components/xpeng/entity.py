"""Entity base class for XPeng integration."""
from __future__ import annotations

from homeassistant.helpers.entity import Entity


class XpengEntity(Entity):
    """Base entity for XPeng integration."""

    def __init__(self, coordinator, device_info):
        """Initialize the entity."""
        self.coordinator = coordinator
        self._device_info = device_info
        self._attr_available = True

    @property
    def device_info(self):
        """Return device info."""
        return self._device_info

    @property
    def available(self):
        """Return True if entity is available."""
        return self._attr_available