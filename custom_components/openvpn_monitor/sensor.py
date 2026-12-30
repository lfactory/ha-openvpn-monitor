"""Server and client sensors."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import override

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfDataRate, UnitOfInformation
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import OpenVPNConfigEntry, OpenVPNCoordinator
from .entity import OpenVPNEntity, add_discovered_clients
from .models import Session, Snapshot

type _Value = int | float | str | datetime | None
type _Attributes = Mapping[str, int | list[str]]


@dataclass(frozen=True, kw_only=True)
class _SensorDescription(SensorEntityDescription):
    name: str = field()


@dataclass(frozen=True, kw_only=True)
class _ServerSensorDescription(_SensorDescription):
    value_fn: Callable[[OpenVPNCoordinator], _Value]
    available_fn: Callable[[OpenVPNCoordinator], bool] = lambda coordinator: (
        coordinator.data is not None
    )
    attributes_fn: Callable[[Snapshot], _Attributes] | None = None


@dataclass(frozen=True, kw_only=True)
class _ClientSensorDescription(_SensorDescription):
    value_fn: Callable[[_ClientSensor, tuple[Session, ...]], _Value]
    available_when_disconnected: bool = False
    attributes_fn: Callable[[tuple[Session, ...]], _Attributes] | None = None


def _snapshot_value(
    value_fn: Callable[[Snapshot], _Value],
) -> Callable[[OpenVPNCoordinator], _Value]:
    def value(coordinator: OpenVPNCoordinator) -> _Value:
        snapshot = coordinator.data
        return value_fn(snapshot) if snapshot is not None else None

    return value


def _received(sessions: tuple[Session, ...]) -> int:
    return sum(session.received for session in sessions)


def _sent(sessions: tuple[Session, ...]) -> int:
    return sum(session.sent for session in sessions)


def _queue_length(snapshot: Snapshot) -> int | None:
    try:
        return int(dict(snapshot.global_stats)["Max bcast/mcast queue length"])
    except ValueError, KeyError:
        return None


def _last_route(
    sensor: _ClientSensor, _sessions: tuple[Session, ...]
) -> datetime | None:
    snapshot = sensor.coordinator.data
    if snapshot is None:
        return None
    last_ref = max(
        (route.last_ref for route in snapshot.routes if route.name == sensor.client),
        default=None,
    )
    return (
        datetime.fromtimestamp(last_ref, tz=timezone.utc)
        if last_ref is not None
        else None
    )


def _address_sensor(
    key: str,
    name: str,
    select: Callable[[Session], tuple[str | None, ...]],
    *,
    diagnostic: bool = False,
) -> _ClientSensorDescription:
    def addresses(sessions: tuple[Session, ...]) -> list[str]:
        return sorted(
            {address for session in sessions for address in select(session) if address}
        )

    def first_address(
        _sensor: _ClientSensor, sessions: tuple[Session, ...]
    ) -> str | None:
        return next(iter(addresses(sessions)), None)

    return _ClientSensorDescription(
        key=key,
        name=name,
        value_fn=first_address,
        attributes_fn=lambda sessions: {"addresses": addresses(sessions)},
        entity_category=EntityCategory.DIAGNOSTIC if diagnostic else None,
        entity_registry_enabled_default=not diagnostic,
    )


# Byte counters describe active sessions and may decrease on disconnect.
SERVER_SENSORS = (
    _ServerSensorDescription(
        key="connected_clients",
        name="Connected clients",
        value_fn=_snapshot_value(lambda snapshot: len(snapshot.names)),
        attributes_fn=lambda snapshot: {"active_sessions": len(snapshot.sessions)},
    ),
    _ServerSensorDescription(
        key="last_update",
        name="Last status update",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda coordinator: coordinator.last_update_time,
        available_fn=lambda coordinator: coordinator.last_timestamp is not None,
    ),
    _ServerSensorDescription(
        key="received",
        name="Session upload",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        value_fn=_snapshot_value(lambda snapshot: _received(snapshot.sessions)),
    ),
    _ServerSensorDescription(
        key="sent",
        name="Session download",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        value_fn=_snapshot_value(lambda snapshot: _sent(snapshot.sessions)),
    ),
    _ServerSensorDescription(
        key="queue",
        name="Max broadcast/multicast queue length",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=_snapshot_value(_queue_length),
    ),
)
CLIENT_SENSORS = (
    _address_sensor(
        "vpn_ip", "VPN IP", lambda session: (session.vpn_ip, session.vpn_ipv6)
    ),
    _ClientSensorDescription(
        key="sessions",
        name="Active sessions",
        value_fn=lambda _sensor, sessions: len(sessions),
        available_when_disconnected=True,
    ),
    _ClientSensorDescription(
        key="connected_since",
        name="Connected since",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda _sensor, sessions: datetime.fromtimestamp(
            min(session.connected_at for session in sessions), tz=timezone.utc
        ),
    ),
    _ClientSensorDescription(
        key="received",
        name="Session upload",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        value_fn=lambda _sensor, sessions: _received(sessions),
    ),
    _ClientSensorDescription(
        key="sent",
        name="Session download",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        value_fn=lambda _sensor, sessions: _sent(sessions),
    ),
    _ClientSensorDescription(
        key="upload_rate",
        name="Upload speed",
        device_class=SensorDeviceClass.DATA_RATE,
        native_unit_of_measurement=UnitOfDataRate.BITS_PER_SECOND,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda sensor, _sessions: sensor.rates[0],
    ),
    _ClientSensorDescription(
        key="download_rate",
        name="Download speed",
        device_class=SensorDeviceClass.DATA_RATE,
        native_unit_of_measurement=UnitOfDataRate.BITS_PER_SECOND,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda sensor, _sessions: sensor.rates[1],
    ),
    _address_sensor(
        "real_address",
        "Real address",
        lambda session: (session.real_ip,),
        diagnostic=True,
    ),
    _ClientSensorDescription(
        key="cipher",
        name="Data channel cipher",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda _sensor, sessions: (
            ", ".join(sorted({session.cipher for session in sessions}))[:255] or None
        ),
    ),
    _ClientSensorDescription(
        key="last_route",
        name="Last route activity",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=_last_route,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: OpenVPNConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        [_ServerSensor(coordinator, description) for description in SERVER_SENSORS]
    )
    add_discovered_clients(
        entry,
        async_add_entities,
        lambda client: [
            _ClientSensor(coordinator, description, client)
            for description in CLIENT_SENSORS
        ],
    )


class OpenVPNSensor[_Description: _SensorDescription](OpenVPNEntity, SensorEntity):
    """Common description and identity for a status-derived sensor."""

    entity_description: _Description

    def __init__(
        self,
        coordinator: OpenVPNCoordinator,
        description: _Description,
        client: str | None = None,
    ) -> None:
        super().__init__(coordinator, description.key, description.name, client)
        self.entity_description = description


class _ServerSensor(OpenVPNSensor[_ServerSensorDescription]):
    """Read server-wide values, including the last timestamp when stale."""

    @property
    @override
    def available(self) -> bool:
        return self.entity_description.available_fn(self.coordinator)

    @property
    @override
    def native_value(self) -> _Value:
        return self.entity_description.value_fn(self.coordinator)

    @property
    @override
    def extra_state_attributes(self) -> _Attributes | None:
        snapshot = self.coordinator.data
        attributes_fn = self.entity_description.attributes_fn
        return (
            attributes_fn(snapshot) if attributes_fn and snapshot is not None else None
        )


class _ClientSensor(OpenVPNSensor[_ClientSensorDescription]):
    """Read the current sessions and rates for one client."""

    client: str

    def __init__(
        self,
        coordinator: OpenVPNCoordinator,
        description: _ClientSensorDescription,
        client: str,
    ) -> None:
        super().__init__(coordinator, description, client)

    @property
    def rates(self) -> tuple[float | None, float | None]:
        return self.coordinator.rates.get(self.client, (None, None))

    @property
    @override
    def available(self) -> bool:
        return self.coordinator.data is not None and (
            self.entity_description.available_when_disconnected or bool(self.sessions)
        )

    @property
    @override
    def native_value(self) -> _Value:
        if self.coordinator.data is None:
            return None
        sessions = self.sessions
        if not sessions and not self.entity_description.available_when_disconnected:
            return None
        return self.entity_description.value_fn(self, sessions)

    @property
    @override
    def extra_state_attributes(self) -> _Attributes | None:
        attributes_fn = self.entity_description.attributes_fn
        if attributes_fn and (sessions := self.sessions):
            return attributes_fn(sessions)
        return None
