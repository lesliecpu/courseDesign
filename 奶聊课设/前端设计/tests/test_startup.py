"""后端解释器配置回归；不启动模型，不修改已有数据库。"""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

spec = importlib.util.spec_from_file_location("frontend_app", Path(__file__).resolve().parents[1] / "app.py")
frontend = importlib.util.module_from_spec(spec)
spec.loader.exec_module(frontend)


class BackendStartupTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows launcher")
    def test_launcher_skips_broken_project_environment(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            script = root / "find_python.cmd"
            shutil.copy2(Path(frontend.__file__).with_name("find_python.cmd"), script)
            (root / ".venv" / "Scripts" / "python.exe").mkdir(parents=True)
            env = {**os.environ, "PATH": str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"]}
            env.pop("SMARTCHAT_PYTHON", None)
            result = subprocess.run(["cmd", "/d", "/c", str(script)], env=env,
                                    capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(b'Using Python: "python"', result.stdout)

    def test_missing_python_reports_config_before_creating_database(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            runtime = root / ".runtime"
            runtime.mkdir()
            missing = root / "missing-python.exe"
            config = runtime / "agent.json"
            config.write_text(json.dumps({"python": str(missing)}), encoding="utf-8")
            with patch.object(frontend, "ROOT", root), patch.object(frontend.subprocess, "Popen") as popen:
                with self.assertRaises(RuntimeError) as error:
                    frontend.start_backend()
                self.assertIn(str(missing), str(error.exception))
                self.assertIn(str(config), str(error.exception))
                popen.assert_not_called()
            self.assertFalse((runtime / "chat.db").exists())
            self.assertFalse((runtime / "backend.log").exists())

    def test_configured_and_default_python_are_used(self):
        for configured in (True, False):
            with self.subTest(configured=configured), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                runtime = root / ".runtime"
                runtime.mkdir()
                config = {"python": sys.executable} if configured else {}
                (runtime / "agent.json").write_text(json.dumps(config), encoding="utf-8")
                database = root / "test.db"
                database.touch()
                process = Mock()
                with patch.object(frontend, "ROOT", root), \
                        patch.object(frontend.subprocess, "Popen", return_value=process) as popen, \
                        patch.object(frontend.socket, "socket"), \
                        patch.object(frontend.socket, "create_connection"):
                    started, log, _ = frontend.start_backend(database)
                    try:
                        self.assertIs(started, process)
                        self.assertEqual(popen.call_args.args[0][0], sys.executable)
                    finally:
                        log.close()


if __name__ == "__main__":
    unittest.main()
