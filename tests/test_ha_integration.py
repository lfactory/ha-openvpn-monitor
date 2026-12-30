"""Smoke test against a real Home Assistant Core instance.

Creates a temporary HA configuration; does not touch a running instance.
"""

import asyncio
import errno
import logging
import os
import shutil
import tempfile
import time
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest
from homeassistant import bootstrap, loader
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.helpers.translation import async_get_translations
from pytest_homeassistant.common import MockConfigEntry

from tests.test_monitor import status


async def wait_until(predicate, timeout=12):
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        if predicate():
            return
        await asyncio.sleep(0.05)
    raise AssertionError("Timed out waiting for HA state")


@pytest.mark.asyncio
async def test_openvpn_monitor_lifecycle():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        shutil.copytree(
            Path(__file__).resolve().parents[1]
            / "custom_components"
            / "openvpn_monitor",
            root / "custom_components" / "openvpn_monitor",
        )
        log = root / "status.log"

        connected_timestamp = int(time.time()) - 500

        def write_snapshot(
            client=True,
            name="test-client",
            age=0,
            real_address="192.0.2.10:53924",
            received=10519,
            sent=9212,
            client_id=10653,
        ):
            now = int(time.time())
            text = status(
                ts=now - age,
                client=client,
                real_address=real_address,
                received=received,
                sent=sent,
                client_id=client_id,
            )
            # A stable connection start time is essential across snapshots.
            text = text.replace("1798465247", str(connected_timestamp))
            log.write_text(text.replace("test-client", name))

        write_snapshot()
        hass = HomeAssistant(directory)
        hass.config.skip_pip = True
        loader.async_setup(hass)
        frame_messages = []

        class FrameCapture(logging.Handler):
            def emit(self, record):
                frame_messages.append(record.getMessage())

        frame_logger = logging.getLogger("homeassistant.helpers.frame")
        frame_capture = FrameCapture(logging.WARNING)
        frame_logger.addHandler(frame_capture)
        try:
            assert await bootstrap.async_from_config_dict({}, hass) is not None
            flow = await hass.config_entries.flow.async_init(
                "openvpn_monitor", context={"source": "user"}
            )
            assert flow["type"] == "form", flow
            description_placeholders = {
                "openvpn_setup_url": "https://github.com/lfactory/ha-openvpn-monitor#configure-openvpn"
            }
            assert flow["description_placeholders"] == description_placeholders

            # Submit failures through the real HA config flow; the flow must
            # remain open, retain the input and allow correction without reload.
            async def submit(path):
                return await hass.config_entries.flow.async_configure(
                    flow["flow_id"],
                    {
                        "server_name": "OpenVPN Test",
                        "status_path": str(path),
                        "stale_after": 10,
                    },
                )

            async def expect_error(path, error):
                response = await submit(path)
                assert response["type"] == "form", response
                assert response["errors"] == {"status_path": error}, response
                assert response["flow_id"] == flow["flow_id"], response
                assert response["description_placeholders"] == description_placeholders
                assert not hass.config_entries.async_entries("openvpn_monitor")

            await expect_error("status.log", "absolute_path")
            await expect_error(root / "missing.log", "file_not_found")
            await expect_error(log / "not-a-directory.log", "file_not_found")
            await expect_error(str(log) + "\x00", "invalid_path")
            invalid = root / "invalid.log"
            invalid.write_text("not an OpenVPN status file")
            await expect_error(invalid, "invalid_status")
            errors = {
                "absolute_path",
                "invalid_path",
                "file_not_found",
                "invalid_status",
                "permission_denied",
                "directory_permission_denied",
                "cannot_read",
                "cannot_watch",
            }

            # Use actual filesystem permissions where the test user is non-root,
            # and mocked system errors as a fallback for privileged CI runners.
            module = "custom_components.openvpn_monitor.config_flow"
            if os.geteuid() != 0:
                log.chmod(0o000)
                try:
                    await expect_error(log, "permission_denied")
                finally:
                    log.chmod(0o600)
                private = root / "search-only"
                private.mkdir()
                child = private / "status.log"
                child.write_text(log.read_text())
                private.chmod(0o111)
                try:
                    await expect_error(child, "directory_permission_denied")
                finally:
                    private.chmod(0o700)
                print(
                    "PASS: actual Linux permission errors for file and inotify directory"
                )
            else:
                with patch(
                    f"{module}.parse_status",
                    side_effect=PermissionError(errno.EACCES, "Access denied"),
                ):
                    await expect_error(log, "permission_denied")
                with patch(
                    f"{module}.check_directory_watch",
                    side_effect=PermissionError(errno.EACCES, "Access denied"),
                ):
                    await expect_error(log, "directory_permission_denied")
                print("PASS: simulated permission errors (privileged test user)")

            with patch(
                f"{module}.parse_status", side_effect=OSError(errno.EIO, "I/O error")
            ):
                await expect_error(log, "cannot_read")
            with patch(
                f"{module}.check_directory_watch",
                side_effect=OSError(errno.ENOSPC, "Watch limit"),
            ):
                await expect_error(log, "cannot_watch")

            for lang in ("en", "uk"):
                translations = await async_get_translations(
                    hass, lang, "config", integrations={"openvpn_monitor"}
                )
                description = translations[
                    "component.openvpn_monitor.config.step.user.description"
                ]
                assert "`status-version 2`" in description, lang
                assert "]({openvpn_setup_url})" in description, lang
                for error in errors:
                    key = f"component.openvpn_monitor.config.error.{error}"
                    assert translations.get(key), (lang, key, translations)
            print(
                "PASS: config flow distinct field errors and English/Ukrainian translations"
            )
            result = await submit(log)
            assert result["type"] == "create_entry", result
            entry = result["result"]
            assert entry.state.value == "loaded", entry.state
            await wait_until(
                lambda: hass.states.is_state(
                    "binary_sensor.test_client_connected", "on"
                )
            )
            assert hass.states.is_state("sensor.openvpn_test_connected_clients", "1")
            print("PASS: UI config flow, server and client entities created")
            device_registry = dr.async_get(hass)
            server_identifier = ("openvpn_monitor", f"{entry.entry_id}:server")
            server = device_registry.async_get_device_by_identifier(
                server_identifier, entry.entry_id
            )
            assert server is not None
            assert server.name == "OpenVPN Test"
            assert server.manufacturer == "OpenVPN"
            assert server.model == "VPN server"

            def client_device_ids(names):
                actual_server = device_registry.async_get_device_by_identifier(
                    server_identifier, entry.entry_id
                )
                assert actual_server is not None and actual_server.id == server.id
                device_ids = {}
                for name in names:
                    device = device_registry.async_get_device_by_identifier(
                        ("openvpn_monitor", f"{entry.entry_id}:client:{name}"),
                        entry.entry_id,
                    )
                    assert device is not None and device.via_device_id == server.id
                    device_ids[name] = device.id
                return device_ids

            initial_client_devices = client_device_ids(["test-client"])
            print("PASS: initial client links to pre-registered server UUID")

            # Real address is diagnostic and disabled by default. Enable the
            # actual registered entity, then reload to test its HA state.
            registry = er.async_get(hass)
            real_id = registry.async_get_entity_id(
                "sensor",
                "openvpn_monitor",
                f"{entry.entry_id}:client:test-client:real_address",
            )
            assert real_id is not None
            registry.async_update_entity(real_id, disabled_by=None)
            write_snapshot(age=4)
            assert await hass.config_entries.async_reload(entry.entry_id)
            await wait_until(lambda: hass.states.is_state(real_id, "192.0.2.10"))
            old_state = hass.states.get(real_id)
            assert old_state.attributes["addresses"] == ["192.0.2.10"]
            initial_timestamp = entry.runtime_data.data.timestamp
            write_snapshot(
                age=2, real_address="192.0.2.10:61111", received=11119, sent=10412
            )
            await wait_until(
                lambda: (
                    entry.runtime_data.data is not None
                    and entry.runtime_data.data.timestamp > initial_timestamp
                    and entry.runtime_data.data.sessions[0].real_address.endswith(
                        ":61111"
                    )
                )
            )
            await hass.async_block_till_done()
            current_state = hass.states.get(real_id)
            assert current_state.state == old_state.state
            assert current_state.attributes == old_state.attributes
            assert current_state.last_changed == old_state.last_changed
            assert current_state.last_updated == old_state.last_updated
            assert all(
                rate is not None and rate > 0
                for rate in entry.runtime_data.rates["test-client"]
            )
            write_snapshot(real_address="192.0.2.11:61112", received=11719, sent=11612)
            await wait_until(lambda: hass.states.is_state(real_id, "192.0.2.11"))
            assert hass.states.get(real_id).attributes["addresses"] == ["192.0.2.11"]
            print(
                "PASS: source port changes leave HA address state/attributes unchanged; IP changes are reported and rates continue"
            )

            write_snapshot(name="UNDEF")
            await wait_until(
                lambda: hass.states.is_state(
                    "sensor.openvpn_test_connected_clients", "0"
                )
            )
            assert "UNDEF" not in entry.runtime_data.known_clients
            assert hass.states.is_state(
                "binary_sensor.openvpn_test_status_file_fresh", "on"
            )
            device_registry = dr.async_get(hass)
            phantom_id = f"{entry.entry_id}:client:UNDEF"
            assert not any(
                ("openvpn_monitor", phantom_id) in device.identifiers
                for device in dr.async_entries_for_config_entry(
                    device_registry, entry.entry_id
                )
            )
            print("PASS: undefined Common Name ignored without marking status stale")
            write_snapshot()
            await wait_until(
                lambda: hass.states.is_state(
                    "binary_sensor.test_client_connected", "on"
                )
            )

            write_snapshot(client=False)
            await wait_until(
                lambda: hass.states.is_state(
                    "binary_sensor.test_client_connected", "off"
                )
            )
            assert hass.states.is_state("sensor.openvpn_test_connected_clients", "0")
            assert client_device_ids(["test-client"]) == initial_client_devices
            write_snapshot(client_id=10654)
            await wait_until(
                lambda: hass.states.is_state(
                    "binary_sensor.test_client_connected", "on"
                )
            )
            assert entry.runtime_data.data.sessions[0].client_id == 10654
            assert entry.runtime_data.rates["test-client"] == (None, None)
            assert client_device_ids(["test-client"]) == initial_client_devices
            print("PASS: disconnection and reconnection preserve the client device")
            write_snapshot(name="other-client")
            await wait_until(
                lambda: hass.states.is_state(
                    "binary_sensor.other_client_connected", "on"
                )
            )
            client_names = ["test-client", "other-client"]
            discovered_client_devices = client_device_ids(client_names)
            print("PASS: dynamic client discovery and server UUID links")
            # Fresh snapshot near timeout; do not write anything else.
            write_snapshot(name="other-client", age=8)
            await wait_until(
                lambda: hass.states.is_state(
                    "binary_sensor.openvpn_test_status_file_fresh", "off"
                )
            )
            assert hass.states.is_state(
                "binary_sensor.other_client_connected", "unavailable"
            )
            print("PASS: stale timeout expires without file polling")
            write_snapshot(name="other-client")
            await wait_until(
                lambda: hass.states.is_state(
                    "binary_sensor.other_client_connected", "on"
                )
            )
            assert await hass.config_entries.async_reload(entry.entry_id)
            await wait_until(
                lambda: hass.states.is_state(
                    "binary_sensor.other_client_connected", "on"
                )
            )
            assert hass.states.is_state("binary_sensor.test_client_connected", "off")
            assert client_device_ids(client_names) == discovered_client_devices
            print("PASS: recovery and reload preserve client identities")
            options = await hass.config_entries.options.async_init(entry.entry_id)
            assert options["type"] == "form", options
            options_result = await hass.config_entries.options.async_configure(
                options["flow_id"], {"stale_after": 20}
            )
            assert options_result["type"] == "create_entry", options_result
            await wait_until(
                lambda: (
                    hasattr(entry, "runtime_data")
                    and entry.runtime_data.stale_after == 20
                )
            )
            await wait_until(
                lambda: hass.states.is_state(
                    "binary_sensor.other_client_connected", "on"
                )
            )
            print("PASS: options flow updates timeout and reloads")
            # Simulate a previous installation which persisted the placeholder
            # name and registered its (including disabled) entities.
            write_snapshot(name="UNDEF:real-client")
            await wait_until(
                lambda: "UNDEF:real-client" in entry.runtime_data.known_clients
            )
            await hass.async_block_till_done()
            known = set(entry.runtime_data.known_clients)
            known_client_devices = client_device_ids(known)
            valid_devices = {
                d.id
                for d in dr.async_entries_for_config_entry(
                    device_registry, entry.entry_id
                )
            }
            valid_entities = {
                e.entity_id
                for e in er.async_entries_for_config_entry(registry, entry.entry_id)
            }
            prefix_id = registry.async_get_entity_id(
                "binary_sensor",
                "openvpn_monitor",
                f"{entry.entry_id}:client:UNDEF:real-client:connected",
            )
            assert prefix_id is not None
            assert await hass.config_entries.async_unload(entry.entry_id)
            store = Store(hass, 1, f"openvpn_monitor.{entry.entry_id}")
            await store.async_save({"clients": sorted(known | {"UNDEF"})})
            phantom = device_registry.async_get_or_create(
                config_entry_id=entry.entry_id,
                identifiers={("openvpn_monitor", phantom_id)},
                name="UNDEF",
            )
            phantom_entity = registry.async_get_or_create(
                "binary_sensor",
                "openvpn_monitor",
                f"{phantom_id}:connected",
                config_entry=entry,
                device_id=phantom.id,
                suggested_object_id="undef_connected",
            )
            phantom_disabled = registry.async_get_or_create(
                "sensor",
                "openvpn_monitor",
                f"{phantom_id}:real_address",
                config_entry=entry,
                device_id=phantom.id,
                disabled_by=er.RegistryEntryDisabler.INTEGRATION,
                suggested_object_id="undef_real_address",
            )
            write_snapshot(name="other-client")
            assert await hass.config_entries.async_setup(entry.entry_id)
            await wait_until(
                lambda: hass.states.is_state(
                    "binary_sensor.other_client_connected", "on"
                )
            )
            assert entry.runtime_data.known_clients == known
            assert registry.async_get(phantom_entity.entity_id) is None
            assert registry.async_get(phantom_disabled.entity_id) is None
            assert device_registry.async_get(phantom.id) is None
            assert valid_devices <= {
                d.id
                for d in dr.async_entries_for_config_entry(
                    device_registry, entry.entry_id
                )
            }
            assert valid_entities <= {
                e.entity_id
                for e in er.async_entries_for_config_entry(registry, entry.entry_id)
            }
            assert registry.async_get(prefix_id) is not None
            assert (
                await Store(hass, 1, f"openvpn_monitor.{entry.entry_id}").async_load()
            )["clients"] == sorted(known)
            print(
                "PASS: saved UNDEF placeholder and its registry entities/device removed; real clients preserved"
            )
            assert client_device_ids(known) == known_client_devices
            assert not [
                message
                for message in frame_messages
                if "openvpn_monitor" in message and "deprecated" in message
            ], frame_messages
            print(
                "PASS: all parent links and server UUID preserved on reload; no integration deprecation warnings"
            )

            coordinator = entry.runtime_data
            watcher_task = coordinator._task
            original_delay_save = coordinator._store.async_delay_save
            with patch.object(
                coordinator._store,
                "async_delay_save",
                side_effect=lambda data_func, _delay: original_delay_save(
                    data_func, 3600
                ),
            ) as delayed_save:
                write_snapshot(name="unload-client")
                await wait_until(lambda: "unload-client" in coordinator.known_clients)
                delayed_save.assert_called_once()
                assert await hass.config_entries.async_unload(entry.entry_id)
            assert coordinator._task is None and watcher_task.done()
            assert coordinator._deadline is None
            saved = await Store(
                hass, 1, f"openvpn_monitor.{entry.entry_id}"
            ).async_load()
            assert saved["clients"] == sorted(known | {"unload-client"})
            print("PASS: watcher stopped and pending clients persisted on unload")
        finally:
            await hass.async_stop(force=True)
            frame_logger.removeHandler(frame_capture)


