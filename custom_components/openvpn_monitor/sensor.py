"""Server and client sensors."""

from collections.abc import Mapping
from datetime import datetime, timezone
from typing import override

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfDataRate, UnitOfInformation
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import OpenVPNConfigEntry, OpenVPNCoordinator
from .entity import OpenVPNEntity, add_discovered_clients

type _SensorDescription = tuple[
    str, str, SensorDeviceClass | None, str | None, EntityCategory | None, bool
]

# Each definition describes a measurement or diagnostic, not a persistent traffic total.
SERVER_SENSORS: tuple[_SensorDescription, ...] = (
    ("connected_clients", "Connected clients", None, None, None, False),
    (
        "last_update",
        "Last status update",
        SensorDeviceClass.TIMESTAMP,
        None,
        None,
        False,
    ),
    (
        "received",
        "Session upload",
        SensorDeviceClass.DATA_SIZE,
        UnitOfInformation.BYTES,
        None,
        False,
    ),
    (
        "sent",
        "Session download",
        SensorDeviceClass.DATA_SIZE,
        UnitOfInformation.BYTES,
        None,
        False,
    ),
    (
        "queue",
        "Max broadcast/multicast queue length",
        None,
        None,
        EntityCategory.DIAGNOSTIC,
        True,
    ),
)
CLIENT_SENSORS: tuple[_SensorDescription, ...] = (
    ("vpn_ip", "VPN IP", None, None, None, False),
    ("sessions", "Active sessions", None, None, None, False),
    (
        "connected_since",
        "Connected since",
        SensorDeviceClass.TIMESTAMP,
        None,
        None,
        False,
    ),
    (
        "received",
        "Session upload",
        SensorDeviceClass.DATA_SIZE,
        UnitOfInformation.BYTES,
        None,
        False,
    ),
    (
        "sent",
        "Session download",
        SensorDeviceClass.DATA_SIZE,
        UnitOfInformation.BYTES,
        None,
        False,
    ),
    (
        "upload_rate",
        "Upload speed",
        SensorDeviceClass.DATA_RATE,
        UnitOfDataRate.BITS_PER_SECOND,
        None,
        False,
    ),
    (
        "download_rate",
        "Download speed",
        SensorDeviceClass.DATA_RATE,
        UnitOfDataRate.BITS_PER_SECOND,
        None,
        False,
    ),
    ("real_address", "Real address", None, None, EntityCategory.DIAGNOSTIC, True),
    ("cipher", "Data channel cipher", None, None, EntityCategory.DIAGNOSTIC, True),
    (
        "last_route",
        "Last route activity",
        SensorDeviceClass.TIMESTAMP,
        None,
        EntityCategory.DIAGNOSTIC,
        True,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: OpenVPNConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities([OpenVPNSensor(coordinator, desc) for desc in SERVER_SENSORS])
    add_discovered_clients(
        entry,
        async_add_entities,
        lambda client: [
            OpenVPNSensor(coordinator, desc, client) for desc in CLIENT_SENSORS
        ],
    )


class OpenVPNSensor(OpenVPNEntity, SensorEntity):
    """A status-derived sensor."""

    def __init__(
        self,
        coordinator: OpenVPNCoordinator,
        description: _SensorDescription,
        client: str | None = None,
    ) -> None:
        key, name, device_class, unit, category, disabled = description
        super().__init__(coordinator, key, name, client)
        self.key = key
        self._attr_device_class = device_class
        self._attr_native_unit_of_measurement = unit
        self._attr_entity_category = category
        self._attr_entity_registry_enabled_default = not disabled
        if key in ("upload_rate", "download_rate"):
            self._attr_state_class = SensorStateClass.MEASUREMENT

    @property
    @override
    def available(self) -> bool:
        if self.key == "last_update":
            return self.coordinator.last_timestamp is not None
        if self.coordinator.data is None:
            return False
        return self.client is None or self.key == "sessions" or bool(self.sessions)

    @property
    @override
    def native_value(self) -> int | float | str | datetime | None:
        snapshot = self.coordinator.data
        key = self.key
        if key == "last_update":
            return self.coordinator.last_update_time
        if snapshot is None:
            return None
        if self.client is None:
            if key == "connected_clients":
                return len(snapshot.names)
            if key == "received":
                return sum(s.received for s in snapshot.sessions)
            if key == "sent":
                return sum(s.sent for s in snapshot.sessions)
            if key == "queue":
                try:
                    return int(
                        dict(snapshot.global_stats)["Max bcast/mcast queue length"]
                    )
                except ValueError, KeyError:
                    return None
        sessions = self.sessions
        if key == "sessions":
            return len(sessions)
        if not sessions:
            return None
        if key == "vpn_ip":
            addresses = sorted(
                {ip for s in sessions for ip in (s.vpn_ip, s.vpn_ipv6) if ip}
            )
            return addresses[0] if addresses else None
        if key == "real_address":
            addresses = sorted({ip for s in sessions if (ip := s.real_ip) is not None})
            return addresses[0] if addresses else None
        if key == "cipher":
            return ", ".join(sorted({s.cipher for s in sessions}))[:255] or None
        if key == "received":
            return sum(s.received for s in sessions)
        if key == "sent":
            return sum(s.sent for s in sessions)
        if key == "connected_since":
            return datetime.fromtimestamp(
                min(s.connected_at for s in sessions), tz=timezone.utc
            )
        if key in ("upload_rate", "download_rate") and self.client is not None:
            rates = self.coordinator.rates.get(self.client, (None, None))
            return rates[0 if key == "upload_rate" else 1]
        if key == "last_route":
            refs = [r.last_ref for r in snapshot.routes if r.name == self.client]
            return datetime.fromtimestamp(max(refs), tz=timezone.utc) if refs else None
        return None

    @property
    @override
    def extra_state_attributes(self) -> Mapping[str, int | list[str]] | None:
        if self.key == "vpn_ip" and self.sessions:
            return {
                "addresses": sorted(
                    {ip for s in self.sessions for ip in (s.vpn_ip, s.vpn_ipv6) if ip}
                )
            }
        if self.key == "real_address" and self.sessions:
            return {
                "addresses": sorted(
                    {ip for s in self.sessions if (ip := s.real_ip) is not None}
                )
            }
        if self.key == "connected_clients" and self.coordinator.data is not None:
            return {"active_sessions": len(self.coordinator.data.sessions)}
        return None
