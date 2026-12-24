# My Project Scaffolding

A collection of various tools I use in my projects.
Written for Python 3.14 and Git 2.31+.

## Setting up a new project

Just run `python3 kick-off.py <path-to-project>`. The script will generate the necessary scaffolding:
- Initializes the Git repository if not done already.
- Adds a basic `.gitignore`.
- Adds my favorite git hooks (manual install is still needed for other checkouts).

## Development

This project uses `pre-commit` for testing. It doesn't rely on itself to set up git or anything (yet).

To run checks:
- Install once with `pipx install pre-commit`.
- Run `pre-commit run --all-files`.
