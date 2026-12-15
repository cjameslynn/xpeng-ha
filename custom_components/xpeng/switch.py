"""Switch platform for XPeng integration."""
from __future__ import annotations

import logging

from homeassistant.components.switch import SwitchEntity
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
    """Set up XPeng switches from a config entry."""
    coordinator = hass.data[DOMAIN][config_entry.entry_id]
    entities = []

    for vin, vehicle in coordinator.vehicles.items():
        device_info = {
            "identifiers": {(DOMAIN, vin)},
            "name": vehicle.name,
            "manufacturer": "XPeng",
            "model": vehicle.model,
        }

        # Sentry switch
        entities.append(
            XpengSentrySwitch(coordinator, vin, device_info)
        )

        # Sunshade switch
        entities.append(
            XpengSunshadeSwitch(coordinator, vin, device_info)
        )

        # Window switch (all)
        entities.append(
            XpengWindowSwitch(coordinator, vin, device_info)
        )

        # Quick cool switch
        entities.append(
            XpengQuickCoolSwitch(coordinator, vin, device_info)
        )

        # Quick heat switch
        entities.append(
            XpengQuickHeatSwitch(coordinator, vin, device_info)
        )

    async_add_entities(entities)


class XpengBaseSwitch(XpengEntity, SwitchEntity):
    """Base switch for XPeng."""

    def __init__(self, coordinator, vin, device_info):
        """Initialize the switch."""
        super().__init__(coordinator, device_info)
        self._vin = vin

    @property
    def vehicle_data(self):
        """Return vehicle data from coordinator."""
        return self.coordinator.data.get(self._vin, {})

    async def async_turn_on(self, **kwargs):
        """Turn the entity on."""
        _LOGGER.debug("Turning on %s", self.entity_id)

    async def async_turn_off(self, **kwargs):
        """Turn the entity off."""
        _LOGGER.debug("Turning off %s", self.entity_id)


class XpengSentrySwitch(XpengBaseSwitch):
    """Sentry mode switch."""

    def __init__(self, coordinator, vin, device_info):
        """Initialize the switch."""
        super().__init__(coordinator, vin, device_info)
        self._attr_name = "Sentry Mode"
        self._attr_unique_id = f"{vin}_sentry"

    @property
    def is_on(self):
        """Return true if the switch is on."""
        return self.vehicle_data.get("sentry_mode", False)

    async def async_turn_on(self, **kwargs):
        """Turn on sentry mode."""
        _LOGGER.info("Turning on sentry mode for %s", self._vin)
        await self.coordinator.send_command(self._vin, "sentry_on")

    async def async_turn_off(self, **kwargs):
        """Turn off sentry mode."""
        _LOGGER.info("Turning off sentry mode for %s", self._vin)
        await self.coordinator.send_command(self._vin, "sentry_off")


class XpengSunshadeSwitch(XpengBaseSwitch):
    """Sunshade switch."""

    def __init__(self, coordinator, vin, device_info):
        """Initialize the switch."""
        super().__init__(coordinator, vin, device_info)
        self._attr_name = "Sunshade"
        self._attr_unique_id = f"{vin}_sunshade"

    @property
    def is_on(self):
        """Return true if the switch is on (sunshade open)."""
        return self.vehicle_data.get("sunshade_open", False)

    async def async_turn_on(self, **kwargs):
        """Open sunshade."""
        _LOGGER.info("Opening sunshade for %s", self._vin)
        await self.coordinator.send_command(self._vin, "sunshade_open")

    async def async_turn_off(self, **kwargs):
        """Close sunshade."""
        _LOGGER.info("Closing sunshade for %s", self._vin)
        await self.coordinator.send_command(self._vin, "sunshade_close")


class XpengWindowSwitch(XpengBaseSwitch):
    """Window switch (all windows)."""

    def __init__(self, coordinator, vin, device_info):
        """Initialize the switch."""
        super().__init__(coordinator, vin, device_info)
        self._attr_name = "Windows"
        self._attr_unique_id = f"{vin}_windows"

    @property
    def is_on(self):
        """Return true if windows are open."""
        return self.vehicle_data.get("window_open", False)

    async def async_turn_on(self, **kwargs):
        """Open all windows."""
        _LOGGER.info("Opening all windows for %s", self._vin)
        await self.coordinator.send_command(self._vin, "windows_open")

    async def async_turn_off(self, **kwargs):
        """Close all windows."""
        _LOGGER.info("Closing all windows for %s", self._vin)
        await self.coordinator.send_command(self._vin, "windows_close")


class XpengQuickCoolSwitch(XpengBaseSwitch):
    """Quick cool switch."""

    def __init__(self, coordinator, vin, device_info):
        """Initialize the switch."""
        super().__init__(coordinator, vin, device_info)
        self._attr_name = "Quick Cool"
        self._attr_unique_id = f"{vin}_quick_cool"

    @property
    def is_on(self):
        """Return true if quick cool is active."""
        return self.vehicle_data.get("quick_cool_active", False)

    async def async_turn_on(self, **kwargs):
        """Turn on quick cool."""
        _LOGGER.info("Turning on quick cool for %s", self._vin)
        await self.coordinator.send_command(self._vin, "quick_cool")

    async def async_turn_off(self, **kwargs):
        """Turn off quick cool."""
        _LOGGER.info("Turning off quick cool for %s", self._vin)
        await self.coordinator.send_command(self._vin, "quick_cool_off")


class XpengQuickHeatSwitch(XpengBaseSwitch):
    """Quick heat switch."""

    def __init__(self, coordinator, vin, device_info):
        """Initialize the switch."""
        super().__init__(coordinator, vin, device_info)
        self._attr_name = "Quick Heat"
        self._attr_unique_id = f"{vin}_quick_heat"

    @property
    def is_on(self):
        """Return true if quick heat is active."""
        return self.vehicle_data.get("quick_heat_active", False)

    async def async_turn_on(self, **kwargs):
        """Turn on quick heat."""
        _LOGGER.info("Turning on quick heat for %s", self._vin)
        await self.coordinator.send_command(self._vin, "quick_heat")

    async def async_turn_off(self, **kwargs):
        """Turn off quick heat."""
        _LOGGER.info("Turning off quick heat for %s", self._vin)
        await self.coordinator.send_command(self._vin, "quick_heat_off")