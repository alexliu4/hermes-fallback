"""Exercise the actual Bash installer in temporary homes with a stand-in Hermes CLI."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = "model-fallback-heuristic"
STUB = """#!/bin/bash
set -eu
test -z "${OPENROUTER_API_KEY:-}" || exit 71
test -z "${NOUS_API_KEY:-}" || exit 72
test "$HERMES_HOME" = "$HOME/.hermes" || exit 73
if [[ $1 == plugins ]]; then
  echo 'modified: true' > "$HERMES_HOME/config.yaml"
  case "${MODE:-}" in
    fail) exit 1;;
    signal) kill -TERM "$PPID";;
  esac
elif [[ $2 == verify-install && ${MODE:-} != wrong ]]; then
  echo 'Verified model-fallback-heuristic 0.4.1'
fi
"""


class Installer(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "current home"
        self.profile = self.home / ".hermes"
        self.plugin = self.profile / "plugins" / PLUGIN
        self.plugin.mkdir(parents=True)
        (self.plugin / "old").touch()
        self.config = self.profile / "config.yaml"
        self.config.write_text("original: true\n")
        stub = self.root / "hermes"
        stub.write_text(STUB)
        stub.chmod(0o700)
        self.env = dict(HOME=str(self.home), HERMES_HOME=str(self.profile),
                        TMPDIR=str(self.root), PATH=str(self.root)+os.pathsep+os.environ["PATH"])

    def invoke(self, mode, script=ROOT / "install-local.sh", *args):
        return subprocess.run(["bash", str(script), *args], env=dict(self.env, MODE=mode),
                              capture_output=True, text=True, timeout=20)

    def unchanged(self):
        self.assertEqual(self.config.read_text(), "original: true\n")
        self.assertTrue((self.plugin / "old").exists())
        self.assertFalse((self.profile / "fallback-backups/install.lock").exists())

    def test_failure_rollback(self):
        for mode in ("signal", "fail", "wrong"):
            with self.subTest(mode=mode):
                self.assertNotEqual(self.invoke(mode).returncode, 0)
                self.unchanged()

    def test_valid_stage_and_backup(self):
        result = self.invoke("ok")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.plugin / "reliability.py").exists())
        self.assertEqual(len(list(self.profile.glob("fallback-backups/install.*/previous/old"))), 1)

    def test_syntax_error_keeps_original(self):
        src = self.root / "bad"
        src.mkdir()
        for path in [*ROOT.glob("*.py"), ROOT/"plugin.yaml", ROOT/"install-local.sh"]:
            shutil.copy(path, src)
        (src / "cli.py").write_text("invalid =")
        self.assertNotEqual(self.invoke("ok", src/"install-local.sh").returncode, 0)
        self.unchanged()

    def test_lab_excludes_production_home_and_secrets(self):
        self.env.update(OPENROUTER_API_KEY="fake", NOUS_API_KEY="fake")
        result = self.invoke("ok", ROOT / "test-profile.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        lab, = self.root.glob("hermes-fallback.*")
        self.assertTrue((lab/".hermes"/"plugins"/PLUGIN/"reliability.py").is_file())
        self.assertNotEqual(self.invoke("ok", ROOT/"test-profile.sh", str(self.home), "install").returncode, 0)
        self.unchanged()
