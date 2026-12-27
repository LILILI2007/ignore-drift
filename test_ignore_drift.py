import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import ignore_drift as drift


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "work tree"
        self.repo.mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        self.env.update(HOME=str(self.root), XDG_CONFIG_HOME=str(self.root))
        self.git("init", "--template=", "-q")
        (self.root / "empty").touch()
        self.git("config", "core.excludesFile", str(self.root / "empty"))

    def git(self, *args):
        return subprocess.check_output(["git", "-C", self.repo, *args], env=self.env)

    def cli(self, *args, code=0, repo=None):
        p = subprocess.run([sys.executable, "-I", drift.__file__, "-C", repo or self.repo, *args],
                           capture_output=True, env=self.env)
        self.assertEqual(p.returncode, code, p.stderr)
        return p

    def fixture(self):
        (self.repo / ".gitignore").write_bytes(b"*.tmp\n*.log\n!keep.LOG\n")
        for name in ["private.TMP", "keep.log", "same", "both.tmp"]:
            (self.repo / name).write_bytes(b"content")

    def test_redaction(self):
        self.fixture()
        result = self.cli("--json", code=1)
        self.assertNotIn(b"private", result.stdout + result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["only_true"], {"count": 1})
        self.assertEqual(data["only_false"], {"count": 1})
        self.assertTrue(data["complete"])

    def test_git_dry_run(self):
        self.fixture()
        before = self.git("ls-files", "-s")
        report = json.loads(self.cli("--json", "--paths", code=1).stdout)
        for value, name in [("false", "private.TMP"), ("true", "keep.log")]:
            self.assertEqual(report["only_" + value]["files"], [{"path": name}])
            added = self.git("-c", "core.ignoreCase=" + value, "add", "-n", ".")
            self.assertIn(name.encode(), added)
            self.assertNotIn(b"keep.log" if value == "false" else b"private.TMP", added)
        self.assertEqual(self.git("ls-files", "-s"), before)

    def test_tracked(self):
        self.fixture()
        self.git("add", "-f", "private.TMP", "keep.log")
        self.cli("--paths")

    def test_nested(self):
        nested = self.repo / "sub"
        nested.mkdir()
        (nested / ".gitignore").write_bytes(b"*.tmp\n")
        (nested / "hello world.TMP").touch()
        self.assertIn(b"sub/hello world.TMP", self.cli("--paths", code=1).stdout)
        self.cli(repo=nested, code=2)

    def test_environment(self):
        self.fixture()
        self.env.update(GIT_DIR=str(self.root), GIT_WORK_TREE=str(self.root))
        self.cli(code=1)

    def test_not_repo(self):
        p = self.cli(repo=self.root, code=2)
        self.assertFalse(p.stdout)
        self.assertNotIn(os.fsencode(self.root), p.stderr)

    def test_paths(self):
        self.assertEqual(list(drift.paths([b"\xff", b"a\nb"])),
                         [{"path": "a\nb"}, {"path_hex": "ff"}])

    def test_warning(self):
        with patch.object(drift, "listing", side_effect=[({b"x"}, True), (set(), False)]):
            data = drift.compare(self.repo, True)
        self.assertFalse(data["complete"])
        self.assertEqual(data["warnings"], ["false"])
        self.assertEqual(data["only_false"]["count"], 1)

    def test_longpaths(self):
        data = json.loads(self.cli("--longpaths", "--json").stdout)
        self.assertEqual(data["setting"], "core.longpaths")

    def test_malformed_output(self):
        with patch.object(drift, "git", return_value=(b"private", False)):
            with self.assertRaisesRegex(ValueError, "Incomplete"):
                drift.listing(self.repo, "core.ignoreCase", "false")

    def test_local_excludes(self):
        (self.root / "empty").write_bytes(b"local.tmp\n")
        (self.repo / "LOCAL.TMP").touch()
        self.assertIn(b"LOCAL.TMP", self.cli("--paths", code=1).stdout)

    def test_standard_sources(self):
        (self.root / "empty").write_bytes(b"*.cache\n")
        info = self.repo / ".git/info"
        info.mkdir(exist_ok=True)
        (info / "exclude").write_bytes(b"local/\n")
        (self.repo / "local").mkdir()
        (self.repo / ".gitignore").write_bytes(b"!shared.cache\n")
        for name in ("local/data", "private.cache", "shared.cache"):
            (self.repo / name).touch()
        result = self.cli("--local-excludes", "--json", "--paths", code=1)
        data = json.loads(result.stdout)
        self.assertEqual(data["only_gitignore"]["files"],
                         [{"path": "local/data"}, {"path": "private.cache"}])
        self.assertEqual(data["only_standard"]["count"], 0)
        redacted = self.cli("--local-excludes", code=1)
        self.assertNotIn(b"private.cache", redacted.stdout)
        self.assertIn(b"only_gitignore 2", redacted.stdout)

    def test_nested_rules_still_apply(self):
        (self.root / "empty").write_bytes(b"*.tmp\n")
        sub = self.repo / "sub"
        sub.mkdir()
        (sub / ".gitignore").write_bytes(b"*.tmp\n")
        (sub / "data.tmp").touch()
        self.cli("--local-excludes")

    def test_incompatible_comparisons(self):
        self.cli("--local-excludes", "--longpaths", code=2)

    def test_no_index_change(self):
        self.fixture()
        self.git("add", "same")
        index = self.repo / ".git/index"
        before = index.read_bytes()
        self.cli(code=1)
        self.assertEqual(index.read_bytes(), before)

    def test_explain(self):
        self.fixture()
        data = json.loads(self.cli("--paths", "--explain", "--json", code=1).stdout)
        for label, line in [("only_false", 1), ("only_true", 2)]:
            self.assertEqual(data[label]["files"][0]["rule"], {"source": ".gitignore", "line": line})
        self.cli("--explain", code=2)

    def test_explain_nested(self):
        nested = self.repo / "sub"
        nested.mkdir()
        (nested / ".gitignore").write_bytes(b"# comment\n*.tmp\n")
        (nested / "x.TMP").touch()
        self.assertIn(b"'sub/.gitignore' line 2", self.cli("--paths", "--explain", code=1).stdout)

    def test_explain_external(self):
        (self.root / "empty").write_bytes(b"*.tmp\n")
        (self.repo / "x.tmp").touch()
        p = self.cli("--paths", "--explain", "--local-excludes", "--json", code=1)
        self.assertNotIn(b"empty", p.stdout)
        self.assertNotIn(b"*.tmp", p.stdout)
        rule = json.loads(p.stdout)["only_gitignore"]["files"][0]["rule"]
        self.assertEqual(rule, {"source": "external", "line": 1})

    def test_unmatched(self):
        locations, warning = drift.rule_locations(self.repo, "core.ignoreCase", "true", {b"x"})
        self.assertEqual(locations, {})
        self.assertFalse(warning)

    def test_colon_query(self):
        self.fixture()
        locations, warning = drift.rule_locations(self.repo, "core.ignoreCase", "true", {b":x.TMP"})
        self.assertEqual(locations[b":x.TMP"]["line"], 1)
        self.assertFalse(warning)

    def test_unexpected_output(self):
        with patch.object(drift, "git", return_value=(b"\0\0\0different\0", False)):
            with self.assertRaisesRegex(ValueError, "Unexpected rule"):
                drift.rule_locations(self.repo, "core.ignoreCase", "true", {b"x"})


if __name__ == "__main__":
    unittest.main()
