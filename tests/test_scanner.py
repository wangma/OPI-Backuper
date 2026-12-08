import tempfile
import unittest
from pathlib import Path
from unittest import mock

from opibackuper.config import Config
from opibackuper.models import DirType, Scheme, SourceDir
from opibackuper.scanner import Scanner


class TestScanner(unittest.TestCase):
    def test_dual_estimate_and_relative_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / "project").mkdir()
            (home / "Documents").mkdir()
            (home / "Downloads").mkdir()
            (home / "project" / "main.py").write_text("print(1)", encoding="utf-8")
            (home / "Documents" / "note.md").write_text("# note", encoding="utf-8")
            (home / "Downloads" / "pkg.deb").write_bytes(b"x" * 100)

            cfg = Config()
            scheme = Scheme(
                name="测试方案",
                source_dirs=[
                    SourceDir("~/project", DirType.PROJECT_SOURCE),
                    SourceDir("~/Documents", DirType.DOC),
                    SourceDir("~/Downloads", DirType.INSTALLER),
                ],
            )
            with mock.patch("opibackuper.scanner.Path.home", return_value=home):
                scanner = Scanner(cfg, scheme)
                result = scanner.scan()

            rels = {e.rel for e in result.entries}
            self.assertIn("project/main.py", rels)
            self.assertIn("Documents/note.md", rels)
            self.assertIn("Downloads/pkg.deb", rels)
            self.assertEqual(result.normal.files, 3)
            self.assertEqual(result.degraded.files, 2)
            self.assertEqual(result.degraded.bytes, len("print(1)") + len("# note"))
            self.assertTrue(all(not e.rel.startswith("/") for e in result.entries))

    def test_exclude_and_force_include(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / "project").mkdir()
            (home / "project" / "skip.log").write_text("x", encoding="utf-8")
            (home / "project" / "keep.log").write_text("y", encoding="utf-8")
            cfg = Config()
            scheme = Scheme(
                name="规则测试",
                source_dirs=[SourceDir("~/project", DirType.PROJECT_SOURCE)],
                exclude_files=["*.log"],
                extra_includes=["project/keep.log"],
            )
            with mock.patch("opibackuper.scanner.Path.home", return_value=home):
                result = Scanner(cfg, scheme).scan()
            rels = {e.rel for e in result.entries}
            self.assertNotIn("project/skip.log", rels)
            self.assertIn("project/keep.log", rels)


    def test_home_dotfiles_excluded_but_project_dotfiles_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".bashrc").write_text("export X=1", encoding="utf-8")
            (home / ".ssh").mkdir()
            (home / ".ssh" / "id_ed25519").write_text("secret", encoding="utf-8")
            (home / "project").mkdir()
            (home / "project" / ".gitignore").write_text("*.pyc", encoding="utf-8")

            cfg = Config()
            scheme = Scheme(
                name="dotfile-test",
                source_dirs=[SourceDir("~", DirType.PROJECT_SOURCE)],
                exclude_home_dotfiles=True,
            )
            with mock.patch("opibackuper.scanner.Path.home", return_value=home):
                result = Scanner(cfg, scheme).scan()
            rels = {e.rel for e in result.entries}
            self.assertNotIn(".bashrc", rels)
            self.assertNotIn(".ssh/id_ed25519", rels)
            self.assertIn("project/.gitignore", rels)


    def test_source_outside_home_allowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "oldsystem"
            work.mkdir()
            (work / "main.py").write_text("x=1", encoding="utf-8")
            cfg = Config()
            scheme = Scheme(
                name="external",
                source_dirs=[SourceDir(str(work), DirType.PROJECT_SOURCE)],
            )
            with mock.patch("opibackuper.scanner.Path.home", return_value=Path("/home/someone")):
                result = Scanner(cfg, scheme).scan()
            rels = {e.rel for e in result.entries}
            self.assertIn("oldsystem/main.py", rels)


if __name__ == "__main__":
    unittest.main()
