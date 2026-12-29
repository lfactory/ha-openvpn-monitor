"""Local-push coordinator and stale-data deadline."""

import asyncio
import logging
import time
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path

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
                await self._store.async_save({"clients": sorted(self.known_clients)})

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
            await self._store.async_save({"clients": sorted(self.known_clients)})
            self._clients_dirty = False

    async def _read(self) -> Snapshot:
        return await self.hass.async_add_executor_job(parse_status, self.path)

    async def _run(self) -> None:
        delay = 1
        while True:
            try:
                await watch_status(
                    self.path,
                    self._publish,
                    self._read_error,
                    debounce=DEBOUNCE_SECONDS,
                    read=self._read,
                )
            except (OSError, ExceptionGroup) as exc:
                self._read_error(exc)
                self._unavailable()
                # Recovery only after a failed watcher, not normal polling.
                await asyncio.sleep(delay)
                delay = min(delay * 2, 60)

    @callback
    def _cancel_deadline(self) -> None:
        if self._deadline:
            self._deadline.cancel()
            self._deadline = None

    @callback
    def _unavailable(self) -> None:
        self._cancel_deadline()
        self.rates = {}
        if self.data is not None:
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
        self.last_timestamp = snapshot.timestamp
        new_names = snapshot.names - self.known_clients
        if new_names:
            self.known_clients.update(new_names)
            self._clients_dirty = True
            self._store.async_delay_save(
                lambda: {"clients": sorted(self.known_clients)}, 1
            )
        self._cancel_deadline()
        age = time.time() - snapshot.timestamp
        if age >= self.stale_after or age < -5:
            # An old/future status file cannot prove server reachability.
            self._unavailable()
            # Ensure newly discovered devices/timestamp are visible even while stale.
            self.async_set_updated_data(None)
            return
        self._deadline = asyncio.get_running_loop().call_later(
            self.stale_after - age, self._unavailable
        )
        if snapshot == self.data:
            return
        previous = self.data
        self.rates = {
            name: traffic_rates(previous, snapshot, name) for name in snapshot.names
        }
        self.async_set_updated_data(snapshot)

    @property
    def last_update_time(self) -> datetime | None:
        if self.last_timestamp is None:
            return None
        return datetime.fromtimestamp(self.last_timestamp, tz=timezone.utc)
