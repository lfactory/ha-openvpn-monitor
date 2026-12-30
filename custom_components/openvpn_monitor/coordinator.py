"""Local-push coordinator and stale-data deadline."""

import asyncio
import logging
import time
from asyncio import sleep
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import (
    CONF_STALE_AFTER,
    CONF_STATUS_PATH,
    DEBOUNCE_SECONDS,
    DOMAIN,
    STORAGE_VERSION,
    UNDEFINED_CLIENT_NAME,
)
from .models import Snapshot, traffic_rates
from .parser import parse_status
from .watcher import watch_status

_LOGGER = logging.getLogger(__name__)
_MAX_WATCH_RETRY_DELAY = 60
_STABLE_WATCH_SECONDS = 60

type OpenVPNConfigEntry = ConfigEntry[OpenVPNCoordinator]


class OpenVPNCoordinator(DataUpdateCoordinator[Snapshot | None]):
    """Publish validated snapshots; no scheduled file polling."""

    def __init__(
        self, hass: HomeAssistant, entry: OpenVPNConfigEntry, server_device_id: str
    ) -> None:
        super().__init__(hass, _LOGGER, name=entry.title, config_entry=entry)
        self.entry = entry
        self.server_device_id = server_device_id
        self.path = Path(entry.data[CONF_STATUS_PATH])
        self.stale_after = entry.options.get(
            CONF_STALE_AFTER, entry.data[CONF_STALE_AFTER]
        )
        self.known_clients: set[str] = set()
        self.last_timestamp: int | None = None
        self.rates: dict[str, tuple[float | None, float | None]] = {}
        self._store: Store[Mapping[str, object]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}"
        )
        self._task: asyncio.Task[None] | None = None
        self._deadline: asyncio.TimerHandle | None = None
        self._last_error: str | None = None
        # A delayed Store save has no completion notification. Flush on unload
        # if discovery changed during this load, even if its timer already ran.
        self._clients_dirty = False
        self.data = None

    async def async_load_clients(self) -> None:
        stored = await self._store.async_load()
        if isinstance(stored, dict):
            names = stored.get("clients", [])
            if not isinstance(names, list):
                return
            self.known_clients = {
                name
                for name in names
                if isinstance(name, str) and name != UNDEFINED_CLIENT_NAME
            }
            if UNDEFINED_CLIENT_NAME in names:
                # Clean up the placeholder persisted by earlier builds.
                await self._store.async_save(self._client_data())

    def _client_data(self) -> Mapping[str, object]:
        return {"clients": sorted(self.known_clients)}

    @callback
    def async_start(self) -> None:
        self._task = self.entry.async_create_background_task(
            self.hass, self._run(), f"{DOMAIN}-{self.entry.entry_id}"
        )

    async def async_stop(self) -> None:
        self._cancel_deadline()
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        if self._clients_dirty:
            await self._store.async_save(self._client_data())
            self._clients_dirty = False

    async def _read(self) -> Snapshot:
        return await self.hass.async_add_executor_job(parse_status, self.path)

    async def _run(self) -> None:
        delay = 1
        received_snapshot = False

        def publish(snapshot: Snapshot) -> None:
            nonlocal received_snapshot
            received_snapshot = True
            self._publish(snapshot)

        while True:
            received_snapshot = False
            started = monotonic()
            try:
                await watch_status(
                    self.path,
                    publish,
                    self._read_error,
                    debounce=DEBOUNCE_SECONDS,
                    read=self._read,
                )
            except (OSError, ExceptionGroup) as exc:
                self._read_error(exc)
                self._unavailable()
                if received_snapshot and monotonic() - started >= _STABLE_WATCH_SECONDS:
                    delay = 1
                # Recovery only after a failed watcher, not normal polling.
                await sleep(delay)
                delay = min(delay * 2, _MAX_WATCH_RETRY_DELAY)

    @callback
    def _cancel_deadline(self) -> None:
        if self._deadline:
            self._deadline.cancel()
            self._deadline = None

    @callback
    def _unavailable(self, *, notify_if_already_unavailable: bool = False) -> None:
        self._cancel_deadline()
        self.rates = {}
        if self.data is not None or notify_if_already_unavailable:
            self.async_set_updated_data(None)

    @callback
    def _read_error(self, exc: Exception) -> None:
        # Avoid logging certificate names, public addresses or raw record contents.
        message = type(exc).__name__
        if message != self._last_error:
            _LOGGER.warning(
                "OpenVPN status read/watch failed (%s); waiting for recovery", message
            )
            self._last_error = message
        if isinstance(exc, FileNotFoundError):
            self._unavailable()

    @callback
    def _publish(self, snapshot: Snapshot) -> None:
        self._last_error = None
        timestamp_changed = self.last_timestamp != snapshot.timestamp
        self.last_timestamp = snapshot.timestamp
        names = snapshot.names
        new_names = names - self.known_clients
        if new_names:
            self.known_clients.update(new_names)
            self._clients_dirty = True
            self._store.async_delay_save(self._client_data, 1)
        age = time.time() - snapshot.timestamp
        if age >= self.stale_after or age < -5:
            self._unavailable(
                notify_if_already_unavailable=timestamp_changed or bool(new_names)
            )
            return
        self._cancel_deadline()
        self._deadline = asyncio.get_running_loop().call_later(
            self.stale_after - age, self._unavailable
        )
        if snapshot == self.data:
            return
        previous = self.data
        self.rates = {name: traffic_rates(previous, snapshot, name) for name in names}
        self.async_set_updated_data(snapshot)

    @property
    def last_update_time(self) -> datetime | None:
        if self.last_timestamp is None:
            return None
        return datetime.fromtimestamp(self.last_timestamp, tz=timezone.utc)
