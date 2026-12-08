import unittest

from opibackuper.config import CONFIG_VERSION, Config
from opibackuper.models import DirType


V1_CONFIG = {
    "version": 1,
    "scan_roots": ["~", "~/Documents"],
    "output_dir": "~/old-backups",
    "archive_prefix": "old-prefix",
    "archive_format": "tar.gz",
    "compression_level": 9,
    "max_file_size_mb": 200,
    "exclude_dirs": [".git", "node_modules"],
    "exclude_files": ["Thumbs.db"],
    "exclude_exts": [".o", ".log"],
    "extra_excludes": ["secret/*"],
    "extra_includes": ["secret/keep.txt"],
    "follow_symlinks": True,
}


class TestConfigMigration(unittest.TestCase):
    def test_v1_auto_migrates(self):
        cfg = Config.from_dict(V1_CONFIG)
        self.assertEqual(cfg.version, CONFIG_VERSION)
        self.assertEqual(cfg.backup_root, "~/old-backups")
        self.assertEqual(cfg.import_root, "~/old-backups")
        self.assertEqual(cfg.archive_format, "tar.gz")
        self.assertEqual(cfg.compression_level, 9)
        self.assertEqual(cfg.max_file_size_mb, 200)
        self.assertTrue(cfg.follow_symlinks)

        scheme = cfg.get_active_scheme()
        self.assertEqual(scheme.name, "迁移方案 V1")
        self.assertEqual(scheme.archive_prefix, "old-prefix")
        self.assertEqual(scheme.exclude_dirs, [".git", "node_modules"])
        self.assertEqual(scheme.exclude_files, ["Thumbs.db"])
        self.assertEqual(scheme.exclude_exts, [".o", ".log"])
        self.assertEqual(scheme.extra_excludes, ["secret/*"])
        self.assertEqual(scheme.extra_includes, ["secret/keep.txt"])
        kinds = {d.kind for d in scheme.source_dirs}
        self.assertIn(DirType.PROJECT_SOURCE, kinds)
        self.assertIn(DirType.DOC, kinds)

    def test_v2_roundtrip(self):
        cfg = Config()
        data = cfg.to_dict()
        restored = Config.from_dict(data)
        self.assertEqual(restored.version, CONFIG_VERSION)
        self.assertEqual(len(restored.schemes), len(cfg.schemes))
        self.assertEqual(restored.space.budget_ratio, 0.5)
        self.assertEqual(restored.reminder.time, "23:00")

    def test_overlap_validation(self):
        cfg = Config()
        cfg.backup_root = "/tmp/backup"
        cfg.session = {}
        scheme = cfg.get_active_scheme()
        scheme.source_dirs = []
        cfg.validate_active_paths()
        from opibackuper.models import DirType, SourceDir

        scheme.source_dirs = [SourceDir("/tmp/backup/project", DirType.PROJECT_SOURCE)]
        with self.assertRaises(ValueError):
            cfg.validate_active_paths()

        scheme.source_dirs = [SourceDir("/mnt/tf-system-copy/26-09-25-back", DirType.PROJECT_SOURCE)]
        cfg.validate_active_paths()

    def test_session_roundtrip(self):
        cfg = Config()
        cfg.session = {"backup_root": "/mnt/tf", "restore_target": "/tmp/restore"}
        restored = Config.from_dict(cfg.to_dict())
        self.assertEqual(restored.session["backup_root"], "/mnt/tf")
        self.assertEqual(restored.session["restore_target"], "/tmp/restore")

    def test_invalid_values_fallback(self):
        cfg = Config.from_dict({"version": 2, "archive_format": "rar", "space": {"budget_ratio": "bad"}})
        self.assertEqual(cfg.archive_format, "zip")
        self.assertEqual(cfg.space.budget_ratio, 0.5)


if __name__ == "__main__":
    unittest.main()
