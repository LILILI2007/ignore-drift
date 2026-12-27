"""Compare the untracked files Git lists under two settings."""
import argparse
import json
import os
import subprocess
import sys


def git(repo, *args):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1")
    proc = subprocess.run(
        ["git", "-C", repo, "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false",
         *args], capture_output=True, env=env)
    if proc.returncode:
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


def compare(repo, longpaths=False, show=False, local_excludes=False):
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
    for label, items in (("only_" + left, off - on), ("only_" + right, on - off)):
        result[label] = {"count": len(items)}
        if show:
            result[label]["files"] = list(paths(items))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-C", dest="repo", default=".", help="Git working tree root")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--longpaths", action="store_true",
                       help="compare core.longpaths instead (Git for Windows)")
    modes.add_argument("--local-excludes", action="store_true",
                       help="compare .gitignore alone with all standard excludes")
    parser.add_argument("--paths", action="store_true", help="include potentially private filenames")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        result = compare(args.repo, args.longpaths, args.paths, args.local_excludes)
    except (ValueError, OSError) as error:
        print(str(error) if isinstance(error, ValueError) else "Cannot run Git.", file=sys.stderr)
        return 2
    labels = [key for key in result if key.startswith("only_")]
    if args.json:
        print(json.dumps(result))
    else:
        print(result["setting"])
        for label in labels:
            print(label, result[label]["count"])
            for item in result[label].get("files", []):
                print(" ", ascii(item["path"]) if "path" in item else "hex=" + item["path_hex"])
    if not result["complete"]:
        print("Incomplete comparison. Git emitted diagnostics for " +
              ", ".join(result["warnings"]) + ". Treat differences as provisional.", file=sys.stderr)
        return 2
    return int(any(result[label]["count"] for label in labels))


if __name__ == "__main__":
    sys.exit(main())
