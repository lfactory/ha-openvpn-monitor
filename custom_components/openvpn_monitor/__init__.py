"""OpenVPN Monitor integration lifecycle."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .const import DOMAIN, STORAGE_VERSION, UNDEFINED_CLIENT_NAME

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .coordinator import OpenVPNConfigEntry


def _remove_undefined_client(hass: HomeAssistant, entry: OpenVPNConfigEntry) -> None:
    """Remove only the placeholder entities/device created by this config entry."""
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er

    client_id = f"{entry.entry_id}:client:{UNDEFINED_CLIENT_NAME}"
    entities = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(entities, entry.entry_id):
        # Exact identity comparison also preserves real CNs such as UNDEF:foo.
        if (
            entity.platform == DOMAIN
            and entity.unique_id.rpartition(":")[0] == client_id
        ):
            entities.async_remove(entity.entity_id)

    devices = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(devices, entry.entry_id):
        if device.identifiers != {(DOMAIN, client_id)}:
            continue
        # HA 2026.12 owns each device by a single config entry; older HA
        # releases used a set. Never remove a shared or merged device.
        owner = getattr(device, "config_entry_id", None)
        if owner is not None:
            if owner != entry.entry_id:
                continue
        elif device.config_entries != {entry.entry_id}:
            continue
        if getattr(device, "composite_device_id", None) is not None:
            continue
        if er.async_entries_for_device(
            entities, device.id, include_disabled_entities=True
        ):
            continue
        children = getattr(dr, "async_entries_for_parent_device", None)
        if children is not None and children(devices, device.id):
            continue
        devices.async_remove_device(device.id)


async def async_setup_entry(hass: HomeAssistant, entry: OpenVPNConfigEntry) -> bool:
    """Set up a local push monitor from a config entry."""
    from homeassistant.const import Platform
    from homeassistant.helpers import device_registry as dr

    from .coordinator import OpenVPNCoordinator

    # Register the parent before either platform creates a client entity.
    # The identifier is unchanged, so an existing server keeps its device ID.
    server = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, f"{entry.entry_id}:server")},
        name=entry.title,
        manufacturer="OpenVPN",
        model="VPN server",
    )
    coordinator = OpenVPNCoordinator(hass, entry, server.id)
    await coordinator.async_load_clients()
    _remove_undefined_client(hass, entry)
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(
        entry, [Platform.SENSOR, Platform.BINARY_SENSOR]
    )
    coordinator.async_start()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: OpenVPNConfigEntry) -> bool:
    """Unload entities and close inotify resources."""
    from homeassistant.const import Platform

    if not await hass.config_entries.async_unload_platforms(
        entry, [Platform.SENSOR, Platform.BINARY_SENSOR]
    ):
        return False
    await entry.runtime_data.async_stop()
    return True


async def async_remove_entry(hass: HomeAssistant, entry: OpenVPNConfigEntry) -> None:
    """Remove only this entry's known-client store."""
    from homeassistant.helpers.storage import Store

    await Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}").async_remove()
