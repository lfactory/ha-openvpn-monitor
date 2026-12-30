"""Connectivity and diagnostic binary sensors."""

from typing import override

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import OpenVPNConfigEntry, OpenVPNCoordinator
from .entity import OpenVPNEntity, add_discovered_clients


async def async_setup_entry(
    hass: HomeAssistant,
    entry: OpenVPNConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        [
            OpenVPNBinarySensor(coordinator, "status", "Status file fresh"),
            OpenVPNBinarySensor(coordinator, "dco", "DCO enabled"),
        ]
    )
    add_discovered_clients(
        entry,
        async_add_entities,
        lambda client: [
            OpenVPNBinarySensor(coordinator, "connected", "Connected", client)
        ],
    )


class OpenVPNBinarySensor(OpenVPNEntity, BinarySensorEntity):
    """A server health indicator or certificate connection status."""

    def __init__(
        self,
        coordinator: OpenVPNCoordinator,
        key: str,
        name: str,
        client: str | None = None,
    ) -> None:
        super().__init__(coordinator, key, name, client)
        self.key = key
        if key != "dco":
            self._attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
        else:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
            self._attr_entity_registry_enabled_default = False

    @property
    @override
    def available(self) -> bool:
        return self.key == "status" or self.coordinator.data is not None

    @property
    @override
    def is_on(self) -> bool | None:
        snapshot = self.coordinator.data
        if self.key == "status":
            return snapshot is not None
        if snapshot is None:
            return None
        if self.key == "dco":
            value = dict(snapshot.global_stats).get("dco_enabled")
            return {"0": False, "1": True}.get(value) if value is not None else None
        return bool(self.sessions)
