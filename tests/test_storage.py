import importlib.machinery
import importlib.util
from collections import Counter
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("lsc", str(ROOT / "linux-socket-collector"))
spec = importlib.util.spec_from_loader(loader.name, loader)
lsc = importlib.util.module_from_spec(spec)
loader.exec_module(lsc)


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.config = dict(max_bytes=1024 * 1024, segment_bytes=64 * 1024,
                           min_free_bytes=0, flush_interval_ms=5000)
        self.counts = Counter()
        self.store = lsc.SegmentStore(self.path, self.config, self.counts)
        self.addCleanup(lambda: self.store and self.store.close())

    def reopen(self):
        self.store.close()
        self.store = None
        self.store = lsc.SegmentStore(self.path, self.config, self.counts)

    def fill(self, count=400):
        for i in range(count):
            self.store.append({"i": i, "data": "x" * 8000})
            self.assertLessEqual(self.store.total, self.config["max_bytes"])
        self.store.flush()

    def segments(self):
        return sorted(p for p in self.path.glob("*.jsonl") if not p.is_symlink() and p.is_file())

    def test_fifo_capacity_restart_shrink(self):
        self.fill()
        files = self.segments()
        self.assertLessEqual(sum(p.stat().st_size for p in files), self.config["max_bytes"])
        self.assertEqual(sum(p.stat().st_size for p in files), self.store.total)
        self.assertTrue(all(p.stat().st_size <= self.config["segment_bytes"] for p in files))
        rows = [json.loads(line)["i"] for p in files for line in p.read_text().splitlines()]
        self.assertEqual(rows, list(range(rows[0], 400)))
        self.assertGreater(rows[0], 0)
        self.assertGreater(self.counts["segments_pruned"], 0)
        last = files[-1]
        self.reopen()
        self.store.append({"i": 400})
        self.store.flush()
        self.assertGreater(self.segments()[-1].name, last.name)
        self.config["max_bytes"] = 128 * 1024
        self.reopen()
        self.assertLessEqual(self.store.total, self.config["max_bytes"])
        self.store.append({"i": 401})
        self.store.flush()
        self.assertLessEqual(sum(p.stat().st_size for p in self.segments()), self.config["max_bytes"])

    def test_unknown_files_and_symlinks(self):
        unknown = self.path / "unrelated"
        unknown.write_text("keep")
        (self.path / "000000000001.jsonl").symlink_to(unknown)
        (self.path / "000000000002.jsonl").mkdir()
        self.reopen()
        self.fill()
        self.assertEqual(unknown.read_text(), "keep")
        self.assertTrue((self.path / "000000000001.jsonl").is_symlink())
        self.assertTrue((self.path / "000000000002.jsonl").is_dir())

    def test_low_space_and_oversize(self):
        self.config["min_free_bytes"] = 2**100
        self.store.check_space()
        self.store.append({"i": 1})
        self.assertEqual(self.store.total, 0)
        self.config["min_free_bytes"] = 0
        self.store.check_space()
        self.store.append({"data": "x" * self.config["segment_bytes"]})
        self.assertEqual(self.counts["records_dropped"], 2)
        self.store.append({"i": 2})
        self.assertGreater(self.store.total, 0)

    def test_delete_failure_drops_without_growth(self):
        self.config.update(max_bytes=100, segment_bytes=50)
        self.store.append({"x": "a" * 33})
        self.store.append({"x": "b" * 33})
        before = self.store.total
        with patch.object(Path, "unlink", side_effect=PermissionError("simulated")):
            self.store.append({"x": "c" * 33})
        self.assertEqual(self.store.total, before)
        self.assertEqual(self.counts["records_dropped"], 1)
        self.assertEqual(self.counts["storage_errors"], 1)

    def test_lock(self):
        with self.assertRaises(BlockingIOError):
            lsc.SegmentStore(self.path, self.config, self.counts)

    def test_partial_tail_preserved(self):
        self.store.append({"i": 1})
        self.store.flush()
        path = self.segments()[0]
        self.store.close()
        self.store = None
        with path.open("ab") as f:
            f.write(b'{"partial":')
        self.store = lsc.SegmentStore(self.path, self.config, self.counts)
        self.store.append({"i": 2})
        self.store.flush()
        self.assertTrue(path.read_bytes().endswith(b'{"partial":'))
        self.assertEqual(len(self.segments()), 2)

    def test_write_error_is_fatal(self):
        self.store.append({"i": 1})
        with patch.object(self.store.file, "write", side_effect=OSError("simulated")):
            with self.assertRaises(OSError):
                self.store.append({"i": 2})
        self.assertEqual(self.counts["storage_errors"], 1)
        self.assertEqual(self.counts["records_dropped"], 1)

    def test_flush_error_is_fatal(self):
        self.store.append({"i": 1})
        with patch.object(self.store.file, "flush", side_effect=OSError("simulated")):
            with self.assertRaises(OSError):
                self.store.flush()
        self.assertEqual(self.counts["storage_errors"], 1)


if __name__ == "__main__":
    unittest.main()
