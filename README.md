# My Project Scaffolding

A collection of various tools I use in my projects.
Written for Python 3.14 and Git 2.31+.

## Setting up a new project

Just run `python3 kick-off.py <path-to-project>`. The script will generate the necessary scaffolding:
- Initializes the Git repository if not done already.
- Adds a basic `.gitignore`.
- Copies my favorite git hooks into `tools/git-hooks` (change with `--hooks-dir <relative-path>`),
  stages them, and installs them into this checkout.
- Sets `core.autocrlf` to `false` for the repository.
- Prints the user name, email and signing key that Git will use, and warns if the name, the email or
  commit signing is not set up.

Existing files are never overwritten: the script stops if `.gitignore` or the hooks directory is
already there.

## Git hooks

Every other checkout of a project needs the hooks installed manually, from the project root:

    git config core.autocrlf false
    python3 tools/git-hooks/install.py

The installer only writes into a hooks directory that belongs to the repository. It fails if
`core.hooksPath` points outside of it, e.g. to a global hooks directory.

If Git converts line endings by default, clone with `git clone -c core.autocrlf=false <url>`:
changing the setting later doesn't fix the files that are already checked out.

Run the installer again after the hooks change or move. It records what it installs in
`install-stamp.json` in the hooks directory, and updates or removes the files that still match the
record. It changes nothing if that would destroy a file that you edited or added yourself, unless
`--force` is given.

The `pre-commit` hook runs the scripts from `pre-commit.d`:
- `00-configuration.sh` fails unless `core.autocrlf` is `false` and the installed hooks are up to
  date, as checked by `install.py --verify`.
- `01-lint.sh` checks the staged text files for tabs, trailing whitespace and line endings.

To exclude files from linting, list their names or glob patterns in `.nolint` in the project root, one
per line. Patterns are matched against paths relative to the directory of `.nolint`; lines starting
with `#` are comments. Patterns must be normalized: no `..`,
`./`, doubled or trailing slashes.

## Development

This project uses `pre-commit` for testing. It doesn't rely on itself to set up git or anything (yet).

To run checks:
- Install once with `pipx install pre-commit`.
- Run `pre-commit run --all-files`. It includes the `pytest` unit tests, which live next to the
  code as `*_test.py` and aren't copied into new projects.
- Run the slower integration tests, `*_integration_test.py`, with
  `pre-commit run --all-files --hook-stage manual pytest-integration`. CI runs them too.
