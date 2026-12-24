#!/usr/bin/env python3

# A one-per-checkout installer for the git hooks.
# Git doesn't allow the repository to define its own hooks, so every checkout must be configured manually.
#
# A hook consists of the script named after it and of the files in its ".d" directory.

import argparse
import filecmp
import io
import os
import shutil
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent


def die(message):
    sys.exit(f"error: {message}")


def git(*args):
    # Target the repository containing this script, not the one we're called from.
    env = {k: v for k, v in os.environ.items()
           if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE")}
    output = subprocess.check_output(["git", "-C", str(SCRIPT_DIR), *args], env=env)
    return os.fsdecode(output).rstrip("\r\n")


def find_hooks_dir():
    # Asking git handles worktrees (which share the main repository's hooks) and core.hooksPath.
    return Path(git("rev-parse", "--path-format=absolute", "--git-path", "hooks"))


def is_executable(path):
    if os.name == "nt":
        # There is no executable bit, Git for Windows goes by the shebang.
        with open(path, "rb") as f:
            return f.read(2) == b"#!"
    return os.access(path, os.X_OK)


def files_of(hook):
    """Lists the files of the hook, as paths relative to the hooks directory."""
    yield Path(hook)
    hook_d = Path(f"{hook}.d")
    # Everything that isn't gitignored, whether it is committed already or not.
    listing = git("ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", hook_d.name)
    for name in sorted({Path(n) for n in listing.split("\0") if n}):
        # The hook script doesn't look into subdirectories. A tracked file may be deleted locally.
        if name.parent == hook_d and (SCRIPT_DIR / name).is_file():
            yield name


def is_installed(source, target):
    # Matching content alone isn't enough, the executability has to match too.
    return (target.is_file()
            and filecmp.cmp(source, target, shallow=False)
            and is_executable(source) == is_executable(target))


def check_hook(hooks_dir, hook):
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

    for name in files_of(hook):
        target = hooks_dir / name
        if is_installed(SCRIPT_DIR / name, target):
            continue
        if target.is_dir() and not target.is_symlink():
            die(f"{target} is a directory")
        if os.path.lexists(target):
            conflicts.append(target)
    return conflicts


def install_hook(hooks_dir, hook):
    target_d = hooks_dir / f"{hook}.d"
    if not target_d.is_dir():
        if os.path.lexists(target_d):
            target_d.unlink()
        target_d.mkdir(parents=True)

    for name in files_of(hook):
        source = SCRIPT_DIR / name
        target = hooks_dir / name
        if not is_executable(source):
            print(f"warning: {name.as_posix()} is not executable, {hook} will not run it",
                  file=sys.stderr)
        if is_installed(source, target):
            print(f"Already installed: {target}", flush=True)
            continue
        # Remove first, to not write through a symlink.
        if os.path.lexists(target):
            target.unlink()
        # Copies the permissions along with the content.
        shutil.copy(source, target)
        print(f"Installed {target}", flush=True)


def main():
    parser = argparse.ArgumentParser(description="Installs the git hooks into this checkout.")
    parser.add_argument("-f", "--force", action="store_true",
                        help="overwrite the existing files")
    args = parser.parse_args()

    # A file name that the console encoding lacks mustn't crash the installation halfway.
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="backslashreplace")

    hooks_dir = find_hooks_dir()

    # Check everything before touching anything, to not leave a partial installation behind.
    conflicts = check_hook(hooks_dir, "pre-commit")
    if conflicts and not args.force:
        for path in conflicts:
            print(f"{path} already exists", file=sys.stderr)
        die("nothing was installed, use --force to overwrite")

    install_hook(hooks_dir, "pre-commit")


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.CalledProcessError) as e:
        die(e)
