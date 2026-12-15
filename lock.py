"""Lock platform for XPeng integration."""
from __future__ import annotations

import logging

from homeassistant.components.lock import LockEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .entity import XpengEntity

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up XPeng lock from a config entry."""
    coordinator = hass.data[DOMAIN][config_entry.entry_id]
    entities = []

    for vin, vehicle in coordinator.vehicles.items():
        device_info = {
            "identifiers": {(DOMAIN, vin)},
            "name": vehicle.name,
            "manufacturer": "XPeng",
            "model": vehicle.model,
        }

        entities.append(
            XpengLock(coordinator, vin, device_info)
        )

    async_add_entities(entities)


class XpengLock(XpengEntity, LockEntity):
    """Lock entity for XPeng."""

    def __init__(self, coordinator, vin, device_info):
        """Initialize the lock entity."""
        super().__init__(coordinator, device_info)
        self._vin = vin
        self._attr_name = "Doors"
        self._attr_unique_id = f"{vin}_lock"

    @property
    def vehicle_data(self):
        """Return vehicle data from coordinator."""
        return self.coordinator.data.get(self._vin, {})

    @property
    def is_locked(self):
        """Return true if the lock is locked."""
        return self.vehicle_data.get("lock_status") == "locked"

    @property
    def is_unlocked(self):
        """Return true if the lock is unlocked."""
        return self.vehicle_data.get("lock_status") == "unlocked"

    async def async_lock(self, **kwargs) -> None:
        """Lock the vehicle."""
        _LOGGER.info("Locking vehicle %s", self._vin)
        await self.coordinator.send_command(self._vin, "lock")

    async def async_unlock(self, **kwargs) -> None:
        """Unlock the vehicle."""
        _LOGGER.info("Unlocking vehicle %s", self._vin)
        await self.coordinator.send_command(self._vin, "unlock")