@pytest.fixture
async def openvpn_coordinator(hass, tmp_path):
    from custom_components.openvpn_monitor.coordinator import OpenVPNCoordinator

    entry = MockConfigEntry(
        domain="openvpn_monitor",
        title="OpenVPN Test",
        data={"status_path": str(tmp_path / "status.log"), "stale_after": 10},
    )
    coordinator = OpenVPNCoordinator(hass, entry, "test-server")
    entry.runtime_data = coordinator
    yield coordinator
    await coordinator.async_stop()


@pytest.fixture
async def openvpn_snapshot(openvpn_coordinator):
    now = int(time.time())
    data = status(ts=now).replace("1798465247", str(now - 120))
    await openvpn_coordinator.hass.async_add_executor_job(
        openvpn_coordinator.path.write_text, data
    )
    return await openvpn_coordinator._read()


async def test_stale_snapshots_notify_once_per_visible_change(
    openvpn_coordinator, openvpn_snapshot
):
    coordinator = openvpn_coordinator
    updates = []

    def listener():
        updates.append(
            (
                coordinator.data,
                coordinator.last_timestamp,
                set(coordinator.known_clients),
            )
        )

    remove_listener = coordinator.async_add_listener(listener)
    try:
        coordinator._publish(openvpn_snapshot)
        assert len(updates) == 1
        stale = replace(openvpn_snapshot, timestamp=openvpn_snapshot.timestamp - 30)
        coordinator._publish(stale)
        assert updates[1:] == [(None, stale.timestamp, {"test-client"})]
        assert coordinator.rates == {}

        coordinator._publish(stale)
        assert len(updates) == 2

        newer = replace(stale, timestamp=stale.timestamp + 1)
        coordinator._publish(newer)
        assert updates[2:] == [(None, newer.timestamp, {"test-client"})]

        new_session = replace(newer.sessions[0], name="stale-client")
        coordinator._publish(replace(newer, sessions=(*newer.sessions, new_session)))
        assert updates[3:] == [(None, newer.timestamp, {"test-client", "stale-client"})]
    finally:
        remove_listener()


