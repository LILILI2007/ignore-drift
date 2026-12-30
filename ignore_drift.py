"""Compare Git ignore behavior across settings, worktrees or commits."""
import argparse
import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path


def git(repo, *args, data=b"", allow_no_match=False):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1")
    proc = subprocess.run(
        ["git", "-C", repo, "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false",
         *args], input=data, capture_output=True, env=env)
    if proc.returncode and not (allow_no_match and proc.returncode == 1):
        raise ValueError("Git failed. Check repository access and Git version.")
    return proc.stdout, bool(proc.stderr)


def listing(repo, key, setting):
    config = [] if key == "local-excludes" else ["-c", key + "=" + setting]
    exclude = "--exclude-per-directory=.gitignore" if setting == "gitignore" else "--exclude-standard"
    data, warning = git(repo, *config, "ls-files", "-z", "--others", exclude, "--full-name")
    if data and not data.endswith(b"\0"):
        raise ValueError("Incomplete Git output")
    return set(data.split(b"\0")) - {b""}, warning


def paths(items):
    for raw in sorted(items):
        try:
            yield {"path": raw.decode("utf8")}
        except UnicodeDecodeError:
            yield {"path_hex": raw.hex()}


def rule_locations(repo, key, hidden, items):
    # check-ignore always uses standard excludes. It cannot reproduce
    # the per-directory-only listing when local rules are disabled.
    if not items or hidden == "gitignore":
        return {}, False
    args = [] if hidden == "standard" else ["-c", key + "=" + hidden]
    ordered = sorted(items)
    # check-ignore rejects literal pathspec magic. Protect leading colons.
    query = [b"./" + path if path.startswith(b":") else path for path in ordered]
    data, warning = git(repo, *args, "check-ignore", "--no-index",
                        "--stdin", "-v", "-n", "-z", data=b"\0".join(query) + b"\0",
                        allow_no_match=True)
    fields = data.split(b"\0")
    if fields[-1] or len(fields) != len(ordered) * 4 + 1:
        raise ValueError("Incomplete rule response")
    locations = {}
    for i, path in enumerate(ordered):
        source, line, pattern, actual = fields[4*i:4*i+4]
        if actual != query[i]:
            raise ValueError("Unexpected rule response")
        if not source or pattern.startswith(b"!"):
            continue
        if not line.isdigit():
            raise ValueError("Invalid rule line")
        if source == b".gitignore" or (source.endswith(b"/.gitignore") and
                                       path.startswith(source[:-len(b".gitignore")])):
            name = source.decode("utf8", "backslashreplace")
        elif source == b".git/info/exclude":
            name = "info/exclude"
        else:
            name = "external"
        locations[path] = dict(source=name, line=int(line))
    return locations, warning


def compare(repo, longpaths=False, show=False, local_excludes=False, explain=False):
    if explain and not show:
        raise ValueError("--explain requires --paths")
    if local_excludes and longpaths:
        raise ValueError("Choose a single comparison")
    info, warning = git(repo, "rev-parse", "--is-inside-work-tree", "--show-prefix")
    if warning or info.splitlines() != [b"true", b""]:
        raise ValueError("Use -C with the root of a Git working tree.")
    key = "core.longpaths" if longpaths else "core.ignoreCase"
    left, right = "false", "true"
    if local_excludes:
        key, left, right = "local-excludes", "gitignore", "standard"
    off, warn_off = listing(repo, key, left)
    on, warn_on = listing(repo, key, right)
    result = dict(setting=key, complete=not (warn_off or warn_on),
                  warnings=[v for v, flag in ((left, warn_off), (right, warn_on)) if flag])
    for label, hidden, items in (("only_" + left, right, off - on), ("only_" + right, left, on - off)):
        result[label] = {"count": len(items)}
        if show:
            result[label]["files"] = list(paths(items))
            if explain:
                locations, warning = rule_locations(repo, key, hidden, items)
                if warning:
                    result["warnings"].append("check-ignore " + hidden)
                    result["complete"] = False
                for raw, row in zip(sorted(items), result[label]["files"]):
                    row["rule"] = locations.get(raw)
    return result


