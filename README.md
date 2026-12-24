# My Project Scaffolding

A collection of various tools I use in my projects.
Written for Python 3.14 and Git 2.31+.

## Setting up a new project

Just run `python3 kickoff.py init <path-to-project>`. The script will generate the necessary
scaffolding:
- Initializes the Git repository if not done already.
- Adds a basic `.gitignore`.
- Copies my favorite git hooks into `tools/git-hooks` (change `tools` with
  `--tools-dir <relative-path>`), stages them, and installs them into this checkout.
- Sets `core.autocrlf` to `false` for the repository, so the hooks work properly.
- Shows the basic configuration (name, email, signing) and suggests fixes if something isn't set.

Existing files are never overwritten. Anything else in `tools` belongs to the project: the script
doesn't touch it.

The installed files always get `LF` line endings, even if this repository is checked out with `CRLF`.

The script records the installed files in `.project-scaffold` file in the repo root. This file is
meant to be committed for later updates to work.

## Updating a project

Run `python3 kickoff.py update <path-to-project>` to bring the tools of a project up to date with
whatever is checked out in this repository. It adds, updates and removes the previously installed
files, except `.gitignore`.

Update aborts if the project's copy has been modified, unless the changed file happens to match
the updated version.

## Checking out a project

Unless you have `core.autocrlf` configured as `false` globally, you need to set it up when cloning
the project with `git clone -c core.autocrlf=false <url>`. Changing the setting after a checkout is
possible but cumbersome, as Git may have messed up the line endings already.

Every other checkout of a project needs the Git hooks installed manually.
Run this command from the project root:

```sh
    python3 tools/git-hooks/install.py # or whatever path you used to install the tools
```

Run the installer again after the hooks change or move. You can verify the hooks are up to date by
running

```sh
    python3 tools/git-hooks/install.py --verify
```

## Git Hooks

The installed `pre-commit` hook runs all executable scripts from `<git hooks dir>/pre-commit.d` in
alphabetical order. You can add your own scripts there if necessary, they'll be preserved across
updates.

### Git configuration check `00-configuration.sh`

This script verifies that the repository has `core.autocrlf` disabled, and the installed hooks match
what is checked out in the repo.

### Basic file linting `01-lint.sh`

This script verifies that the changed text files use `LF` as the line ending, have no trailing
whitespaces or `TAB` characters, and the last line ends with the end-of-line character.
It recognizes popular formats that need deviation from the rule (e.g. `*.bat` files enforce `CRLF`).

To exclude files from linting, list their names or glob patterns in `.nolint` in the project root, one
per line, in UTF-8. Patterns are matched against paths relative to the directory of `.nolint`; lines starting
with `#` are comments. No `..` or `.` are allowed in paths.

## Development

This project uses `pre-commit` for testing. It doesn't rely on itself to set up git or anything (yet).

To run checks:
- Install once with `pipx install pre-commit`.
- Run `pre-commit run --all-files`. It includes the `pytest` unit tests, which live next to the
  code as `*_test.py` and aren't copied into new projects.
- Run the slower integration tests, `*_integration_test.py`, with
  `pre-commit run --all-files --hook-stage manual pytest-integration`. CI runs them too.
