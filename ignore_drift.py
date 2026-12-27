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
    data, warning = git(repo, "-c", key + "=" + setting, "ls-files", "-z",
                        "--others", "--exclude-standard", "--full-name")
    if data and not data.endswith(b"\0"):
        raise ValueError("Incomplete Git output")
    return set(data.split(b"\0")) - {b""}, warning


def paths(items):
    for raw in sorted(items):
        try:
            yield {"path": raw.decode("utf8")}
        except UnicodeDecodeError:
            yield {"path_hex": raw.hex()}


def compare(repo, longpaths=False, show=False):
    info, warning = git(repo, "rev-parse", "--is-inside-work-tree", "--show-prefix")
    if warning or info.splitlines() != [b"true", b""]:
        raise ValueError("Use -C with the root of a Git working tree.")
    key = "core.longpaths" if longpaths else "core.ignoreCase"
    off, warn_off = listing(repo, key, "false")
    on, warn_on = listing(repo, key, "true")
    result = dict(setting=key, complete=not (warn_off or warn_on),
                  warnings=[v for v, flag in (("false", warn_off), ("true", warn_on)) if flag])
    for label, items in (("only_false", off - on), ("only_true", on - off)):
        result[label] = {"count": len(items)}
        if show:
            result[label]["files"] = list(paths(items))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-C", dest="repo", default=".", help="Git working tree root")
    parser.add_argument("--longpaths", action="store_true",
                        help="compare core.longpaths instead (Git for Windows)")
    parser.add_argument("--paths", action="store_true", help="include potentially private filenames")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        result = compare(args.repo, args.longpaths, args.paths)
    except (ValueError, OSError) as error:
        print(str(error) if isinstance(error, ValueError) else "Cannot run Git.", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result))
    else:
        print(result["setting"])
        for label in ("only_false", "only_true"):
            print(label, result[label]["count"])
            for item in result[label].get("files", []):
                print(" ", ascii(item["path"]) if "path" in item else "hex=" + item["path_hex"])
    if not result["complete"]:
        print("Incomplete comparison. Git emitted diagnostics for " +
              ", ".join(result["warnings"]) + ". Treat differences as provisional.", file=sys.stderr)
        return 2
    return int(bool(result["only_false"]["count"] or result["only_true"]["count"]))


if __name__ == "__main__":
    sys.exit(main())
