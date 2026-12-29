"""Immutable representations of status-version 2 records."""

from dataclasses import dataclass
from ipaddress import IPv4Address, IPv6Address, ip_address

_TRANSPORT_PREFIXES = frozenset(
    f"{protocol}{family}{role}"
    for protocol in ("udp", "tcp")
    for family in ("", "4", "6")
    for role in ("", "-server", "-client")
)


def _valid_port(value: str) -> bool:
    return (
        1 <= len(value) <= 5
        and value.isascii()
        and value.isdecimal()
        and int(value) <= 65535
    )


def endpoint_ip(endpoint: str) -> str | None:
    """Return the canonical IP without a port; leave ambiguous bare IPv6 intact."""
    address = endpoint.strip()
    prefix, _, remainder = address.partition(":")
    if prefix in _TRANSPORT_PREFIXES:
        # Newer OpenVPN versions include a transport prefix in Real Address.
        address = remainder
    if address.startswith("["):
        host, bracket, suffix = address[1:].partition("]")
        if not bracket or (
            suffix and not (suffix.startswith(":") and _valid_port(suffix[1:]))
        ):
            return None
        try:
            return str(IPv6Address(host))
        except ValueError:
            return None
    try:
        # OpenVPN 2.6 may omit the port for IPv6. Never strip the final
        # component of an unbracketed, valid IPv6 address.
        return str(ip_address(address))
    except ValueError:
        host, separator, port = address.rpartition(":")
        if separator and _valid_port(port):
            try:
                return str(IPv4Address(host))
            except ValueError:
                pass
        return None


@dataclass(frozen=True, slots=True)
class Session:
    name: str
    real_address: str
    vpn_ip: str
    vpn_ipv6: str
    received: int
    sent: int
    connected_at: int
    client_id: int
    peer_id: int | None
    cipher: str

    @property
    def identity(self) -> tuple[str, int, int]:
        """Identify a session independently of a changing transport endpoint."""
        return self.name, self.client_id, self.connected_at

    @property
    def real_ip(self) -> str | None:
        """Return the peer IP; raw Real Address remains available internally."""
        return endpoint_ip(self.real_address)


@dataclass(frozen=True, slots=True)
class Route:
    virtual_address: str
    name: str
    real_address: str
    last_ref: int


@dataclass(frozen=True, slots=True)
class Snapshot:
    title: str
    timestamp: int
    sessions: tuple[Session, ...]
    routes: tuple[Route, ...]
    global_stats: tuple[tuple[str, str], ...]

    @property
    def names(self) -> set[str]:
        return {session.name for session in self.sessions}

    def sessions_for(self, name: str) -> tuple[Session, ...]:
        return tuple(session for session in self.sessions if session.name == name)


def traffic_rates(
    previous: Snapshot | None, current: Snapshot, name: str
) -> tuple[float | None, float | None]:
    """Return upload/download bits/s; unknown across session changes."""
    if previous is None or current.timestamp <= previous.timestamp:
        return None, None
    old = {s.identity: s for s in previous.sessions_for(name)}
    new = {s.identity: s for s in current.sessions_for(name)}
    if not new or old.keys() != new.keys():
        return None, None
    if any(
        s.received < old[k].received or s.sent < old[k].sent for k, s in new.items()
    ):
        return None, None
    elapsed = current.timestamp - previous.timestamp
    upload = sum(s.received - old[k].received for k, s in new.items())
    download = sum(s.sent - old[k].sent for k, s in new.items())
    return round(upload * 8 / elapsed, 2), round(download * 8 / elapsed, 2)
