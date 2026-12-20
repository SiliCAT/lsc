from collections import Counter
import errno
import struct
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from test_storage import lsc, ROOT


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.provider = lsc.NetlinkProvider()
        self.addCleanup(self.provider.close)

    def udp(self, family):
        try:
            s = socket.socket(family, socket.SOCK_DGRAM)
            s.bind(("127.0.0.1" if family == socket.AF_INET else "::1", 0))
        except OSError as error:
            if 's' in locals():
                s.close()
            self.skipTest(f"UDP unavailable: {error}")
        self.addCleanup(s.close)
        return s

    def dump(self):
        try:
            return self.provider.collect()
        except OSError as error:
            if error.errno in (errno.EPERM, errno.EACCES, errno.EAFNOSUPPORT, errno.EPROTONOSUPPORT):
                self.skipTest(f"Netlink unavailable: {error}")
            raise

    def by_socket(self, sock, rows):
        inode = int(os.readlink(f"/proc/self/fd/{sock.fileno()}")[8:-1])
        return next(row for row in rows if row["inode"] == inode)

    def test_fd_association_without_netlink(self):
        sock = self.udp(socket.AF_INET)
        inode = int(os.readlink(f"/proc/self/fd/{sock.fileno()}")[8:-1])
        comm = Path("/proc/self/comm").read_text().rstrip("\n")
        processes = lsc.discover([{"name": "self", "comm": comm}],
                                os.readlink("/proc/self/ns/net"), Counter())
        self.assertIn(os.getpid(), processes)
        owners = lsc.fd_owners(processes, Counter())
        self.assertIn(os.getpid(), [o["pid"] for o in owners[inode]])
        sock.close()
        self.assertNotIn(inode, lsc.fd_owners(processes, Counter()))

    def test_decode_realistic_skmem_payload(self):
        payload = bytearray(72)
        payload[0] = socket.AF_INET
        struct.pack_into("!HH", payload, 4, 19002, 8443)
        payload[8:12] = socket.inet_aton("127.0.0.1")
        payload[24:28] = socket.inet_aton("192.0.2.1")
        struct.pack_into("=III", payload, 40, 2, 9, 10)
        struct.pack_into("=IIIII", payload, 52, 0, 123, 456, 989, 12345)
        payload += struct.pack("=HH9I", 40, 7, 1, 32, 3, 64, 5, 6, 7, 8, 9)
        row = lsc.decode_socket(payload, socket.AF_INET)
        self.assertEqual((row["local"], row["peer"], row["port"], row["peer_port"]),
                         ("127.0.0.1", "192.0.2.1", 19002, 8443))
        self.assertEqual(row["cookie"], [9, 10])
        self.assertEqual(row["inode"], 12345)
        self.assertEqual(row["skmem"]["rb"], 32)
        self.assertEqual(row["skmem"]["d"], 9)

    def test_foreground_lifecycle_without_netlink_requirement(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            config = base / "config.toml"
            config.write_text("[collector]\nstatus_interval_ms=200\n[storage]\nmin_free_bytes=0\nflush_interval_ms=200\n")
            args = [sys.executable, str(ROOT / "linux-socket-collector"),
                    "--config", str(config), "--state-dir", str(base / "state"),
                    "--runtime-dir", str(base / "run")]
            child = subprocess.Popen(args, stderr=subprocess.PIPE)
            try:
                time.sleep(1.2)
                child.terminate()
                _, errors = child.communicate(timeout=5)
                self.assertEqual(child.returncode, 0, errors.decode())
            finally:
                if child.poll() is None:
                    child.kill()
                    child.communicate()
            status = json.loads((base / "run/status.json").read_text())
            self.assertEqual(status["state"], "stopped")
            self.assertGreaterEqual(status["resource_samples"], 1)
            self.assertGreater(status["socket_samples"] + status["netlink_errors"], 0)
            records = [json.loads(line) for p in (base / "state").glob("*.jsonl")
                       for line in p.read_text().splitlines()]
            self.assertEqual(records[0]["event"], "start")
            self.assertEqual(records[-1]["event"], "stop")

    def test_ipv4_dynamic_association_and_close(self):
        sock = self.udp(socket.AF_INET)
        rows = self.dump()
        row = self.by_socket(sock, rows)
        self.assertEqual(row["port"], sock.getsockname()[1])
        self.assertIn("rb", row["skmem"])
        counts = Counter()
        comm = Path("/proc/self/comm").read_text().rstrip("\n")
        processes = lsc.discover([{"name": "self", "comm": comm}],
                                os.readlink("/proc/self/ns/net"), counts)
        self.assertIn(os.getpid(), processes)
        owners = lsc.fd_owners(processes, counts)
        row["owners"] = owners[row["inode"]]
        self.assertIn(os.getpid(), [o["pid"] for o in row["owners"]])
        previous = {lsc.socket_key(row): row}
        self.assertEqual([e for e, _ in lsc.socket_events({}, previous)],
                         ["socket_discovered", "socket_associated"])
        port = sock.getsockname()[1]
        sock.close()
        current = {lsc.socket_key(r): r for r in self.dump()}
        self.assertNotIn(lsc.socket_key(row), current)
        self.assertEqual([e for e, _ in lsc.socket_events(previous, {})],
                         ["socket_disappeared"])
        # Port reuse must not preserve identity.
        second = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(second.close)
        second.bind(("127.0.0.1", port))
        self.assertNotEqual(lsc.socket_key(row), lsc.socket_key(self.by_socket(second, self.dump())))

    def test_ipv6(self):
        sock = self.udp(socket.AF_INET6)
        row = self.by_socket(sock, self.dump())
        self.assertEqual(row["family"], socket.AF_INET6)
        self.assertEqual(row["local"], "::1")

    def test_dual_stack(self):
        try:
            sock = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
            self.addCleanup(sock.close)
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            sock.bind(("::", 0))
        except OSError as error:
            self.skipTest(str(error))
        row = self.by_socket(sock, self.dump())
        self.assertEqual(row["family"], socket.AF_INET6)
        self.assertEqual(row["local"], "::")

    def test_raw_resources(self):
        counts = Counter()
        known = lsc.read_stat(Path("/proc/self/stat"))
        known["targets"] = ["self"]
        row = lsc.process_resources({os.getpid(): known}, counts)[0]
        self.assertEqual(row["starttime"], known["starttime"])
        self.assertGreater(row["fd_count"], 0)
        self.assertIn("VmRSS", row["status"])
        system = lsc.system_resources(counts)
        self.assertIn("meminfo", system)
        self.assertIn("net/snmp", system)

    def test_deadlines_skip_without_catchup(self):
        self.assertEqual(lsc.next_deadline(100, 20, 100), (120, 0))
        self.assertEqual(lsc.next_deadline(100, 20, 161), (180, 3))

    def test_invalid_config(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "bad.toml"
            for value in ("0", "-1", "true", '"200"'):
                path.write_text(f"[collector]\nsocket_interval_ms={value}\n")
                with self.assertRaises(ValueError):
                    lsc.load_config(path)
            path.write_text("[storage]\nmax_bytes=4\nsegment_bytes=5\n")
            with self.assertRaises(ValueError):
                lsc.load_config(path)

    def test_failed_dump_does_not_update(self):
        with tempfile.TemporaryDirectory() as td:
            counts = Counter()
            config = lsc.load_config(ROOT / "config.toml")
            store = lsc.SegmentStore(Path(td) / "state", config["storage"], counts)
            self.addCleanup(store.close)
            c = lsc.Collector(config, store, Path(td) / "run", counts)
            self.addCleanup(c.provider.close)
            old = {(1, 2, 3): {"owners": []}}
            c.previous = old
            with patch.object(c.provider, "collect", side_effect=lsc.NetlinkError("simulated")):
                c.sockets()
            self.assertIs(c.previous, old)
            self.assertEqual(counts["netlink_errors"], 1)
            self.assertEqual(counts["socket_samples"], 0)

    def test_netlink_request_and_multipart_reply(self):
        provider = lsc.NetlinkProvider()
        fd = Mock()
        provider.fd = fd
        body = bytearray(72)
        body[0] = socket.AF_INET
        body[8:12] = socket.inet_aton("127.0.0.1")
        body += struct.pack("=HH9I", 40, 7, *range(9))
        def message(kind, payload, flags=2, seq=1):
            return struct.pack("=IHHII", 16 + len(payload), kind, flags, seq, 0) + payload
        fd.recvmsg.side_effect = [(message(20, body), [], 0, (0, 0)),
                                  (message(3, struct.pack("=i", 0)), [], 0, (0, 0))]
        rows = provider.dump_family(socket.AF_INET)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["skmem"]["d"], 8)
        request, destination = fd.sendto.call_args.args
        self.assertEqual(destination, (0, 0))
        self.assertEqual(struct.unpack_from("=IHHII", request), (72, 20, 0x301, 1, 0))
        self.assertEqual(struct.unpack_from("=BBBBI", request, 16),
                         (socket.AF_INET, socket.IPPROTO_UDP, 64, 0, 0xffffffff))

    def test_netlink_interrupt_and_truncation_close_fd(self):
        for flags, msg_flags, seq in ((0x10, 0, 1), (0, socket.MSG_TRUNC, 1), (0, 0, 99)):
            provider = lsc.NetlinkProvider()
            fd = Mock()
            provider.fd = fd
            data = struct.pack("=IHHIIi", 20, 3, flags, seq, 0, 0)
            fd.recvmsg.return_value = (data, [], msg_flags, (0, 0))
            with self.assertRaises(lsc.NetlinkError):
                provider.collect()
            fd.close.assert_called_once()
            self.assertIsNone(provider.fd)
            self.assertEqual(fd.sendto.call_count, 1)

    def test_malformed_message(self):
        with self.assertRaises(lsc.NetlinkError):
            lsc.decode_socket(b"short", socket.AF_INET)

    def test_foreground_dynamic_process(self):
        self.dump()  # explicit admission if environment has no Netlink provider
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            config = base / "config.toml"
            config.write_text('[collector]\nsocket_interval_ms=200\nresource_interval_ms=1000\n'
                              'status_interval_ms=200\n[storage]\nmin_free_bytes=0\n'
                              'flush_interval_ms=200\n[[targets]]\nname="dynamic"\ncomm="lsc-test-udp"\n')
            args = [sys.executable, str(ROOT / "linux-socket-collector"),
                    "--config", str(config), "--state-dir", str(base / "state"),
                    "--runtime-dir", str(base / "run")]
            with subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) as collector:
                children = []
                child_code = ('import socket,time; from pathlib import Path; '
                              'Path("/proc/self/comm").write_text("lsc-test-udp"); '
                              's=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); '
                              's.bind(("127.0.0.1",0)); print(s.getsockname()[1],flush=True); '
                              'time.sleep(30)')
                try:
                    time.sleep(0.4)
                    for _ in range(2):
                        with subprocess.Popen([sys.executable, "-c", child_code],
                                              stdout=subprocess.PIPE) as child:
                            port = int(child.stdout.readline())
                            children.append((child.pid, port))
                            time.sleep(1.5)
                            child.terminate()
                            child.wait(timeout=3)
                        time.sleep(0.45)
                    collector.send_signal(signal.SIGTERM)
                    _, errors = collector.communicate(timeout=5)
                    self.assertEqual(collector.returncode, 0, errors.decode())
                finally:
                    if collector.poll() is None:
                        collector.kill()
                        collector.wait()
            records = [json.loads(line) for p in sorted((base / "state").glob("*.jsonl"))
                       for line in p.read_text().splitlines()]
            for pid, port in children:
                events = [r for r in records if r["type"] == "event" and r["socket"]["port"] == port]
                self.assertIn("socket_discovered", [r["event"] for r in events])
                self.assertIn("socket_disappeared", [r["event"] for r in events])
                self.assertTrue(any(r["event"] == "socket_associated" and
                                    pid in [o["pid"] for o in r["socket"]["owners"]] for r in events))
            status = json.loads((base / "run/status.json").read_text())
            self.assertEqual(status["state"], "stopped")
            self.assertGreater(status["socket_samples"], 0)
            self.assertEqual(status["netlink_errors"], 0)
            self.assertEqual(records[-1]["event"], "stop")
            self.assertTrue(all(r["boot_id"] and r["netns"] for r in records))


if __name__ == "__main__":
    unittest.main()
