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

## Git for Windows

`--longpaths` compares core.longpaths=false and true, leaving case
handling as configured. In a test with an existing 249 UTF-16 unit
directory, Git could list a short file but warned that it could not read
the nested .gitignore with long paths disabled. The file appeared only
in the false run. Check the warning locally with
`git -c core.longpaths=false ls-files --others --exclude-standard`.
Try a shorter checkout location. This option may have no effect outside
Git for Windows.

## Limits and automation

* Exit 0 means both lists agree. Exit 1 means differences. Exit 2 means
  usage, Git failure or diagnostics. If either listing emits diagnostics,
  results are provisional, JSON complete is false and warnings lists
  the affected settings. A fatal error may leave stdout empty.
* Two runs of `git ls-files --others --exclude-standard -z` compare
  the same working tree, including local and global excludes. Git
  environment overrides are cleared for the child processes. Filesystem
  monitoring, optional locks and the untracked cache are disabled.
* Use a trusted, stable checkout. Large untracked sets take memory.
  Index matching and filesystem behavior also affect results. This
  does not emulate another OS, inspect tracked contents, recurse into
  submodules or guarantee that a file is safe to commit.
* Run `python -m unittest -v` in the extracted directory. Tests use
  temporary Git repositories, including a comparison with git add -n.

MIT license.
