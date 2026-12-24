#!/usr/bin/env python3

# Initializes an empty project.
#
# Sets up:
# - A basic `.gitignore` (ignores `.*`, but not git-specific files)
# - Hooks (copies `git-hooks` from this repo into `tools/git-hooks` or a user-provided relative path)
#
# Also runs `git init` if the project isn't a repository yet, and stages the hooks to record that the
# scripts are executable: a file system without an executable bit (Windows) would lose it.
# Finally runs the copied `install.py` to enable the hooks in this checkout.
# Existing files are never overwritten.

import argparse
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

SOURCE_HOOKS = Path(__file__).resolve().parent / "git-hooks"
sys.path.insert(0, str(SOURCE_HOOKS))

from git import Git

GITIGNORE = """\
# Hidden files and directories.
.*

# Except the ones meant for git.
!.git*
!.mailmap
"""


def die(message):
    sys.exit(f"error: {message}")


def parse_hooks_dir(value):
    path = Path(value)
    if path.anchor or not path.parts:
        die(f"hooks directory must be a relative path inside the project: {value!r}")
    for part in path.parts:
        # The generated .gitignore would hide these, and this also rejects "..".
        if part == ".git" or (part.startswith(".") and not part.startswith(".git")):
            die(f"hooks directory must not contain {part!r}: {value!r}")
    return path


def copy_hooks(target):
    """Copies the hooks and returns the lists of all copied files and of the scripts among them."""
    files = []
    scripts = []
    for file in Git(SOURCE_HOOKS.parent).list_files(SOURCE_HOOKS.name):
        name = file.relative_to(SOURCE_HOOKS.name)
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(SOURCE_HOOKS / name, path)
        files.append(path)
        if path.read_bytes().startswith(b"#!"):
            path.chmod(path.stat().st_mode | 0o111)
            scripts.append(path)
    return files, scripts


def main():
    parser = argparse.ArgumentParser(description="Initializes an empty project.")
    parser.add_argument("project", type=Path,
                        help="root directory of the new project, created if missing")
    parser.add_argument("--hooks-dir", default="tools/git-hooks",
                        help="where to put the git hooks, relative to the project "
                             "(default: %(default)s)")
    args = parser.parse_args()

    project = args.project.resolve()
    hooks_dir = parse_hooks_dir(args.hooks_dir)
    gitignore = project / ".gitignore"
    target = project / hooks_dir

    # Check everything before touching anything, to not leave a partial setup behind.
    for path in (gitignore, target):
        if os.path.lexists(path):
            die(f"{path} already exists")
    for path in (project, *(project / p for p in hooks_dir.parents)):
        if path.exists() and not path.is_dir():
            die(f"{path} is not a directory")

    project.mkdir(parents=True, exist_ok=True)
    git = Git(project)
    if not (project / ".git").exists():
        git("init")

    gitignore.write_bytes(GITIGNORE.encode())
    files, scripts = copy_hooks(target)
    # Forced, as everything copied belongs to the project, even if some ignore rule matches it.
    for options, paths in (([], files), (["--chmod=+x"], scripts)):
        git("add", "--force", *options, "--",
            *(p.relative_to(project).as_posix() for p in paths))

    # The installer reports what it does, and why it fails.
    sys.stdout.flush()
    installer = [sys.executable, str(target / "install.py")]
    if subprocess.run(installer, check=False).returncode != 0:
        python = "python" if os.name == "nt" else "python3"
        command = f"{python} {shlex.quote((hooks_dir / 'install.py').as_posix())}"
        die(f"the project is set up, but the hooks aren't installed. "
            f"Fix the problem and run from the project root: {command}")

    print(f"Initialized {project}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.CalledProcessError) as e:
        die(e)
