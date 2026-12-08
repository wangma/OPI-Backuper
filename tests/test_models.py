import unittest

from opibackuper.models import (
    Counts,
    DirType,
    PackageMeta,
    PackageType,
    ScanEntry,
    ScanResult,
    SourceDir,
)


class TestModels(unittest.TestCase):
    def test_dir_type_degraded_scope(self):
        self.assertTrue(DirType.PROJECT_SOURCE.in_degraded)
        self.assertTrue(DirType.DOC.in_degraded)
        self.assertFalse(DirType.CONFIG.in_degraded)
        self.assertFalse(DirType.DEPENDENCY.in_degraded)
        self.assertFalse(DirType.INSTALLER.in_degraded)

    def test_scan_result_entries_for(self):
        result = ScanResult()
        result.entries = [
            ScanEntry(path=None, rel="a.py", kind=DirType.PROJECT_SOURCE, size=1),
            ScanEntry(path=None, rel="b.md", kind=DirType.DOC, size=2),
            ScanEntry(path=None, rel="c.deb", kind=DirType.INSTALLER, size=3),
        ]
        result.normal.add(1)
        result.normal.add(2)
        result.normal.add(3)
        result.degraded.add(1)
        result.degraded.add(2)
        self.assertEqual(result.normal.files, 3)
        self.assertEqual(result.degraded.bytes, 3)
        self.assertEqual(len(result.entries_for(PackageType.DEGRADED)), 2)
        self.assertEqual(len(result.entries_for(PackageType.NORMAL)), 3)

    def test_source_dir_roundtrip(self):
        src = SourceDir("~/project", DirType.PROJECT_SOURCE)
        data = src.to_dict()
        self.assertEqual(data["kind"], "project_source")
        restored = SourceDir.from_dict(data)
        self.assertEqual(restored.path, "~/project")
        self.assertEqual(restored.kind, DirType.PROJECT_SOURCE)

    def test_package_meta_roundtrip(self):
        meta = PackageMeta(
            package_type=PackageType.DEGRADED,
            created_at="2026-12-08T23:00:00",
            host="opi",
            scheme_name="项目源码+文档方案",
            source_home="/home/pi",
            archive_name="opi-backup-opi-20261208-230000-降级.zip",
            file_count=2,
            total_bytes=10,
        )
        restored = PackageMeta.from_dict(meta.to_dict())
        self.assertEqual(restored.package_type, PackageType.DEGRADED)
        self.assertEqual(restored.archive_name, meta.archive_name)
        self.assertEqual(restored.total_bytes, 10)


if __name__ == "__main__":
    unittest.main()
