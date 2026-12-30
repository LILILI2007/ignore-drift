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

    def save_commit(self):
        self.git("add", "-f", ".")
        self.git("-c", "user.name=Tests", "-c", "user.email=test@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "fixture")

    def test_tracked_delta(self):
        self.stage_rules(b"old.log\n")
        folder = self.repo / "src dir"
        folder.mkdir()
        for name in ("a.py", "keep.py", "old.log"):
            (folder / name).touch()
        self.save_commit()
        (folder / ".gitignore").write_bytes(b"*.py\n!keep.py\n")
        (folder / "new.py").touch()
        self.save_commit()
        expected = set(self.git("ls-files", "-ci", "-z", "--exclude-per-directory=.gitignore")
                       .rstrip(b"\0").split(b"\0"))
        self.assertEqual(expected, {b"src dir/old.log", b"src dir/a.py", b"src dir/new.py"})
        (folder / ".gitignore").write_bytes(b"")
        (self.repo / ".git/info").mkdir(exist_ok=True)
        (self.repo / ".git/info/exclude").write_bytes(b"*.py\n")
        (self.root / "empty").write_bytes(b"*.log\n")
        self.stage_rules(b"*\n")
        index = (self.repo / ".git/index").read_bytes()
        flags = ["--tracked-delta", "HEAD~1", "HEAD"]
        result = json.loads(self.cli(*flags, "--paths", "--json", code=1).stdout)
        self.assertEqual(result["newly_matched"]["files"], [dict(path="src dir/a.py")])
        self.assertEqual(result["added_matched"]["files"], [dict(path="src dir/new.py")])
        self.assertNotIn(b"src dir", self.cli(*flags, code=1).stdout)
        self.cli("--tracked-delta", "HEAD", "HEAD~1")
        self.assertEqual(index, (self.repo / ".git/index").read_bytes())

    def test_tracked_parent(self):
        (self.repo / "nested").mkdir()
        (self.repo / "nested/file").touch()
        self.save_commit()
        self.stage_rules(b"nested/\n")
        self.save_commit()
        self.assertIn(b"nested/file", self.cli("--tracked-delta", "HEAD^", "HEAD",
                                               "--paths", code=1).stdout)

    def test_tracked_usage(self):
        self.cli("--tracked-delta", "missing", "HEAD", code=2)
        self.cli("--tracked-delta", "HEAD", "HEAD", "--explain", code=2)

    def linked(self):
        self.git("config", "core.autocrlf", "false")
        (self.repo / ".worktreeinclude").write_bytes(
            b".env*\n!.env.example\ncache/*.cfg\nnotes\ntracked\n")
        (self.repo / ".gitignore").write_bytes(b".env*\ncache/\n")
        (self.repo / "tracked").touch()
        self.git("add", ".gitignore", ".worktreeinclude", "tracked")
        self.git("-c", "user.name=Tests", "-c", "user.email=test@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "fixture")
        target = self.root / "linked tree"
        self.git("worktree", "add", "-q", "--detach", str(target))
        (self.repo / "cache").mkdir()
        for name in (".env.private", ".env.example", "cache/a b.cfg", "cache/a.log", "notes"):
            (self.repo / name).write_bytes(b"secret fixture")
        return target

    def stage_rules(self, rules):
        self.git("config", "core.autocrlf", "false")
        (self.repo / ".gitignore").write_bytes(rules)
        self.git("add", "-f", ".gitignore")

    def test_staged_ignores_absent(self):
        self.stage_rules(b".env\n.vscode/\n")
        (self.repo / ".gitignore").unlink()
        self.cli("--expect-ignored", ".env", "--expect-ignored", ".vscode/settings.json")
        self.assertFalse((self.repo / ".vscode").exists())
        self.assertFalse((self.repo / ".gitignore").exists())

    def test_staged_not_working(self):
        self.stage_rules(b"README\n")
        (self.repo / ".gitignore").write_bytes(b".env\n")
        before = self.git("ls-files", "-s")
        p = self.cli("--expect-ignored", ".env", "--json", code=1)
        self.assertEqual(json.loads(p.stdout)["exposed"]["count"], 1)
        self.assertNotIn(b".env", p.stdout)
        self.assertEqual(self.git("ls-files", "-s"), before)

    def test_staged_ignores_local_excludes(self):
        (self.root / "empty").write_bytes(b"*.cache\n")
        info = self.repo / ".git/info"
        info.mkdir(exist_ok=True)
        (info / "exclude").write_bytes(b".env\n")
        p = self.cli("--expect-ignored", "a.cache", "--expect-ignored", ".env", code=1)
        self.assertIn(b"exposed 2", p.stdout)

    def test_staged_nested_negation(self):
        self.stage_rules(b"*.json\n")
        folder = self.repo / "cfg"
        folder.mkdir()
        (folder / ".gitignore").write_bytes(b"!keep.json\n")
        self.git("add", "cfg/.gitignore")
        p = self.cli("--expect-ignored", "cfg/keep.json", "--expect-ignored", "cfg/drop.json",
                     "--paths", "--json", code=1)
        self.assertEqual(json.loads(p.stdout)["exposed"]["files"], [{"path": "cfg/keep.json"}])

    def test_staged_tracked(self):
        self.stage_rules(b".env\n")
        (self.repo / ".env").touch()
        self.git("add", "-f", ".env")
        (self.repo / ".env").unlink()
        p = self.cli("--expect-ignored", ".env", code=1)
        self.assertIn(b"tracked 1", p.stdout)

    def test_staged_exact_case(self):
        self.stage_rules(b"*.tmp\n")
        self.git("config", "core.ignoreCase", "true")
        self.cli("--expect-ignored", "UPPER.TMP", code=1)

    def test_staged_blocked(self):
        self.stage_rules(b"*.tmp\n")
        self.cli("--expect-ignored", ".gitignore/file.tmp", code=2)

    def test_staged_invalid(self):
        self.cli("--expect-ignored", "../secret", code=2)
        self.cli("--expect-ignored", ".git/info/exclude", code=2)
        self.cli("--expect-ignored", "file", "--explain", code=2)

    def test_required_missing_both(self):
        target = self.linked()
        p = self.cli("--require-ignored", ".env.absent", "--json", repo=target, code=1)
        self.assertNotIn(b".env", p.stdout)
        self.assertEqual(json.loads(p.stdout)["missing"]["count"], 1)

    def test_required_ready(self):
        (self.repo / ".gitignore").write_bytes(b"cache/\n")
        (self.repo / "cache").mkdir()
        (self.repo / "cache/a b").write_bytes(b"private")
        p = self.cli("--require-ignored", "cache/a b", "--require-ignored", "cache/a b")
        self.assertIn(b"expected 1", p.stdout)
        self.assertNotIn(b"private", p.stdout)

    def test_required_empty_visible(self):
        target = self.linked()
        (target / ".env").touch()
        (target / "notes").write_bytes(b"private")
        p = self.cli("--require-ignored", ".env", "--require-ignored", "notes",
                     "--paths", "--json", repo=target, code=1)
        data = json.loads(p.stdout)
        self.assertEqual(data["empty"]["files"], [{"path": ".env"}])
        self.assertEqual(data["unconfirmed"]["files"], [{"path": "notes"}])

    def test_required_tracked_deleted(self):
        target = self.linked()
        (target / "tracked").unlink()
        p = self.cli("--require-ignored", "tracked", repo=target, code=1)
        self.assertIn(b"tracked 1", p.stdout)

    def test_required_special(self):
        self.linked()
        p = self.cli("--require-ignored", "cache", "--require-ignored", "notes/file", code=1)
        self.assertIn(b"special 2", p.stdout)

    def test_required_nested(self):
        self.linked()
        self.git("init", "-q", "cache")
        p = self.cli("--require-ignored", "cache/a.log", code=1)
        self.assertIn(b"special 1", p.stdout)

    def test_required_invalid(self):
        for path in ("", "../x", "a//b", "./x", "a/.Git/config", "C:/temp", "/abs"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                drift.require_ignored(self.repo, [path])

    def test_required_conflict(self):
        self.cli("--require-ignored", ".env", "--explain", code=2)
        self.cli("--require-ignored", ".env", "--longpaths", code=2)

    def test_worktree_selection(self):
        target = self.linked()
        p = self.cli("--worktree", target, "--json", code=1)
        self.assertNotIn(b"private", p.stdout + p.stderr)
        result = json.loads(p.stdout)
        self.assertEqual(result["expected"], 2)
        self.assertEqual(result["missing"], {"count": 2})
        self.assertFalse((target / ".env.private").exists())

    def test_worktree_present(self):
        target = self.linked()
        (target / ".env.private").touch()
        (target / "cache").mkdir()
        (target / "cache/a b.cfg").touch()
        self.assertIn(b"missing 0", self.cli("--worktree", target).stdout)

    def test_worktree_rule_change(self):
        target = self.linked()
        (target / ".gitignore").write_bytes(b"cache/\n")
        (target / ".env.private").touch()
        p = self.cli("--worktree", target, "--paths", "--json", code=1)
        self.assertEqual(json.loads(p.stdout)["unconfirmed"]["files"], [{"path": ".env.private"}])
        self.assertNotIn(b"secret fixture", p.stdout + p.stderr)

    def test_worktree_index_and_blocked_parent(self):
        target = self.linked()
        (target / ".env.private").touch()
        self.git("-C", str(target), "add", "-f", ".env.private")
        (target / ".env.private").unlink()
        (target / "cache").touch()
        result = json.loads(self.cli("--worktree", target, "--json", code=1).stdout)
        self.assertEqual(result["tracked"]["count"], 1)
        self.assertEqual(result["special"]["count"], 1)

    def test_worktree_requires_rules(self):
        target = self.linked()
        (self.repo / ".worktreeinclude").unlink()
        self.cli("--worktree", target, code=2)

    def test_worktree_boundaries(self):
        target = self.linked()
        self.cli("--worktree", self.repo, code=2)
        self.cli("--worktree", target, "--paths", "--explain", code=2)
        other = self.root / "other"
        self.git("init", "-q", str(other))
        self.cli("--worktree", other, code=2)

    def test_worktree_empty(self):
        target = self.linked()
        (self.repo / ".worktreeinclude").write_bytes(b"# none\n")
        self.assertIn(b"expected 0", self.cli("--worktree", target).stdout)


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