def file_kind(root, raw):
    current = root
    parts = os.fsdecode(raw).split("/")
    for i, part in enumerate(parts):
        current = os.path.join(current, part)
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            return "missing"
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 1024:
            return "special"
        if i == len(parts) - 1:
            return "regular" if stat.S_ISREG(info.st_mode) else "special"
        if not stat.S_ISDIR(info.st_mode):
            return "special"


def worktree(repo, target, show=False):
    def query(root, *args):
        data, warning = git(root, *args)
        if warning:
            raise ValueError("Git diagnostics during worktree comparison.")
        return data

    def common(root):
        if query(root, "rev-parse", "--is-inside-work-tree", "--show-prefix") != b"true\n\n":
            raise ValueError("Expected a Git working tree root.")
        return query(root, "rev-parse", "--path-format=absolute", "--git-common-dir")

    if common(repo) != common(target) or os.path.samefile(repo, target):
        raise ValueError("Choose distinct worktrees of the same repository.")
    if file_kind(repo, b".worktreeinclude") != "regular":
        raise ValueError("Expected a regular .worktreeinclude in the source root.")

    def listed(root, *args):
        data = query(root, "ls-files", "-z", *args)
        if data and not data.endswith(b"\0"):
            raise ValueError("Incomplete Git output")
        return set(data.split(b"\0")) - {b""}

    selected = listed(repo, "--others", "--ignored", "--exclude-from=.worktreeinclude")
    ignored = ("--others", "--ignored", "--exclude-standard")
    expected = selected & listed(repo, *ignored)
    present = listed(target, *ignored)
    tracked = listed(target, "--cached")
    groups = {key: set() for key in ("missing", "tracked", "special", "unconfirmed")}
    for raw in expected:
        if file_kind(repo, raw) != "regular":
            groups["special"].add(raw)
        elif raw in tracked:
            groups["tracked"].add(raw)
        else:
            kind = file_kind(target, raw)
            if kind != "regular":
                groups[kind].add(raw)
            elif raw not in present:
                groups["unconfirmed"].add(raw)
    result = dict(setting="worktree", complete=True, warnings=[], expected=len(expected))
    for key, items in groups.items():
        result[key] = {"count": len(items)}
        if show:
            result[key]["files"] = list(paths(items))
    return result


def literal_parts(name):
    parts = name.split("/")
    if ("\\" in name or ":" in name or any(
            part in ("", ".", "..") or part.lower() == ".git"
            or (os.name == "nt" and part.endswith((" ", "."))) for part in parts)):
        raise ValueError("Use literal root-relative paths with forward slashes.")
    return parts


def tracked_snapshot(repo, revision):
    def query(root, *args, **kwargs):
        data, warning = git(root, "--no-replace-objects", *args, **kwargs)
        if warning:
            raise ValueError("Git diagnostics during tracked comparison.")
        return data

    commit = query(repo, "rev-parse", "--verify", "--end-of-options",
                   revision + "^{commit}").strip().decode("ascii")
    listing = query(repo, "ls-tree", "-r", "--full-tree", "-z", commit)
    files = set()
    rules = {}
    directories = {}
    for row in listing.split(b"\0"):
        if not row:
            continue
        meta, raw = row.split(b"\t", 1)
        mode, kind, oid = meta.split()
        parts = literal_parts(os.fsdecode(raw))
        if os.fsencode("/".join(parts)) != raw:
            raise ValueError("Unsupported filename encoding.")
        if os.name == "nt":
            parent = ""
            for part in parts:
                parent += "/" + part
                if directories.setdefault(parent.casefold(), parent) != parent:
                    raise ValueError("Ambiguous case on Windows.")
            if parts[-1].lower() == ".gitignore" and parts[-1] != ".gitignore":
                raise ValueError("Ambiguous rule filename on Windows.")
        if parts[-1] == ".gitignore":
            if mode not in (b"100644", b"100755"):
                raise ValueError("Expected regular .gitignore files.")
            rules[tuple(parts[:-1])] = oid.decode("ascii")
        if kind == b"blob":
            files.add(raw)
    if not rules or not files:
        return files, set()

    with tempfile.TemporaryDirectory() as temp:
        query(temp, "init", "-q", "--template=")
        created = {(): Path(temp)}
        for parts, oid in rules.items():
            for i in range(1, len(parts) + 1):
                prefix = parts[:i]
                if prefix not in created:
                    folder = created[prefix[:-1]] / prefix[-1]
                    folder.mkdir()
                    created[prefix] = folder
            with (created[parts] / ".gitignore").open("xb") as stream:
                stream.write(query(repo, "cat-file", "blob", oid))
        empty = Path(temp) / ".git" / "empty-excludes"
        empty.touch(exist_ok=False)
        output = query(temp, "-c", "core.ignoreCase=false", "-c", "core.excludesFile=" + str(empty),
                       "check-ignore", "--no-index", "--stdin", "-z",
                       data=b"\0".join(sorted(files)) + b"\0", allow_no_match=True)
        ignored = set(output.split(b"\0")) - {b""}
        if not ignored <= files or (output and not output.endswith(b"\0")):
            raise ValueError("Unexpected check-ignore output.")
        return files, ignored


