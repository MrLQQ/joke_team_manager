import json
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "joke_team_manager/scripts/landing.py"


class LandingTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.file = self.root / "LANDING.md"

    def call(self, *args, success=True, stdin=None, path=None):
        p = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--path", str(path or self.file), *args],
            cwd=self.root,
            text=True,
            check=False,
            capture_output=True,
            input=stdin,
        )
        self.assertEqual(p.returncode, 0 if success else 1, p.stderr)
        return json.loads(p.stdout if success else p.stderr)

    def init(self):
        return self.call("init", "--project", "CSV", "--empty", "--goal", "首轮最多显示 20 行")

    def test_new_project_and_no_op(self):
        first = self.init()
        self.assertTrue(first["changed"])
        self.assertEqual(len(first["sections"]), 7)
        text = self.file.read_text(encoding="utf-8")
        self.assertIn("首轮最多显示 20 行", text)
        self.assertIn("尚无可运行版本", text)
        self.assertNotIn("{{", text)
        before = self.file.stat()
        self.assertFalse(self.call("init", "--project", "别的名称")["changed"])
        self.assertFalse(
            self.call(
                "update", "goal", "--expected", first["revision"], "--text", "首轮最多显示 20 行"
            )["changed"]
        )
        self.assertEqual(self.file.stat().st_mtime_ns, before.st_mtime_ns)
        self.assertEqual(list(self.root.iterdir()), [self.file])

    def test_existing_manual_file_preserved(self):
        original = "# 项目\n\n特殊的运行方式\n".encode()
        self.file.write_bytes(original)
        init = self.init()
        self.assertEqual(init["sections"], [])
        self.assertFalse(init["changed"])
        self.call(
            "update", "run", "--expected", init["revision"], "--text", "新内容", success=False
        )
        self.assertEqual(self.file.read_bytes(), original)

    def test_preserve_other_sections_and_reject_stale_revision(self):
        self.init()
        manual = "\n## 备注\n\n手工补充\n"
        text = self.file.read_text(encoding="utf-8") + manual
        self.file.write_bytes(text.replace("\n", "\r\n").encode())
        self.file.chmod(0o640)
        old = self.call("inspect")
        new = self.call(
            "update",
            "run",
            "--text",
            "-",
            "--expected",
            old["revision"],
            stdin="启动测试程序\n核对版本号\n",
        )
        self.assertTrue(new["changed"])
        self.assertEqual(new["edited"], [])
        self.assertNotEqual(new["revision"], old["revision"])
        self.call(
            "update", "verify", "--text", "覆盖", "--expected", old["revision"], success=False
        )
        data = self.file.read_bytes()
        self.assertNotIn(b"\n", data.replace(b"\r\n", b""))
        self.assertIn("启动测试程序\r\n核对版本号".encode(), data)
        self.assertIn("首轮最多显示 20 行".encode(), data)
        self.assertIn("手工补充".encode(), data)
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(self.file.stat().st_mode), 0o640)

    def test_merge_manual_content_only_after_review(self):
        self.init()
        self.file.write_bytes(
            self.file.read_bytes().replace("首轮最多".encode(), "首轮仅".encode())
        )
        check = self.call("inspect")
        self.assertEqual(check["edited"], ["goal"])
        args = (
            "update",
            "goal",
            "--expected",
            check["revision"],
            "--text",
            "首轮仅显示 20 行，排除表头",
        )
        self.call(*args, success=False)
        self.assertEqual(self.call(*args, "--merged")["edited"], [])

    def test_indented_markdown_and_no_final_newline(self):
        self.init()
        self.file.write_bytes(self.file.read_bytes().rstrip(b"\n").replace(b"\n", b"\r\n"))
        rev = self.call("inspect")["revision"]
        self.call("update", "limits", "--text", "    code", "--expected", rev)
        self.assertTrue(self.file.read_bytes().endswith(b"\r\n    code\r\n<!-- /jtm:limits -->"))

    def test_write_lock_and_malformed_markers(self):
        rev = self.init()["revision"]
        args = ("update", "goal", "--expected", rev, "--text")
        self.call(*args, "<!-- /jtm:run -->", success=False)
        lock = self.root / ".LANDING.md.jtm-lock"
        lock.mkdir()
        self.call(*args, "被阻止", success=False)
        self.assertEqual(self.call("inspect")["revision"], rev)
        self.assertTrue(lock.is_dir())
        self.file.write_bytes(self.file.read_bytes() * 2)
        self.call("inspect", success=False)

    def test_path_guards(self):
        self.call("inspect", success=False)
        self.assertEqual(list(self.root.iterdir()), [])
        self.call("init", "--project", "demo", path=self.root / "other.py", success=False)
        self.call(
            "init", "--project", "demo", path=self.root / "sub" / ".." / "dest.md", success=False
        )
        dest = self.root / "target.md"
        dest.write_text("原文", encoding="utf-8")
        try:
            self.file.symlink_to(dest)
        except OSError:
            self.skipTest("本机未开放符号链接")
        self.call("init", "--project", "demo", success=False)
        self.assertEqual(dest.read_text(encoding="utf-8"), "原文")


if __name__ == "__main__":
    unittest.main()
