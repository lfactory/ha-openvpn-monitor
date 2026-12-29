"""Read and validate OpenVPN status-version 2 CSV files."""

import csv
import os
import stat
from pathlib import Path

from .const import UNDEFINED_CLIENT_NAME
from .models import Route, Session, Snapshot


class StatusError(ValueError):
    """Invalid, incomplete or concurrently modified status snapshot."""


def _signature(info: os.stat_result) -> tuple[int, ...]:
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _nonnegative(value: str) -> int:
    number = int(value)
    if number < 0:
        raise StatusError("Negative numeric field")
    return number


def _session(record: dict[str, str]) -> Session:
    name = record["Common Name"]
    if not name:
        raise StatusError("Empty common name")
    peer_id = record.get("Peer ID", "")
    return Session(
        name=name,
        real_address=record["Real Address"],
        vpn_ip=record["Virtual Address"],
        vpn_ipv6=record.get("Virtual IPv6 Address", ""),
        received=_nonnegative(record["Bytes Received"]),
        sent=_nonnegative(record["Bytes Sent"]),
        connected_at=_nonnegative(record["Connected Since (time_t)"]),
        client_id=_nonnegative(record["Client ID"]),
        peer_id=int(peer_id) if peer_id not in ("", "UNDEF") else None,
        cipher=record.get("Data Channel Cipher", ""),
    )


def parse_status(path: Path) -> Snapshot:
    """Read once; reject inconsistent metadata, structural errors and partial writes."""
    title = None
    timestamp = None
    headers: dict[str, list[str]] = {}
    sessions: list[Session] = []
    routes: list[Route] = []
    stats: dict[str, str] = {}
    ended = False
    try:
        # Reject special files before opening, and avoid blocking on a raced FIFO.
        if not stat.S_ISREG(path.stat().st_mode):
            raise StatusError("Status path is not a regular file")
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        with os.fdopen(fd, encoding="utf-8", newline="") as file:
            before = os.fstat(file.fileno())
            if not stat.S_ISREG(before.st_mode):
                raise StatusError("Status path is not a regular file")
            for row in csv.reader(file, strict=True):
                if not row:
                    continue
                if ended:
                    raise StatusError("Data after END")
                kind = row[0]
                if kind == "TITLE":
                    if title is not None or len(row) != 2:
                        raise StatusError("Invalid TITLE")
                    title = row[1]
                elif kind == "TIME":
                    if timestamp is not None or len(row) != 3 or title is None:
                        raise StatusError("Invalid TIME")
                    timestamp = _nonnegative(row[2])
                elif kind == "HEADER":
                    if timestamp is None or len(row) < 3:
                        raise StatusError("Invalid HEADER")
                    columns = [column.strip() for column in row[2:]]
                    if row[1] in headers or len(set(columns)) != len(columns):
                        raise StatusError("Duplicate HEADER")
                    headers[row[1]] = columns
                elif kind in ("CLIENT_LIST", "ROUTING_TABLE"):
                    record = dict(zip(headers[kind], row[1:], strict=True))
                    # OpenVPN uses UNDEF when it has no Common Name. This is
                    # not a certificate identity; Username=UNDEF is normal.
                    if record["Common Name"] == UNDEFINED_CLIENT_NAME:
                        continue
                    if kind == "CLIENT_LIST":
                        sessions.append(_session(record))
                    else:
                        routes.append(
                            Route(
                                virtual_address=record["Virtual Address"],
                                name=record["Common Name"],
                                real_address=record["Real Address"],
                                last_ref=_nonnegative(record["Last Ref (time_t)"]),
                            )
                        )
                elif kind == "GLOBAL_STATS":
                    if len(row) != 3 or row[1] in stats:
                        raise StatusError("Invalid GLOBAL_STATS")
                    stats[row[1]] = row[2]
                elif kind == "END":
                    if len(row) != 1:
                        raise StatusError("Invalid END")
                    ended = True
                else:
                    raise StatusError("Unknown status record")
            after = os.fstat(file.fileno())
        if _signature(before) != _signature(after) or _signature(after) != _signature(
            path.stat()
        ):
            raise StatusError("Status file changed during read")
    except (csv.Error, UnicodeError, KeyError, IndexError, ValueError) as exc:
        if isinstance(exc, StatusError):
            raise
        raise StatusError("Malformed status-version 2 record") from exc

    if (
        not ended
        or not title
        or timestamp is None
        or not {"CLIENT_LIST", "ROUTING_TABLE"} <= headers.keys()
    ):
        raise StatusError("Incomplete status snapshot")
    required = {
        "CLIENT_LIST": {
            "Common Name",
            "Real Address",
            "Virtual Address",
            "Bytes Received",
            "Bytes Sent",
            "Connected Since (time_t)",
            "Client ID",
        },
        "ROUTING_TABLE": {
            "Virtual Address",
            "Common Name",
            "Real Address",
            "Last Ref (time_t)",
        },
    }
    if any(not columns <= set(headers[kind]) for kind, columns in required.items()):
        raise StatusError("Missing required status-version 2 columns")
    identities = {s.identity for s in sessions}
    if len(identities) != len(sessions):
        raise StatusError("Duplicate session")
    if any(s.connected_at > timestamp for s in sessions) or any(
        r.last_ref > timestamp for r in routes
    ):
        raise StatusError("Session or route timestamp is newer than snapshot")
    return Snapshot(
        title, timestamp, tuple(sessions), tuple(routes), tuple(sorted(stats.items()))
    )
