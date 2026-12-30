"""Tests running without Home Assistant (real Linux inotify, no mocks)."""

import asyncio
import os
import stat
import tempfile
import unittest
from pathlib import Path

from custom_components.openvpn_monitor.models import endpoint_ip, traffic_rates
from custom_components.openvpn_monitor.parser import StatusError, parse_status
from custom_components.openvpn_monitor.watcher import watch_status


def status(
    ts=1798466634,
    received=10519,
    sent=9212,
    client=True,
    client_id=10653,
    real_address="192.0.2.10:53924",
    peer_id=1,
):
    result = [
        "TITLE,OpenVPN 2.6.19 aarch64-unknown-linux-gnu",
        f"TIME,2026-12-28 14:03:54,{ts}",
        "HEADER,CLIENT_LIST,Common Name,Real Address,Virtual Address,Virtual IPv6 Address,"
        "Bytes Received,Bytes Sent,Connected Since,Connected Since (time_t),Username,"
        "Client ID,Peer ID,Data Channel Cipher ",
    ]
    if client:
        result.append(
            f"CLIENT_LIST,test-client,{real_address},10.8.0.3,,{received},{sent},"
            f"2026-12-28 13:40:47,1798465247,UNDEF,{client_id},{peer_id},AES-256-GCM"
        )
    result.append(
        "HEADER,ROUTING_TABLE,Virtual Address,Common Name,Real Address,Last Ref,Last Ref (time_t)"
    )
    if client:
        result.append(
            f"ROUTING_TABLE,10.8.0.3,test-client,{real_address},2026-12-28 13:40:47,1798465247"
        )
    result.extend(
        (
            "GLOBAL_STATS,Max bcast/mcast queue length,3",
            "GLOBAL_STATS,dco_enabled,0",
            "END",
        )
    )
    return "\n".join(result) + "\n"


class ParserTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "status.log"

    def parse(self, data):
        self.path.write_text(data, encoding="utf-8")
        return parse_status(self.path)

    def test_full_record(self):
        result = self.parse(status())
        self.assertEqual(result.names, {"test-client"})
        self.assertEqual(result.sessions[0].cipher, "AES-256-GCM")
        self.assertEqual(result.sessions[0].received, 10519)
        self.assertEqual(result.routes[0].virtual_address, "10.8.0.3")
        self.assertEqual(dict(result.global_stats)["dco_enabled"], "0")

    def test_no_clients(self):
        self.assertEqual(self.parse(status(client=False)).sessions, ())

    def test_peer_id_accepts_24_bit_values_and_status_sentinels(self):
        for value, expected in (
            (0, 0),
            (0xFFFFFE, 0xFFFFFE),
            (0xFFFFFF, 0xFFFFFF),
            (0xFFFFFFFF, 0xFFFFFFFF),
            ("", None),
            ("UNDEF", None),
        ):
            with self.subTest(peer_id=value):
                self.assertEqual(
                    self.parse(status(peer_id=value)).sessions[0].peer_id, expected
                )

    def test_peer_id_rejects_out_of_range_values(self):
        for value in (-1, 0x1000000, 0xFFFFFFFE, 0x100000000):
            with self.subTest(peer_id=value), self.assertRaises(StatusError):
                self.parse(status(peer_id=value))

    def test_undefined_common_name_is_not_a_client(self):
        data = status()
        client_row = next(
            line for line in data.splitlines() if line.startswith("CLIENT_LIST,")
        )
        route_row = next(
            line for line in data.splitlines() if line.startswith("ROUTING_TABLE,")
        )
        undefined_client = (
            client_row.replace("test-client", "UNDEF")
            .replace("192.0.2.10:53924", "192.0.2.99:59999")
            .replace("10.8.0.3", "")
            .replace("10653,1", "10654,2")
        )
        undefined_route = route_row.replace("test-client", "UNDEF")
        mixed = data.replace(client_row, client_row + "\n" + undefined_client).replace(
            route_row, route_row + "\n" + undefined_route
        )
        result = self.parse(mixed)
        # The normal fixture deliberately has Username=UNDEF.
        self.assertEqual(result.names, {"test-client"})
        self.assertEqual(len(result.sessions), 1)
        self.assertEqual(len(result.routes), 1)
        self.assertEqual(result.sessions[0].received, 10519)
        undef_only = data.replace("test-client", "UNDEF")
        result = self.parse(undef_only)
        self.assertEqual(result.names, set())
        self.assertEqual(result.sessions, ())
        self.assertEqual(result.routes, ())

    def test_undef_prefix_is_not_reserved(self):
        result = self.parse(status().replace("test-client", "UNDEF:real-client"))
        self.assertEqual(result.names, {"UNDEF:real-client"})

    def test_column_order_and_quoted_common_name(self):
        data = (
            status()
            .replace(
                "Common Name,Real Address,Virtual Address,Virtual IPv6 Address",
                "Real Address,Common Name,Virtual Address,Virtual IPv6 Address",
            )
            .replace(
                "CLIENT_LIST,test-client,192.0.2.10:53924",
                'CLIENT_LIST,192.0.2.10:53924,"test,client"',
            )
        )
        self.assertEqual(self.parse(data).sessions[0].name, "test,client")

    def test_partial_and_trailing_data(self):
        for data in (status().removesuffix("END\n"), status() + "garbage\n"):
            with self.subTest(data=data[-20:]), self.assertRaises(StatusError):
                self.parse(data)

    def test_missing_required_columns_even_without_clients(self):
        with self.assertRaises(StatusError):
            self.parse(status(client=False).replace("Bytes Received", "Bad column"))

    def test_negative_counter(self):
        with self.assertRaises(StatusError):
            self.parse(status(received=-1))

    def test_non_regular_file(self):
        os.mkfifo(self.path)
        with self.assertRaises(StatusError):
            parse_status(self.path)

    def test_duplicate_common_name_sessions(self):
        data = status()
        row = next(
            line for line in data.splitlines() if line.startswith("CLIENT_LIST,")
        )
        data = data.replace(
            row,
            row
            + "\n"
            + row.replace("10653,1", "10654,2").replace("10.8.0.3", "10.8.0.4"),
        )
        result = self.parse(data)
        self.assertEqual(len(result.sessions_for("test-client")), 2)
        self.assertEqual(len(result.names), 1)

    def test_real_address_variants(self):
        examples = {
            "192.0.2.10:53924": "192.0.2.10",
            "192.0.2.10:12345": "192.0.2.10",
            "192.0.2.10": "192.0.2.10",
            "2001:db8::1234": "2001:db8::1234",
            "[2001:db8::1234]:53188": "2001:db8::1234",
            "[2001:0db8:0000::0001]:443": "2001:db8::1",
            "udp6:[2001:db8::1234]:53188": "2001:db8::1234",
            "tcp4-server:192.0.2.10:443": "192.0.2.10",
            "udp6:192.0.2.10:63504": "192.0.2.10",
            "192.0.2.10:65536": None,
            "[2001:db8::1]:bad": None,
            "[2001:db8::1": None,
            "UNDEF": None,
            "": None,
        }
        for endpoint, expected in examples.items():
            with self.subTest(endpoint=endpoint):
                self.assertEqual(endpoint_ip(endpoint), expected)
                snapshot = self.parse(status(real_address=endpoint))
                self.assertEqual(snapshot.sessions[0].real_address, endpoint)
                self.assertEqual(snapshot.sessions[0].real_ip, expected)

    def test_rate_continues_after_source_endpoint_changes(self):
        previous = self.parse(status())
        for endpoint in ("192.0.2.10:61111", "192.0.2.11:61112", "[2001:db8::1]:61113"):
            with self.subTest(endpoint=endpoint):
                current = self.parse(
                    status(
                        ts=previous.timestamp + 60,
                        received=previous.sessions[0].received + 600,
                        sent=previous.sessions[0].sent + 1200,
                        real_address=endpoint,
                    )
                )
                self.assertEqual(
                    previous.sessions[0].identity, current.sessions[0].identity
                )
                self.assertEqual(
                    traffic_rates(previous, current, "test-client"), (80.0, 160.0)
                )
                previous = current
        new_connection = self.parse(
            status(
                ts=previous.timestamp + 60,
                received=99999,
                sent=99999,
                real_address=previous.sessions[0].real_address,
            ).replace("1798465247", "1798466000")
        )
        self.assertEqual(
            traffic_rates(previous, new_connection, "test-client"), (None, None)
        )

    def test_duplicate_session_cannot_be_distinguished_by_port(self):
        data = status()
        row = next(
            line for line in data.splitlines() if line.startswith("CLIENT_LIST,")
        )
        data = data.replace(row, row + "\n" + row.replace(":53924", ":53925"))
        with self.assertRaises(StatusError):
            self.parse(data)

    def test_rates_and_reset(self):
        first = self.parse(status())
        second = self.parse(
            status(
                ts=first.timestamp + 60,
                received=first.sessions[0].received + 600,
                sent=first.sessions[0].sent + 1200,
            )
        )
        self.assertEqual(traffic_rates(first, second, "test-client"), (80.0, 160.0))
        reset = self.parse(status(ts=second.timestamp + 60, received=2, sent=2))
        self.assertEqual(traffic_rates(second, reset, "test-client"), (None, None))
        reconnected = self.parse(status(ts=second.timestamp + 60, client_id=99999))
        self.assertEqual(
            traffic_rates(second, reconnected, "test-client"), (None, None)
        )


class WatcherTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "status.log"
        self.path.write_text(status())
        self.snapshots = asyncio.Queue()
        self.errors = asyncio.Queue()
        self.reads = 0

        async def read():
            self.reads += 1
            return await asyncio.to_thread(parse_status, self.path)

        self.task = asyncio.create_task(
            watch_status(
                self.path,
                self.snapshots.put_nowait,
                self.errors.put_nowait,
                debounce=0.04,
                read=read,
            )
        )
        self.initial = await self.next_snapshot()

    async def asyncTearDown(self):
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)

    async def next_snapshot(self):
        return await asyncio.wait_for(self.snapshots.get(), timeout=3)

    async def test_idle_no_reads_and_unrelated_file(self):
        count = self.reads
        (self.path.parent / "unrelated.log").write_text("hello")
        await asyncio.sleep(0.25)
        self.assertEqual(self.reads, count)

    async def test_recover_read_permission_without_rewriting_file(self):
        for target in (self.path, self.path.parent):
            with self.subTest(target=target):
                mode = stat.S_IMODE(target.stat().st_mode)
                target.chmod(0)
                try:
                    error = await asyncio.wait_for(self.errors.get(), timeout=3)
                    self.assertIsInstance(error, PermissionError)
                finally:
                    target.chmod(mode)
                self.assertEqual(await self.next_snapshot(), self.initial)

    async def test_inplace_open_file_modify_without_close(self):
        # Mimic OpenVPN: seek, write, truncate, keep fd open.
        with self.path.open("r+") as handle:
            handle.seek(0)
            handle.write(status(ts=self.initial.timestamp + 60, client=False))
            handle.flush()
            handle.truncate()
            result = await self.next_snapshot()
            self.assertEqual(result.sessions, ())

    async def test_atomic_replacement(self):
        other = self.path.with_suffix(".tmp")
        other.write_text(status(ts=self.initial.timestamp + 60, received=99999))
        os.replace(other, self.path)
        result = await self.next_snapshot()
        self.assertEqual(result.sessions[0].received, 99999)

    async def test_delete_and_recreate(self):
        self.path.unlink()
        error = await asyncio.wait_for(self.errors.get(), timeout=3)
        self.assertIsInstance(error, FileNotFoundError)
        self.path.write_text(status(ts=self.initial.timestamp + 60))
        self.assertEqual(
            (await self.next_snapshot()).timestamp, self.initial.timestamp + 60
        )

    async def test_partial_snapshot_rejected_then_recovered(self):
        self.path.write_text(status().removesuffix("END\n"))
        error = await asyncio.wait_for(self.errors.get(), timeout=3)
        self.assertIsInstance(error, StatusError)
        self.assertTrue(self.snapshots.empty())
        self.path.write_text(status(ts=self.initial.timestamp + 60))
        self.assertEqual(
            (await self.next_snapshot()).timestamp, self.initial.timestamp + 60
        )


if __name__ == "__main__":
    unittest.main()
