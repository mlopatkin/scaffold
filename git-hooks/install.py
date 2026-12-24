#!/usr/bin/env python3

# A one-per-checkout installer for the git hooks.
# Git doesn't allow the repository to define its own hooks, so every checkout must be configured manually.
#
# A hook consists of the script named after it and of the files in its ".d" directory.
# A "TOOLS_PATH=..." line in any of these is pointed at the directory of this installer.
#
# Warns if core.autocrlf isn't false, as the hooks need LF line endings.
#
# With --verify nothing is changed, the installed hooks are only checked to be up to date.

import argparse
import io
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from git import Git

SCRIPT_DIR = Path(__file__).resolve().parent


def die(message):
    sys.exit(f"error: {message}")


def find_hooks_dir(git):
    """Returns the hooks directory of the repository, failing if it isn't local to it."""

    def rev_parse(*args):
        return Path(git("rev-parse", "--path-format=absolute", *args))

    # Asking git handles worktrees (which share the main repository's hooks) and core.hooksPath.
    hooks_dir = rev_parse("--git-path", "hooks")
    # core.hooksPath may point anywhere, e.g. to a directory shared by all repositories. The hooks
    # of this repository must not end up there. The common git directory is outside of the root
    # in worktrees.
    local_dirs = (git.root, rev_parse("--git-common-dir"))
    if not any(hooks_dir.resolve().is_relative_to(d.resolve()) for d in local_dirs):
        die(f"the hooks directory {hooks_dir} is outside of the repository, check where it is set: "
            "git config --show-origin core.hooksPath")
    return hooks_dir


def set_tools_path(content, tools_path):
    """Returns the content of a hook file with the TOOLS_PATH line, if any, set to the path."""
    line = os.fsencode(f"TOOLS_PATH={shlex.quote(tools_path)}")
    # A function as the replacement keeps backslashes in the path as they are.
    return re.sub(rb"(?m)^TOOLS_PATH=[^\r\n]*", lambda _: line, content)


def is_executable(path):
    if os.name == "nt":
        # There is no executable bit, Git for Windows goes by the shebang.
        with open(path, "rb") as f:
            return f.read(2) == b"#!"
    return os.access(path, os.X_OK)


def files_of(git, hook):
    """Lists the files of the hook, as paths relative to the hooks directory."""
    yield Path(hook)
    hook_d = Path(f"{hook}.d")
    script_dir = SCRIPT_DIR.relative_to(git.root)
    for file in git.list_files((script_dir / hook_d).as_posix()):
        name = file.relative_to(script_dir)
        # The hook script doesn't look into subdirectories.
        if name.parent == hook_d:
            yield name


def is_unmodified(name, target):
    """Checks if the target can be overwritten without losing anything but the tools path."""
    source = SCRIPT_DIR / name

    def without_tools_path(path):
        return set_tools_path(path.read_bytes(), "")

    # Matching content alone isn't enough, the executability has to match too.
    return (target.is_file()
            and without_tools_path(target) == without_tools_path(source)
            and is_executable(target) == is_executable(source))


def check_hook(git, hooks_dir, hook):
    """Returns the paths that installing the hook would overwrite."""
    main_script = SCRIPT_DIR / hook
    if not main_script.is_file():
        die(f"no hook to install at {main_script}")
    # Git ignores a hook that isn't executable.
    if not is_executable(main_script):
        die(f"{main_script} is not executable")

    conflicts = []
    target_d = hooks_dir / f"{hook}.d"
    if os.path.lexists(target_d) and not target_d.is_dir():
        conflicts.append(target_d)

    for name in files_of(git, hook):
        target = hooks_dir / name
        if is_unmodified(name, target):
            continue
        if target.is_dir() and not target.is_symlink():
            die(f"{target} is a directory")
        if os.path.lexists(target):
            conflicts.append(target)
    return conflicts


def verify_hook(git, hooks_dir, hook, tools_path):
    """
    Returns the descriptions of the installed files that differ from what installing the hook would
    produce. Other files in the hooks directory don't matter.
    """
    problems = []
    for name in files_of(git, hook):
        source = SCRIPT_DIR / name
        target = hooks_dir / name
        if not target.is_file():
            problems.append(f"{target} is missing")
        elif target.read_bytes() != set_tools_path(source.read_bytes(), tools_path):
            problems.append(f"{target} differs from {source}")
        elif is_executable(target) != is_executable(source):
            problems.append(f"{target} and {source} differ in being executable")
    return problems


def install_hook(git, hooks_dir, hook, tools_path):
    target_d = hooks_dir / f"{hook}.d"
    if not target_d.is_dir():
        if os.path.lexists(target_d):
            target_d.unlink()
        target_d.mkdir(parents=True)

    for name in files_of(git, hook):
        source = SCRIPT_DIR / name
        target = hooks_dir / name
        if not is_executable(source):
            print(f"warning: {name.as_posix()} is not executable, {hook} will not run it",
                  file=sys.stderr)
        # Remove first, to not write through a symlink.
        if os.path.lexists(target):
            target.unlink()
        target.write_bytes(set_tools_path(source.read_bytes(), tools_path))
        shutil.copymode(source, target)
        print(f"Installed {target}", flush=True)


def main():
    parser = argparse.ArgumentParser(description="Installs the git hooks into this checkout.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("-f", "--force", action="store_true",
                      help="overwrite the existing files")
    mode.add_argument("--verify", action="store_true",
                      help="only check that the installed hooks are up to date")
    args = parser.parse_args()

    # A file name that the console encoding lacks mustn't crash the installation halfway.
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="backslashreplace")

    # Target the repository containing this script, not the one we're called from.
    git = Git.containing(SCRIPT_DIR)
    hooks_dir = find_hooks_dir(git)
    tools_path = SCRIPT_DIR.relative_to(git.root).as_posix()

    if args.verify:
        problems = verify_hook(git, hooks_dir, "pre-commit", tools_path)
        if problems:
            for problem in problems:
                print(problem, file=sys.stderr)
            python = "python" if os.name == "nt" else "python3"
            installer = shlex.quote(f"{tools_path}/{Path(__file__).name}")
            die(f"the installed hooks are out of date, run: {python} {installer} --force")
        return

    # Check everything before touching anything, to not leave a partial installation behind.
    conflicts = check_hook(git, hooks_dir, "pre-commit")
    if conflicts and not args.force:
        for path in conflicts:
            print(f"{path} already exists", file=sys.stderr)
        die("nothing was installed, use --force to overwrite")

    install_hook(git, hooks_dir, "pre-commit", tools_path)

    if not git.is_autocrlf_disabled():
        print("warning: core.autocrlf is not false, commits will be rejected. "
              "Run: git config core.autocrlf false", file=sys.stderr)


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.CalledProcessError) as e:
        die(e)
