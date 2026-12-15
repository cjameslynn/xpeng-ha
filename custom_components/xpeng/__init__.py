"""XPeng (China) integration for Home Assistant.

Based on the reverse-engineered protocol from dale0525/XPeng.
Implements HTTP dual-signature API + MQTT vehicle control channel.
"""
from __future__ import annotations

import asyncio
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN
from .api import XpengApi
from .session import Session
from .coordinator import XpengDataCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[str] = ["sensor", "switch", "lock", "climate"]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the XPeng component."""
    hass.data.setdefault(DOMAIN, {})
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up XPeng from a config entry."""
    hass.data.setdefault(DOMAIN, {})

    # Build device_id from mobile (stable identifier)
    import hashlib
    mobile = entry.data.get("mobile", "unknown")
    device_id = hashlib.md5(f"ha-xpeng-{mobile}".encode()).hexdigest()

    # Create API and session
    api = XpengApi(device_id)
    uid = entry.data.get("uid", "0")
    session = Session(api, uid)
    session.access_token = entry.data.get("access_token")
    session.refresh_token = entry.data.get("refresh_token")

    # Create coordinator
    loop = asyncio.get_running_loop()
    coordinator = XpengDataCoordinator(
        hass=hass,
        api=api,
        session=session,
        loop=loop,
    )

    # Initialize coordinator (fetch vehicles)
    await coordinator.async_setup()

    # Store coordinator
    hass.data[DOMAIN][entry.entry_id] = coordinator

    # Forward to platforms
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        coordinator = hass.data[DOMAIN].pop(entry.entry_id, None)
        if coordinator:
            await coordinator.async_shutdown()
    return unload_ok