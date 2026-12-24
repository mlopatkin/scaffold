#!/usr/bin/env python3

# A one-per-checkout installer for the git hooks.
# Git doesn't allow the repository to define its own hooks, so every checkout must be configured manually.
#
# A hook consists of the script named after it and of the files in its ".d" directory.
# A "TOOLS_PATH=..." line in any of these is pointed at the directory of this installer.
#
# What gets installed is recorded in a stamp file in the hooks directory. Files that still match
# their record are updated or removed without --force, other existing files are left alone.
#
# Warns if core.autocrlf isn't false, as the hooks need LF line endings.
#
# With --verify nothing is changed, the installed hooks are only checked to be up to date.

import argparse
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

from git import Git

SCRIPT_DIR = Path(__file__).resolve().parent
HOOKS = ("pre-commit",)
STAMP_NAME = "install-stamp.json"


class Record(NamedTuple):
    """What the stamp file remembers about an installed file."""

    sha256: str
    executable: bool


class Source(NamedTuple):
    """A file to install."""

    path: Path
    content: bytes  # As it gets installed, with the tools path set.
    record: Record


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


def make_record(content, executable):
    return Record(hashlib.sha256(content).hexdigest(), executable)


def collect_sources(git, tools_path):
    """Returns the files to install, keyed by their paths relative to the hooks directory."""
    sources = {}
    for hook in HOOKS:
        main_script = SCRIPT_DIR / hook
        if not main_script.is_file():
            die(f"no hook to install at {main_script}")
        # Git ignores a hook that isn't executable.
        if not is_executable(main_script):
            die(f"{main_script} is not executable")

        for name in files_of(git, hook):
            path = SCRIPT_DIR / name
            content = set_tools_path(path.read_bytes(), tools_path)
            record = make_record(content, is_executable(path))
            sources[name.as_posix()] = Source(path, content, record)
    return sources


def matches(target, record):
    return (record is not None and target.is_file()
            and make_record(target.read_bytes(), is_executable(target)) == record)


def read_stamp(hooks_dir):
    """Returns the records of the installed files, keyed like the sources."""
    stamp = hooks_dir / STAMP_NAME
    if not os.path.lexists(stamp):
        return {}
    try:
        files = json.loads(stamp.read_bytes())["files"]
        records = {name: Record(r["sha256"], r["executable"]) for name, r in files.items()}
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise ValueError(f"cannot read {stamp}: {e!r}") from e
    for name in records:
        # Files listed here get deleted, so they must not point outside of the hooks directory.
        # Only the parent is resolved: a file that is a symlink may point anywhere, as removing it
        # removes just the link.
        path = hooks_dir / name
        if path.name == ".." or not path.parent.resolve().is_relative_to(hooks_dir.resolve()):
            raise ValueError(f"cannot read {stamp}: unsafe path {name!r}")
    return records


def write_atomically(target, content, mode_source=None):
    """
    Writes the file so that it is never seen partially written or with the wrong permissions. A
    symlink at the target is replaced, not written through.
    """
    # The dot keeps a leftover from being run as a hook script.
    temp = target.with_name(f".{target.name}.tmp")
    temp.unlink(missing_ok=True)
    try:
        temp.write_bytes(content)
        if mode_source:
            shutil.copymode(mode_source, temp)
        temp.replace(target)
    finally:
        # Already gone if the replacement worked.
        temp.unlink(missing_ok=True)


def write_stamp(hooks_dir, sources):
    files = {name: source.record._asdict() for name, source in sorted(sources.items())}
    content = json.dumps({"files": files}, indent=2) + "\n"
    write_atomically(hooks_dir / STAMP_NAME, content.encode())


def check_install(hooks_dir, sources, stamp):
    """Returns the descriptions of what installing would destroy."""
    conflicts = []
    for hook in HOOKS:
        target_d = hooks_dir / f"{hook}.d"
        if os.path.lexists(target_d) and not target_d.is_dir():
            conflicts.append(f"{target_d} already exists")

    for name in sorted(sources.keys() | stamp.keys()):
        target = hooks_dir / name
        if target.is_dir() and not target.is_symlink():
            die(f"{target} is a directory")
        if not os.path.lexists(target):
            continue
        if name in sources and matches(target, sources[name].record):
            continue
        if matches(target, stamp.get(name)):
            continue
        reason = "was modified after installation" if name in stamp else "already exists"
        conflicts.append(f"{target} {reason}")
    return conflicts


def verify_install(hooks_dir, sources, stamp):
    """
    Returns the descriptions of how the installed files differ from what installing would produce.
    Files that were never installed don't matter.
    """
    problems = []
    for name, source in sources.items():
        target = hooks_dir / name
        if not target.is_file():
            problems.append(f"{target} is missing")
        elif target.read_bytes() != source.content:
            problems.append(f"{target} differs from {source.path}")
        elif is_executable(target) != source.record.executable:
            problems.append(f"{target} and {source.path} differ in being executable")
    for name in sorted(stamp.keys() - sources.keys()):
        if os.path.lexists(hooks_dir / name):
            problems.append(f"{hooks_dir / name} is left over from an earlier installation")
    return problems


def install(hooks_dir, sources, stamp):
    for name in sorted(stamp.keys() - sources.keys()):
        target = hooks_dir / name
        if os.path.lexists(target):
            target.unlink()
            print(f"Removed {target}", flush=True)

    for hook in HOOKS:
        target_d = hooks_dir / f"{hook}.d"
        if not target_d.is_dir():
            if os.path.lexists(target_d):
                target_d.unlink()
            target_d.mkdir(parents=True)

    for name, source in sources.items():
        target = hooks_dir / name
        if not source.record.executable:
            print(f"warning: {name} is not executable, the hook will not run it", file=sys.stderr)
        if matches(target, source.record):
            print(f"Already installed: {target}", flush=True)
            continue
        write_atomically(target, source.content, source.path)
        print(f"Installed {target}", flush=True)

    # Last, so that an interrupted installation can be run again.
    write_stamp(hooks_dir, sources)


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

    sources = collect_sources(git, tools_path)
    try:
        stamp = read_stamp(hooks_dir)
    except ValueError as e:
        if not args.force:
            die(f"{e}, use --force to discard it")
        print(f"warning: {e}, discarding it", file=sys.stderr)
        stamp = {}

    if args.verify:
        problems = verify_install(hooks_dir, sources, stamp)
        if problems:
            for problem in problems:
                print(problem, file=sys.stderr)
            python = "python" if os.name == "nt" else "python3"
            installer = shlex.quote(f"{tools_path}/{Path(__file__).name}")
            die(f"the installed hooks are out of date, run: {python} {installer}")
        return

    # Check everything before touching anything, to not leave a partial installation behind.
    conflicts = check_install(hooks_dir, sources, stamp)
    if conflicts and not args.force:
        for conflict in conflicts:
            print(conflict, file=sys.stderr)
        die("nothing was installed, use --force to overwrite")

    install(hooks_dir, sources, stamp)

    if not git.is_autocrlf_disabled():
        print("warning: core.autocrlf is not false, commits will be rejected. "
              "Run: git config core.autocrlf false", file=sys.stderr)


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.CalledProcessError) as e:
        die(e)
