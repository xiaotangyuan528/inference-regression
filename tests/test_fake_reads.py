"""Use Linux inotify for the same repeated reads and cold files as the TP8 replay."""
from contextlib import closing
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tasks/daily"))
from cache_evidence import FileReads


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux Docker inotify")
class ColdReadTests(unittest.TestCase):
    def test_repeated_tp8_reads_do_not_flood_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            keys = {f"cache-{i}.bin" for i in range(144)}
            for name in keys | {"outside.bin"}:
                (root / name).write_bytes(b"kv")
            with closing(FileReads(root, keys)) as watch:
                (root / "outside.bin").read_bytes()
                self.assertEqual(watch.collect(), [])
                for _ in range(150):
                    for name in keys:
                        (root / name).read_bytes()
                self.assertEqual(watch.collect(), sorted(keys))
                for name in keys:
                    (root / name).read_bytes()
                self.assertEqual(watch.collect(), [])
            self.assertIsNone(watch.fd)

    def test_overflow_never_passes_with_partial_reads(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "a.bin").write_bytes(b"x")
            with closing(FileReads(Path(tmp), {"a.bin"})) as watch:
                event = struct.Struct("iIII")
                wd, = watch.names
                raw = event.pack(wd, 1, 0, 0) + event.pack(-1, 0x4000, 0, 0)
                with patch.object(os, "read", return_value=raw), self.assertRaisesRegex(OSError, "overflow"):
                    watch.collect()