def tracked_delta(repo, revisions, show=False):
    base, previous = tracked_snapshot(repo, revisions[0])
    _, current = tracked_snapshot(repo, revisions[1])
    result = dict(setting="tracked-delta", complete=True, warnings=[])
    for key, items in (("newly_matched", (current - previous) & base),
                       ("added_matched", current - base)):
        result[key] = {"count": len(items)}
        if show:
            result[key]["files"] = list(paths(items))
    return result


def expect_ignored(repo, names, show=False):
    """Probe staged ignore files without borrowing the caller's local rules."""
    def query(root, *args, **kwargs):
        data, warning = git(root, *args, **kwargs)
        if warning:
            raise ValueError("Git diagnostics during staged rule check.")
        return data

    if query(repo, "rev-parse", "--is-inside-work-tree", "--show-prefix") != b"true\n\n":
        raise ValueError("Expected a Git working tree root.")
    entries = {}
    for row in query(repo, "ls-files", "--stage", "-z").split(b"\0"):
        if row:
            meta, path = row.split(b"\t", 1)
            mode, oid, stage = meta.split()
            if stage != b"0":
                raise ValueError("Resolve index conflicts before checking staged rules.")
            entries[path] = (mode, oid.decode("ascii"))
    groups = {"tracked": set(), "exposed": set()}
    required = set(names)
    for name in sorted(required):
        parts = literal_parts(name)
        raw = os.fsencode(name)
        if raw in entries:
            groups["tracked"].add(raw)
            continue
        if any(item.startswith(raw + b"/") for item in entries):
            raise ValueError("Expected a file path, found a staged directory.")
        with tempfile.TemporaryDirectory() as temp:
            query(temp, "init", "-q", "--template=")
            folder = Path(temp)
            prefix = b""
            for i, part in enumerate(parts):
                rule = entries.get(prefix + b".gitignore")
                if rule:
                    mode, oid = rule
                    if mode not in (b"100644", b"100755"):
                        raise ValueError("Expected a regular staged .gitignore.")
                    with (folder / ".gitignore").open("xb") as stream:
                        stream.write(query(repo, "--no-replace-objects", "cat-file", "blob", oid))
                if i < len(parts) - 1:
                    component = prefix + os.fsencode(part)
                    if component in entries:
                        raise ValueError("A staged entry blocks the requested path.")
                    prefix = component + b"/"
                    folder = folder / part
                    folder.mkdir()
            empty = Path(temp) / ".git" / "empty-excludes"
            empty.touch(exist_ok=False)
            ignored = query(temp, "-c", "core.ignoreCase=false",
                            "-c", "core.excludesFile=" + str(empty),
                            "check-ignore", "--no-index", "--stdin", "-z",
                            data=raw + b"\0", allow_no_match=True)
            if not ignored:
                groups["exposed"].add(raw)
            elif ignored != raw + b"\0":
                raise ValueError("Unexpected check-ignore output.")
    result = dict(setting="expect-ignored", complete=True, warnings=[], expected=len(required))
    for key, items in groups.items():
        result[key] = {"count": len(items)}
        if show:
            result[key]["files"] = list(paths(items))
    return result


