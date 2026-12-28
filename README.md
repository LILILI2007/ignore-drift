# Ignore Drift

Find untracked paths that Git lists under one configuration and hides
under another. For example, a rule for *.tmp can hide private.TMP on a
developer machine and leave it visible in another checkout. See this
[case sensitivity question](https://stackoverflow.com/questions/29592845/does-directory-name-case-matter-while-ignoring-a-directory-in-git-on-windows).

## Install and run

Use Python 3.9+ and Git on PATH. Tested with Git for Windows 2.54.
Download and extract a source ZIP from Releases. Copy `ignore_drift.py`
anywhere. No pip packages, hooks or configuration changes are needed.
From the folder containing the script, run

```sh
python ignore_drift.py -C /path/to/repository
python ignore_drift.py -C /path/to/repository --paths --json
python ignore_drift.py -C /path/to/repository --longpaths
```

Use the working tree root. Omit -C if already there. Default reports
include counts only. Use `--paths` locally to investigate. Names can
reveal private information. JSON uses path_hex for non-UTF-8 names.

## Try a mismatch

In a fresh folder, run `git init`. Save a UTF-8 file named
`.gitignore` containing these three lines without a byte order mark.

```text
*.tmp
*.log
!keep.LOG
```

Create empty files named `private.TMP` and `keep.log`. Leave both
untracked. Run the first command above with this folder as the target.
With no other matching rules, expect exit 1 and

```text
core.ignoreCase
only_false 1
only_true 1
```

Here only_false counts private.TMP, visible with case folding off.
Only_true counts keep.log, which matches the negation when folding is
on. To investigate a specific path, run
`git -c core.ignoreCase=true check-ignore -v -- keep.log` and repeat with
false. See [git check-ignore](https://git-scm.com/docs/git-check-ignore).
Review your patterns and filenames before staging. For example, use
`*.[tT][mM][pP]` to ignore all ASCII case variants of the suffix.
Avoid changing the repository's filesystem settings to silence a finding.

## Find files hidden by local rules

When [files are missing from Git status](https://stackoverflow.com/questions/9436405/why-is-git-is-ignoring-files-that-arent-in-the-gitignore-file),
compare per-directory .gitignore files alone with the standard rules
that also include the repository's info/exclude and user excludes.

```sh
python ignore_drift.py -C /path/to/repository --local-excludes
python ignore_drift.py -C /path/to/repository --local-excludes --paths --json
```

`only_gitignore` counts paths visible with .gitignore rules alone but
hidden with all standard rules. For example, a global *.cache rule
can hide a generated file while a teammate sees it as untracked.
`only_standard` counts the reverse difference. Use
`git check-ignore -v -- path/to/file` locally to identify the rule.
Consider adding a shared pattern if everyone generates the same files.

This compares two [git ls-files](https://git-scm.com/docs/git-ls-files)
listings using `--exclude-per-directory=.gitignore` and `--exclude-standard`.
Both use the current working tree, including uncommitted ignore files.
It does not reproduce a clean clone. Run separately from `--longpaths`.

## Locate a matching rule

```sh
python ignore_drift.py -C /path/to/repository --paths --explain --json
python ignore_drift.py -C /path/to/repository --local-excludes --paths --explain
```

For each difference, look up the path using the configuration where it
was hidden. For example, private.TMP in the first example gets
`"rule": {"source": ".gitignore", "line": 1}` from the case-insensitive
run. The tool batches lookups with `git check-ignore --no-index`.
Line numbers start at 1. It omits pattern text and labels external
exclude files as `external` to avoid printing absolute paths.

A matching rule is a debugging clue. Index matching can also affect
visibility. A null rule means no positive match was available, including
when only the per-directory listing hid a path. The option requires
`--paths` because the report includes filenames.

## Git for Windows

`--longpaths` compares core.longpaths=false and true, leaving case
handling as configured. In a test with an existing 249 UTF-16 unit
directory, Git could list a short file but warned that it could not read
the nested .gitignore with long paths disabled. The file appeared only
in the false run. Check the warning locally with
`git -c core.longpaths=false ls-files --others --exclude-standard`.
Try a shorter checkout location. This option may have no effect outside
Git for Windows.

## Check a linked worktree after setup

[Codex issue 60015](https://github.com/openai/codex/issues/60015)
describes local inputs missing from newly created worktrees. After
running your usual setup, use Git 2.31+ and two distinct worktree roots
from the same repository. Put patterns such as the following in the
source root's `.worktreeinclude` (use a regular file).

```gitignore
.env*
!.env.example
cache/*.cfg
```

```sh
python ignore_drift.py -C /work/main --worktree /work/topic --json
python ignore_drift.py -C /work/main --worktree /work/topic --paths
```

The source selection (`expected`) intersects two untracked file lists
from Git. One uses `--ignored --exclude-from=.worktreeinclude` with
Git exclude syntax, the other uses `--ignored --exclude-standard`.
This defines an independent check. Other tools can interpret patterns
differently. The target's include file is irrelevant.

A match needs an ordinary file at both ends and an exact path in the
target's ignored untracked listing. Counts explain any differences.

* `missing` means no target file or a missing parent.
* `tracked` means the target index owns that path, even after local deletion.
* `special` flags a nonregular source or target, a blocking parent,
  a symlink or a Windows reparse point along the path.
* `unconfirmed` means an existing regular file was absent from the
  target ignored list. Check for visible untracked files with
  `git status --short --untracked-files=all` locally before staging.
  Spelling differences can also cause this result.

Exit 1 means findings, 2 means an error (including Git diagnostics).
Exit 0 with `expected 0` is an empty selection. Check source rules
and inputs if unexpected. Only use `--paths` in private logs.
This mode reads rules and metadata, copies nothing and never compares
file contents. Missing files in both trees go undetected. An empty
placeholder can pass. Review access before provisioning secrets.
Listing ignored build caches can consume considerable time and memory.


## Limits and automation

* Exit 0 means both lists agree. Exit 1 means differences. Exit 2 means
  usage, Git failure or diagnostics. If either listing emits diagnostics,
  results are provisional, JSON complete is false and warnings lists
  the affected settings. A fatal error may leave stdout empty.
* Outside worktree mode, two runs of `git ls-files --others -z` compare the same working tree.
  Both use standard excludes except as described above. Git
  environment overrides are cleared for the child processes. Filesystem
  monitoring, optional locks and the untracked cache are disabled.
* Use a trusted, stable checkout. Large untracked sets take memory.
  Index matching and filesystem behavior also affect results. This
  does not emulate another OS, inspect tracked contents, recurse into
  submodules or guarantee that a file is safe to commit.
* Run `python -m unittest -v` in the extracted directory. Tests use
  temporary Git repositories, including a comparison with git add -n.

MIT license.
