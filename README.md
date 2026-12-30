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

## Review newly ignored tracked files between commits

Some tools use ignore rules even on tracked source files. A new rule
can change lint coverage without removing anything from Git. See this
[lint coverage report](https://github.com/swarm-ax/swarmready/issues/378).
From a trusted repository with both commits available, run

```sh
python ignore_drift.py --tracked-delta HEAD~1 HEAD --paths --json
```

For a branch review, substitute the merge base and branch tip. The
comparison uses the two exact commits you specify. It does no fetch
or checkout. Exit 1 flags either category below.

* `newly_matched` counts paths present as files in both trees that
  only match ignore rules in the second tree.
* `added_matched` counts matched paths added in the second tree,
  including rename destinations. Old matches and removals stay quiet.

For example, commit `src/app.py`, then commit a new `*.py` rule.
Expect one newly matched path. Review whether to narrow the rule or
configure your linter explicitly. This checks Git pattern matches.
The result cannot establish whether a particular tool skipped a file.

For each commit the script reads the tree and writes only committed
`.gitignore` blobs into an isolated temporary repository. It sends
tracked blob paths (including symlinks) to case-sensitive
`git check-ignore --no-index` in a batch. Local, global, index and
working tree ignore edits are excluded. Temporary space scales with
the rules and memory with the path lists. Submodules are skipped.
Use trusted history with regular ignore files and locally representable
paths. Unsupported names such as those containing colons or backslashes,
Windows case collisions and Git warnings can stop the check with exit 2.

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

## Check the rules you are about to commit

Would a teammate's editor settings stay out of Git after a fresh clone?
A personal exclude file can hide a missing shared rule. A rule added to
the working copy may still be absent from the index. Check the staged
rules before committing, even when the named files do not exist yet.

```sh
python ignore_drift.py -C /work/topic --expect-ignored .vscode/settings.json --expect-ignored .env --json
```

For example, with just `.env` in the staged root .gitignore and no
tracked settings file, expect exit 1 with one `exposed` path. Stage
a project rule for `.vscode/settings.json` if the team wants that
behavior. Rerun with `--paths` locally to identify findings.

* `tracked` counts paths already in the index. Ignore rules alone
  cannot untrack files.
* `exposed` counts remaining paths that staged rules do not ignore.
  Exit 0 means both counts are zero. Exit 2 means a check failed,
  for example because of an unresolved index conflict.

Use literal root-relative file paths with forward slashes, exact spelling
and no colon, dot segments or .git components. Each distinct probe uses
a temporary Git repository with just its ancestor .gitignore blobs from
the index. Git checks the hypothetical path with case-sensitive matching,
an empty personal exclude file and no source info/exclude. The source
checkout and index are left alone. Use trusted local temporary storage.
Only the relevant rules are copied there. No candidate file data is read.

This models ordinary regular files with matching case. It does not model
checkout filters, OS-specific aliases, sparse or partial clones, submodules
or other users' Git settings. Keep the probe list short. Use
`--require-ignored` instead to require real files in the current checkout.

## Require local files after setup

A setup script can be present even when it never ran, as reported in
[Codex #27584](https://github.com/openai/codex/issues/27584). Check
the actual outputs in a single working tree, even if no source checkout
has the files. For example, suppose your project ignores `.env` and
`config/local.json` and both must contain data.

```sh
python ignore_drift.py -C /work/topic --require-ignored .env --require-ignored config/local.json --json
```

Each distinct literal path must be a nonempty regular file listed by Git
as ignored and untracked. Use root-relative paths with forward slashes,
exact spelling and no colon, dot segments or .git components. This
mode needs no .worktreeinclude. Exit 0 means every requirement passed.
Exit 1 reports findings grouped as follows.

* `special` covers links, reparse points, nonregular files, blocked parents
  and paths under a nested .git marker.
* `tracked` means an exact index entry, even if the file was deleted.
* `missing` means the file or a parent was absent.
* `unconfirmed` means Git did not list that exact file as ignored.
  This includes visible untracked files.
* `empty` means a zero-byte ignored file.

Exit 2 indicates an error. Only use `--paths` in private logs.
The check reads file metadata and Git listings. It cannot validate
configuration values, prove setup ran or determine whether local
excludes also exist on another machine. Use a short list of required
files because Git is queried per path.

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
* In the configuration comparison modes, two runs of `git ls-files --others -z` compare the same working tree.
  Both use standard excludes except as described above. Git
  environment overrides are cleared for the child processes. Filesystem
  monitoring, optional locks and the untracked cache are disabled.
* Use a trusted, stable checkout. Large untracked sets take memory.
  Index matching and filesystem behavior also affect results. This
  does not emulate another OS, inspect tracked contents beyond ignore rules, recurse into
  submodules or guarantee that a file is safe to commit.
* Run `python -m unittest -v` in the extracted directory. Tests use
  temporary Git repositories, including a comparison with git add -n.

MIT license.
