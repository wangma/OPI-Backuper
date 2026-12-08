import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from opibackuper.config import Config
from opibackuper.models import PackageType, ScanResult, Trigger
from opibackuper.packer import Packer
from opibackuper.space import SpaceExhausted, SpaceMonitor


class TestSpaceMonitor(unittest.TestCase):
    def test_budget_is_fixed_half(self):
        cfg = Config()
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch(
                "opibackuper.space.shutil.disk_usage",
                return_value=SimpleNamespace(total=1000, used=400, free=600),
            ):
                monitor = SpaceMonitor(cfg, Path(tmp))
                self.assertEqual(monitor.budget_bytes, 300)
                snap = monitor.snapshot(normal_estimate=320, degraded_estimate=200)
                self.assertFalse(snap.normal_ok)
                self.assertTrue(snap.degraded_ok)

    def test_write_monitor_raises_below_minimum(self):
        cfg = Config()
        cfg.space.min_free_mb = 1
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch(
                "opibackuper.space.shutil.disk_usage",
                return_value=SimpleNamespace(total=1000, used=999, free=1),
            ):
                monitor = SpaceMonitor(cfg, Path(tmp))
                with self.assertRaises(SpaceExhausted):
                    monitor.check_during_write("test")


class TestPackerNaming(unittest.TestCase):
    def test_degraded_marker_in_filename(self):
        cfg = Config()
        scheme = cfg.get_active_scheme()
        with tempfile.TemporaryDirectory() as tmp:
            monitor = mock.Mock()
            monitor.snapshots = []
            monitor.check_during_write = mock.Mock()
            packer = Packer(
                cfg,
                scheme,
                ScanResult(),
                monitor,
                PackageType.DEGRADED,
                Trigger.TIMEOUT,
                degraded_reason="超时自动降级",
            )
            name = packer._archive_name()
            self.assertIn("降级", name)
            self.assertTrue(name.endswith(".zip"))


if __name__ == "__main__":
    unittest.main()
