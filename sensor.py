"""Sensor platform for XPeng integration."""
from __future__ import annotations

import logging

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    PERCENTAGE,
    UNIT_KILOMETER,
    UNIT_PRESSURE_BAR,
    TEMP_CELSIUS,
    SPEED_KILOMETERS_PER_HOUR,
)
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
    """Set up XPeng sensors from a config entry."""
    coordinator = hass.data[DOMAIN][config_entry.entry_id]
    entities = []

    for vin, vehicle in coordinator.vehicles.items():
        device_info = {
            "identifiers": {(DOMAIN, vin)},
            "name": vehicle.name,
            "manufacturer": "XPeng",
            "model": vehicle.model,
        }

        # Battery level sensor
        entities.append(
            XpengBatterySensor(coordinator, vin, device_info)
        )

        # Range sensor
        entities.append(
            XpengRangeSensor(coordinator, vin, device_info)
        )

        # Mileage sensor
        entities.append(
            XpengMileageSensor(coordinator, vin, device_info)
        )

        # Tire pressure sensors (4)
        for i, pos in enumerate(["fl", "fr", "rl", "rr"]):
            entities.append(
                XpengTirePressureSensor(coordinator, vin, device_info, pos)
            )

        # Speed sensor
        entities.append(
            XpengSpeedSensor(coordinator, vin, device_info)
        )

        # Door status sensor
        entities.append(
            XpengDoorStatusSensor(coordinator, vin, device_info)
        )

        # Window status sensor
        entities.append(
            XpengWindowStatusSensor(coordinator, vin, device_info)
        )

        # Lock status sensor
        entities.append(
            XpengLockStatusSensor(coordinator, vin, device_info)
        )

    async_add_entities(entities)


class XpengBaseSensor(XpengEntity, SensorEntity):
    """Base sensor for XPeng."""

    def __init__(self, coordinator, vin, device_info):
        """Initialize the sensor."""
        super().__init__(coordinator, device_info)
        self._vin = vin
        self._attr_device_class = SensorDeviceClass.POWER_FACTOR
        self._attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def vehicle_data(self):
        """Return vehicle data from coordinator."""
        return self.coordinator.data.get(self._vin, {})


class XpengBatterySensor(XpengBaseSensor):
    """Battery level sensor."""

    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, vin, device_info):
        """Initialize the sensor."""
        super().__init__(coordinator, vin, device_info)
        self._attr_name = "Battery Level"
        self._attr_unique_id = f"{vin}_battery_level"

    @property
    def native_value(self):
        """Return the state of the sensor."""
        return self.vehicle_data.get("battery_level")


class XpengRangeSensor(XpengBaseSensor):
    """Range sensor."""

    _attr_native_unit_of_measurement = UNIT_KILOMETER
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, vin, device_info):
        """Initialize the sensor."""
        super().__init__(coordinator, vin, device_info)
        self._attr_name = "Range"
        self._attr_unique_id = f"{vin}_range"

    @property
    def native_value(self):
        """Return the state of the sensor."""
        return self.vehicle_data.get("range")


class XpengMileageSensor(XpengBaseSensor):
    """Mileage sensor."""

    _attr_native_unit_of_measurement = UNIT_KILOMETER
    _attr_state_class = SensorStateClass.TOTAL_INCREASING

    def __init__(self, coordinator, vin, device_info):
        """Initialize the sensor."""
        super().__init__(coordinator, vin, device_info)
        self._attr_name = "Mileage"
        self._attr_unique_id = f"{vin}_mileage"

    @property
    def native_value(self):
        """Return the state of the sensor."""
        return self.vehicle_data.get("mileage")


class XpengTirePressureSensor(XpengBaseSensor):
    """Tire pressure sensor."""

    _attr_native_unit_of_measurement = UNIT_PRESSURE_BAR
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, vin, device_info, position):
        """Initialize the sensor."""
        super().__init__(coordinator, vin, device_info)
        self._position = position
        self._attr_name = f"Tire Pressure {position.upper()}"
        self._attr_unique_id = f"{vin}_tire_pressure_{position}"

    @property
    def native_value(self):
        """Return the state of the sensor."""
        return self.vehicle_data.get(f"tire_pressure_{self._position}")


class XpengSpeedSensor(XpengBaseSensor):
    """Speed sensor."""

    _attr_native_unit_of_measurement = SPEED_KILOMETERS_PER_HOUR
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, vin, device_info):
        """Initialize the sensor."""
        super().__init__(coordinator, vin, device_info)
        self._attr_name = "Speed"
        self._attr_unique_id = f"{vin}_speed"

    @property
    def native_value(self):
        """Return the state of the sensor."""
        return self.vehicle_data.get("speed")


class XpengDoorStatusSensor(XpengBaseSensor):
    """Door status sensor."""

    _attr_device_class = SensorDeviceClass.POWER_FACTOR

    def __init__(self, coordinator, vin, device_info):
        """Initialize the sensor."""
        super().__init__(coordinator, vin, device_info)
        self._attr_name = "Door Status"
        self._attr_unique_id = f"{vin}_door_status"

    @property
    def native_value(self):
        """Return the state of the sensor."""
        return self.vehicle_data.get("door_status")


class XpengWindowStatusSensor(XpengBaseSensor):
    """Window status sensor."""

    _attr_device_class = SensorDeviceClass.POWER_FACTOR

    def __init__(self, coordinator, vin, device_info):
        """Initialize the sensor."""
        super().__init__(coordinator, vin, device_info)
        self._attr_name = "Window Status"
        self._attr_unique_id = f"{vin}_window_status"

    @property
    def native_value(self):
        """Return the state of the sensor."""
        return self.vehicle_data.get("window_status")


class XpengLockStatusSensor(XpengBaseSensor):
    """Lock status sensor."""

    _attr_device_class = SensorDeviceClass.POWER_FACTOR

    def __init__(self, coordinator, vin, device_info):
        """Initialize the sensor."""
        super().__init__(coordinator, vin, device_info)
        self._attr_name = "Lock Status"
        self._attr_unique_id = f"{vin}_lock_status"

    @property
    def native_value(self):
        """Return the state of the sensor."""
        return self.vehicle_data.get("lock_status")