async def test_watch_backoff_resets_only_after_a_stable_watch(
    openvpn_coordinator, openvpn_snapshot, monkeypatch
):
    from custom_components.openvpn_monitor import coordinator as coordinator_module

    clock = 0.0
    delays = []
    attempts = iter([(True, 0.1)] * 8 + [(False, 61), (True, 61), (False, 0.1)])

    async def watch(_path, publish, _on_error, **_kwargs):
        nonlocal clock
        attempt = next(attempts, None)
        if attempt is None:
            raise asyncio.CancelledError
        received_snapshot, elapsed = attempt
        if received_snapshot:
            publish(openvpn_snapshot)
        clock += elapsed
        raise OSError("Watch lost")

    async def sleep(delay):
        nonlocal clock
        delays.append(delay)
        clock += delay

    monkeypatch.setattr(coordinator_module, "watch_status", watch)
    monkeypatch.setattr(coordinator_module, "monotonic", lambda: clock)
    monkeypatch.setattr(coordinator_module, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        await openvpn_coordinator._run()

    assert delays == [1, 2, 4, 8, 16, 32, 60, 60, 60, 1, 2]


async def test_address_sensors_share_sorted_unique_values(
    openvpn_coordinator, openvpn_snapshot
):
    from custom_components.openvpn_monitor.sensor import async_setup_entry

    coordinator = openvpn_coordinator
    session = replace(openvpn_snapshot.sessions[0], vpn_ipv6="2001:db8::2")
    duplicate = replace(session, client_id=2, real_address="192.0.2.10:12345")
    ipv6 = replace(session, client_id=3, vpn_ip="", real_address="[2001:db8::2]:12345")
    coordinator._publish(replace(openvpn_snapshot, sessions=(ipv6, duplicate, session)))
    entities = []
    await async_setup_entry(coordinator.hass, coordinator.entry, entities.extend)

    client_sensors = {
        entity.entity_description.key: entity for entity in entities if entity.client
    }
    for key, expected in (
        ("vpn_ip", ["10.8.0.3", "2001:db8::2"]),
        ("real_address", ["192.0.2.10", "2001:db8::2"]),
    ):
        sensor = client_sensors[key]
        assert sensor.available
        assert sensor.native_value == expected[0]
        assert sensor.extra_state_attributes == {"addresses": expected}

    assert client_sensors["received"].state_class is None
    assert client_sensors["sent"].state_class is None
    assert client_sensors["cipher"].name == "Data channel cipher"
    assert not client_sensors["cipher"].entity_registry_enabled_default
    coordinator._publish(replace(openvpn_snapshot, sessions=()))
    assert client_sensors["sessions"].available
    assert client_sensors["sessions"].native_value == 0
    assert client_sensors["vpn_ip"].native_value is None
    assert client_sensors["vpn_ip"].extra_state_attributes is None