def require_ignored(repo, names, show=False):
    def query(*args):
        data, warning = git(repo, *args)
        if warning:
            raise ValueError("Git diagnostics during required input check.")
        return data

    if query("rev-parse", "--is-inside-work-tree", "--show-prefix") != b"true\n\n":
        raise ValueError("Expected a Git working tree root.")
    groups = {key: set() for key in ("missing", "tracked", "special", "unconfirmed", "empty")}
    required = set(names)
    for name in sorted(required):
        parts = literal_parts(name)
        raw = os.fsencode(name)
        kind = file_kind(repo, raw)
        if kind == "special":
            groups[kind].add(raw)
            continue
        parent = repo
        for part in parts[:-1]:
            parent = os.path.join(parent, part)
            if os.path.lexists(os.path.join(parent, ".git")):
                kind = "special"
                break
        if kind == "special":
            groups[kind].add(raw)
            continue

        def listed(*options):
            data = query("--literal-pathspecs", "ls-files", "-z", *options, "--", name)
            if data and not data.endswith(b"\0"):
                raise ValueError("Incomplete Git output")
            return raw in data.split(b"\0")

        if listed("--cached"):
            groups["tracked"].add(raw)
        elif kind == "missing":
            groups[kind].add(raw)
        elif not listed("--others", "--ignored", "--exclude-standard"):
            groups["unconfirmed"].add(raw)
        elif os.lstat(os.path.join(repo, *parts)).st_size == 0:
            groups["empty"].add(raw)
    result = dict(setting="require-ignored", complete=True, warnings=[], expected=len(required))
    for key, items in groups.items():
        result[key] = {"count": len(items)}
        if show:
            result[key]["files"] = list(paths(items))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-C", dest="repo", default=".", help="Git working tree root")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--tracked-delta", nargs=2, metavar=("BASE", "HEAD"),
                       help="find newly ignored tracked paths between commits")
    modes.add_argument("--longpaths", action="store_true",
                       help="compare core.longpaths instead (Git for Windows)")
    modes.add_argument("--local-excludes", action="store_true",
                       help="compare .gitignore alone with all standard excludes")
    modes.add_argument("--expect-ignored", metavar="FILE", action="append",
                       help="check staged ignore coverage for a file, even if absent")
    modes.add_argument("--require-ignored", metavar="FILE", action="append",
                       help="require an ignored nonempty regular file (repeatable)")
    modes.add_argument("--worktree", metavar="TARGET",
                       help="audit ignored .worktreeinclude files in a linked worktree")
    parser.add_argument("--paths", action="store_true", help="include potentially private filenames")
    parser.add_argument("--explain", action="store_true", help="add rule locations to --paths")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        if args.tracked_delta:
            if args.explain:
                raise ValueError("--explain is unavailable with --tracked-delta")
            result = tracked_delta(args.repo, args.tracked_delta, args.paths)
        elif args.expect_ignored:
            if args.explain:
                raise ValueError("--explain is unavailable with --expect-ignored")
            result = expect_ignored(args.repo, args.expect_ignored, args.paths)
        elif args.require_ignored:
            if args.explain:
                raise ValueError("--explain is unavailable with --require-ignored")
            result = require_ignored(args.repo, args.require_ignored, args.paths)
        elif args.worktree is not None:
            if args.explain:
                raise ValueError("--explain is unavailable with --worktree")
            result = worktree(args.repo, args.worktree, args.paths)
        else:
            result = compare(args.repo, args.longpaths, args.paths, args.local_excludes, args.explain)
    except (ValueError, OSError) as error:
        print(str(error) if isinstance(error, ValueError) else "Cannot run Git.", file=sys.stderr)
        return 2
    labels = [key for key in result if isinstance(result[key], dict)]
    if args.json:
        print(json.dumps(result))
    else:
        print(result["setting"])
        if "expected" in result:
            print("expected", result["expected"])
        for label in labels:
            print(label, result[label]["count"])
            for item in result[label].get("files", []):
                name = ascii(item["path"]) if "path" in item else "hex=" + item["path_hex"]
                rule = item.get("rule")
                if rule:
                    name += " " + ascii(rule["source"]) + " line " + str(rule["line"])
                print(" ", name)
    if not result["complete"]:
        print("Incomplete comparison. Git emitted diagnostics for " +
              ", ".join(result["warnings"]) + ". Treat differences as provisional.", file=sys.stderr)
        return 2
    return int(any(result[label]["count"] for label in labels))


if __name__ == "__main__":
    sys.exit(main())
