"""Climate platform for XPeng integration."""
from __future__ import annotations

import logging

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import TEMP_CELSIUS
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
    """Set up XPeng climate from a config entry."""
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
            XpengClimate(coordinator, vin, device_info)
        )

    async_add_entities(entities)


class XpengClimate(XpengEntity, ClimateEntity):
    """Climate entity for XPeng."""

    _attr_temperature_unit = TEMP_CELSIUS
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.COOL, HVACMode.HEAT]
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.FAN_MODE
    )
    _attr_min_temp = 16
    _attr_max_temp = 30
    _attr_target_temperature_step = 0.5

    def __init__(self, coordinator, vin, device_info):
        """Initialize the climate entity."""
        super().__init__(coordinator, device_info)
        self._vin = vin
        self._attr_name = "Climate"
        self._attr_unique_id = f"{vin}_climate"

    @property
    def vehicle_data(self):
        """Return vehicle data from coordinator."""
        return self.coordinator.data.get(self._vin, {})

    @property
    def current_temperature(self):
        """Return the current temperature."""
        return self.vehicle_data.get("cabin_temperature")

    @property
    def target_temperature(self):
        """Return the target temperature."""
        return self.vehicle_data.get("ac_temperature")

    @property
    def hvac_mode(self):
        """Return hvac operation mode."""
        ac_on = self.vehicle_data.get("ac_on", False)
        if not ac_on:
            return HVACMode.OFF

        # Determine if cooling or heating based on target temp
        target = self.target_temperature
        if target and target < 24:
            return HVACMode.COOL
        return HVACMode.HEAT

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Set new target hvac mode."""
        if hvac_mode == HVACMode.OFF:
            _LOGGER.info("Turning off AC for %s", self._vin)
            await self.coordinator.send_command(self._vin, "ac_off")
        else:
            _LOGGER.info("Turning on AC for %s", self._vin)
            await self.coordinator.send_command(self._vin, "ac_on")

    async def async_set_temperature(self, **kwargs) -> None:
        """Set new target temperature."""
        temperature = kwargs.get("temperature")
        if temperature is not None:
            _LOGGER.info(
                "Setting AC temperature to %s for %s",
                temperature,
                self._vin,
            )
            await self.coordinator.send_command(
                self._vin, "ac_set_temp", temperature=temperature
            )