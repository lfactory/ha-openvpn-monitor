"""Shared entities and discovery of clients by certificate common name."""

from collections.abc import Callable, Iterable

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import OpenVPNConfigEntry, OpenVPNCoordinator
from .models import Session

# Older HA releases use an identifier tuple instead of a registry UUID.
_SUPPORTS_VIA_DEVICE_ID = "via_device_id" in DeviceInfo.__annotations__


class OpenVPNEntity(CoordinatorEntity[OpenVPNCoordinator]):
    """An entity associated with one server or one certificate identity."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: OpenVPNCoordinator,
        key: str,
        name: str,
        client: str | None = None,
    ) -> None:
        super().__init__(coordinator)
        self.client = client
        self._attr_name = name
        server_id = f"{coordinator.entry.entry_id}:server"
        if client is None:
            self._attr_unique_id = f"{server_id}:{key}"
            self._attr_device_info = DeviceInfo(
                identifiers={(DOMAIN, server_id)},
            )
        else:
            client_id = f"{coordinator.entry.entry_id}:client:{client}"
            self._attr_unique_id = f"{client_id}:{key}"
            device_info = DeviceInfo(
                identifiers={(DOMAIN, client_id)},
                name=client,
                manufacturer="OpenVPN",
                model="VPN client",
            )
            if isinstance(device_info, dict):
                # Older Core versions represented DeviceInfo as a TypedDict.
                if _SUPPORTS_VIA_DEVICE_ID:
                    device_info["via_device_id"] = coordinator.server_device_id
                else:
                    device_info["via_device"] = (DOMAIN, server_id)
            else:
                device_info.via_device_id = coordinator.server_device_id
            self._attr_device_info = device_info

    @property
    def sessions(self) -> tuple[Session, ...]:
        snapshot = self.coordinator.data
        if snapshot is None or self.client is None:
            return ()
        return snapshot.sessions_for(self.client)


@callback
def add_discovered_clients(
    entry: OpenVPNConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    factory: Callable[[str], Iterable[OpenVPNEntity]],
) -> None:
    """Add client entities once per platform, including previously seen clients."""
    coordinator = entry.runtime_data
    added: set[str] = set()

    @callback
    def discover() -> None:
        new = coordinator.known_clients - added
        if new:
            entities = [entity for client in sorted(new) for entity in factory(client)]
            added.update(new)
            async_add_entities(entities)

    entry.async_on_unload(coordinator.async_add_listener(discover))
    discover()
