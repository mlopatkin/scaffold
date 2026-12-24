#!/usr/bin/env python3

# Initializes an empty project with `init` and brings its hooks up to date with `update`.
#
# `init` sets up:
# - A basic `.gitignore` (ignores `.*`, but not git-specific files, `.nolint` and the stamp)
# - Tools (copies `git-hooks` from this repo into `tools/` or a user-provided relative path). Other
#   subdirectories of it belong to the project.
# - `.project-scaffold`, the stamp that records the copied files
#
# Also runs `git init` if the project isn't a repository yet, and stages the hooks to record that the
# scripts are executable: a file system without an executable bit (Windows) would lose it.
# Runs the copied `install.py` to enable the hooks in this checkout.
# Finally reports the identity and the signing setup of git, warning about what is missing.
# Existing files are never overwritten. An interrupted `init` can be run again.
#
# `update` makes the recorded files match the ones in this repository. It changes nothing if that
# would destroy changes made in the project, unless `--force` is given. `.gitignore` belongs to the
# project and isn't recorded. The git configuration is left as it is.

import argparse
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

SOURCE_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(SOURCE_ROOT / "git-hooks"))

from git import Git
from stamp import (
    Source,
    make_record,
    matches,
    records_from_json,
    records_to_json,
    write_atomically,
)

STAMP_NAME = ".project-scaffold"
# The directories of this repository that get copied into the tools directory of a project.
MANAGED_DIRS = ("git-hooks",)

GITIGNORE = """\
# Hidden files and directories.
.*

# Except the ones meant for git.
!.git*
!.mailmap

# And the list of files the linter skips.
!.nolint

# And the record of the scaffolded files.
!.project-scaffold
"""


def die(message):
    sys.exit(f"error: {message}")


def parse_tools_dir(value):
    path = Path(value)
    if path.anchor or not path.parts:
        die(f"tools directory must be a relative path inside the project: {value!r}")
    for part in path.parts:
        # The generated .gitignore would hide these, and this also rejects "..".
        if part == ".git" or (part.startswith(".") and not part.startswith(".git")):
            die(f"tools directory must not contain {part!r}: {value!r}")
    return path


def collect_sources():
    """Returns the files of the scaffold, keyed by their paths relative to the tools directory."""
    sources = {}
    for name in Git(SOURCE_ROOT).list_files(*MANAGED_DIRS):
        # Tests of the tools stay in this repository.
        if name.name.endswith("_test.py"):
            continue
        path = SOURCE_ROOT / name
        # The hooks need LF, however this repository happens to be checked out.
        content = path.read_bytes().replace(b"\r\n", b"\n")
        record = make_record(content, content.startswith(b"#!"))
        sources[name.as_posix()] = Source(path, content, record)
    return sources


def read_stamp(project):
    """Returns the tools directory, relative to the project, and the records of its files."""
    stamp = project / STAMP_NAME
    if not stamp.is_file():
        die(f"{stamp} not found, only projects set up with 'init' can be updated")
    try:
        data = json.loads(stamp.read_bytes())
        tools_dir = parse_tools_dir(data["tools_dir"])
        return tools_dir, records_from_json(data["files"], project / tools_dir)
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        die(f"cannot read {stamp}: {e}")


def write_stamp(project, tools_dir, sources):
    data = {"tools_dir": tools_dir.as_posix(), "files": records_to_json(sources)}
    content = json.dumps(data, indent=2) + "\n"
    write_atomically(project / STAMP_NAME, content.encode())


def check_init(project, target, sources):
    """
    Dies if the project has something that `init` would have to overwrite. What an interrupted
    `init` has left behind is fine, as long as it is unchanged.
    """
    stamp = project / STAMP_NAME
    if os.path.lexists(stamp):
        die(f"{stamp} already exists, use 'update' for a project that is already set up")

    gitignore = project / ".gitignore"
    if os.path.lexists(gitignore) and (gitignore.is_symlink() or not gitignore.is_file()
                                       or gitignore.read_bytes() != GITIGNORE.encode()):
        die(f"{gitignore} already exists")

    records = {target / name: source.record for name, source in sources.items()}
    directories = {parent for path in records for parent in path.parents}
    for managed in (target / d for d in MANAGED_DIRS):
        for path in (managed, *managed.rglob("*")):
            if not os.path.lexists(path):
                continue
            expected = path.is_dir() if path in directories else matches(path, records.get(path))
            if path.is_symlink() or not expected:
                die(f"{path} already exists")


def check_update(target, sources, records):
    """Returns the descriptions of what updating the target directory would destroy."""

    def is_unchanged(name):
        return name not in sources and matches(target / name, records.get(name))

    conflicts = set()
    for name in sorted(sources.keys() | records.keys()):
        path = target / name
        # A file that stands where a directory has to be. The ones that are going to be removed
        # anyway are fine.
        for parent in Path(name).parents:
            blocker = target / parent
            if (name in sources and os.path.lexists(blocker) and not blocker.is_dir()
                    and not is_unchanged(parent.as_posix())):
                conflicts.add(f"{blocker} is not a directory")
        if path.is_dir() and not path.is_symlink():
            die(f"{path} is a directory")

        exists = os.path.lexists(path)
        source = sources.get(name)
        # Already as it has to be.
        if matches(path, source.record) if source else not exists:
            continue
        # Untouched since it was written.
        if matches(path, records.get(name)):
            continue
        if name not in records:
            if exists:
                conflicts.add(f"{path} already exists")
        else:
            conflicts.add(f"{path} was {'modified' if exists else 'deleted'}")
    return sorted(conflicts)


def apply_update(target, sources, records):
    """
    Makes the files in the target directory match the sources. Returns the names of the written and
    of the removed files.
    """
    removed = sorted(records.keys() - sources.keys())
    for name in removed:
        (target / name).unlink(missing_ok=True)

    written = []
    for name, source in sorted(sources.items()):
        path = target / name
        if matches(path, source.record):
            continue
        for parent in reversed(Path(name).parents):
            directory = target / parent
            if os.path.lexists(directory) and not directory.is_dir():
                directory.unlink()
            directory.mkdir(parents=True, exist_ok=True)
        write_atomically(path, source.content, source.path)
        if source.record.executable:
            path.chmod(path.stat().st_mode | 0o111)
        written.append(name)
    return written, removed


def stage(git, tools_dir, sources, written, removed):
    """
    Stages the changes, except the stamp, and records that the scripts are executable.
    """

    def paths(names):
        return [(tools_dir / name).as_posix() for name in names]

    if removed:
        git("rm", "--cached", "--force", "--quiet", "--ignore-unmatch", "--", *paths(removed))
    # Forced, as everything copied belongs to the project, even if some ignore rule matches it.
    if written:
        git("add", "--force", "--", *paths(written))
    scripts = [name for name in written if sources[name].record.executable]
    if scripts:
        git("add", "--force", "--chmod=+x", "--", *paths(scripts))


def stage_stamp(git):
    git("add", "--force", "--", STAMP_NAME)


def run_installer(project, tools_dir):
    """Runs the installer of the project. Returns the command to run it again if it fails."""
    # The installer reports what it does, and why it fails.
    sys.stdout.flush()
    script = tools_dir / "git-hooks" / "install.py"
    installer = [sys.executable, str(project / script)]
    if subprocess.run(installer, check=False).returncode == 0:
        return None
    python = "python" if os.name == "nt" else "python3"
    return f"{python} {shlex.quote(script.as_posix())}"


def warn(message):
    print(f"warning: {message}", file=sys.stderr, flush=True)


def report_identity(git):
    for option, label, example in (("user.name", "User name", "Your Name"),
                                   ("user.email", "User email", "you@example.com")):
        value = git.config(option)
        print(f"{label}: {value or '(not set)'}", flush=True)
        if not value:
            warn(f'{option} is not set, run: git config {option} "{example}"')


def find_gpg(git):
    """Returns the gpg program that git uses, or None if it cannot be found."""
    program = git.config("gpg.openpgp.program") or git.config("gpg.program") or "gpg"
    found = shutil.which(program)
    if not found and program == "gpg" and os.name == "nt":
        # Git for Windows brings its own gpg, which usually isn't in PATH.
        bundled = Path(git("--exec-path")).parents[2] / "usr" / "bin" / "gpg.exe"
        found = str(bundled) if bundled.is_file() else None
    return found


def list_secret_keys(gpg, *key_ids):
    """
    Lists the usable signing keys as (id, user ids) pairs. Only the public parts of the keys are
    read, so this never asks for a passphrase.
    """
    command = [gpg, "--batch", "--no-tty", "--with-colons", "--list-secret-keys", *key_ids]
    result = subprocess.run(command, capture_output=True, check=False)
    keys = []
    user_ids = None
    for line in result.stdout.decode("utf-8", "replace").splitlines():
        fields = line.split(":")
        if fields[0] == "sec":
            user_ids = None
            # Skip revoked, expired, disabled and invalid keys, and the ones that cannot sign.
            usable = fields[1] not in ("r", "e", "d", "i")
            if usable and "S" in fields[11] and "D" not in fields[11]:
                user_ids = []
                keys.append((fields[4], user_ids))
        elif fields[0] == "uid" and user_ids is not None and fields[1] not in ("r", "e"):
            user_ids.append(fields[9].replace("\\x3a", ":"))
    return keys


def print_keys(keys):
    for key_id, user_ids in keys:
        print(f"  {key_id}  {', '.join(user_ids)}")


def report_signing(git):
    if git.config("commit.gpgsign", "--type=bool") != "true":
        warn("commit signing is not enabled, run: git config commit.gpgsign true")

    key_id = git.config("user.signingkey")
    key_format = git.config("gpg.format") or "openpgp"
    if key_format != "openpgp":
        print(f"Signing key ({key_format}): {key_id or '(not set)'}")
        return

    gpg = find_gpg(git)
    if not gpg:
        print(f"Signing key: {key_id or '(not set)'}", flush=True)
        warn("cannot find gpg to get the details of the signing keys")
        return

    if key_id:
        keys = list_secret_keys(gpg, key_id)
        print(f"Signing key: {key_id}", flush=True)
        if keys:
            print_keys(keys)
        else:
            warn(f"there is no usable secret key for {key_id}")
        return

    print("Signing key: (user.signingkey is not set)")
    keys = list_secret_keys(gpg)
    if keys:
        print("Available signing keys:")
        print_keys(keys)
        print("To choose one, run: git config user.signingkey <key id>", flush=True)
    else:
        warn("there are no secret keys to sign with")


def init(args):
    project = args.project.resolve()
    tools_dir = parse_tools_dir(args.tools_dir)
    gitignore = project / ".gitignore"
    target = project / tools_dir

    # Check everything before touching anything, to not leave a partial setup behind.
    # The tools directory itself may exist, with things of the project in it.
    for path in (project, target, *(project / p for p in tools_dir.parents)):
        if path.exists() and not path.is_dir():
            die(f"{path} is not a directory")
    sources = collect_sources()
    check_init(project, target, sources)

    project.mkdir(parents=True, exist_ok=True)
    git = Git(project)
    if not (project / ".git").exists():
        git("init")

    # Before anything gets staged or checked out.
    if not git.is_autocrlf_disabled():
        warn("setting core.autocrlf to false for this repository, the hooks need LF line endings")
    # Explicitly, to not depend on the global setting staying as it is.
    git("config", "core.autocrlf", "false")

    gitignore.write_bytes(GITIGNORE.encode())
    apply_update(target, sources, {})

    git("add", "--force", "--", gitignore.name)
    # Everything, as an interrupted run might have written some of the files without staging them.
    stage(git, tools_dir, sources, sorted(sources), [])
    # The stamp marks the setup as complete, so it comes after everything that may need a retry.
    # If only staging the stamp itself fails, `update` does it.
    write_stamp(project, tools_dir, sources)
    stage_stamp(git)

    # Install hooks after staging, as the installer skips ignored files not in the index.
    failed_command = run_installer(project, tools_dir)
    if failed_command:
        die(f"the project is set up, but the hooks aren't installed. "
            f"Fix the problem and run from the project root: {failed_command}")

    print(f"Initialized {project}")
    report_identity(git)
    report_signing(git)


def update(args):
    project = args.project.resolve()
    if not (project / ".git").exists():
        die(f"{project} is not the root of a git repository")
    tools_dir, records = read_stamp(project)
    target = project / tools_dir
    if not target.resolve().is_relative_to(project):
        die(f"Stamp-defined tools directory `{target}` leads outside of the project")

    sources = collect_sources()
    # Check everything before touching anything, to not leave a partial update behind.
    conflicts = check_update(target, sources, records)
    if conflicts and not args.force:
        for conflict in conflicts:
            print(conflict, file=sys.stderr)
        die("nothing was updated, use --force to overwrite")

    written, removed = apply_update(target, sources, records)
    for name in removed:
        print(f"Removed {target / name}")
    for name in written:
        print(f"Updated {target / name}")

    # Including what already matched, e.g. after an interrupted update.
    changed = {name for name, source in sources.items() if records.get(name) != source.record}
    git = Git(project)
    stage(git, tools_dir, sources, sorted(changed | set(written)), removed)
    # After staging, so that an interrupted update can be run again: the old records tell what to
    # stage. The stamp itself is staged by every update.
    write_stamp(project, tools_dir, sources)
    stage_stamp(git)

    # Install hooks after staging, as the installer skips ignored files not in the index.
    failed_command = run_installer(project, tools_dir)
    if failed_command:
        die(f"the files are updated, but the hooks aren't installed. "
            f"Fix the problem and run from the project root: {failed_command}")
    print(f"Updated {project}")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Initializes and updates projects.")
    commands = parser.add_subparsers(required=True, metavar="command")

    init_parser = commands.add_parser("init", help="set up a new project")
    init_parser.set_defaults(run=init)
    init_parser.add_argument("project", type=Path,
                             help="root directory of the new project, created if missing")
    init_parser.add_argument("--tools-dir", default="tools",
                             help="where to put the tools, relative to the project "
                                  "(default: %(default)s)")

    update_parser = commands.add_parser("update", help="update the tools of a project")
    update_parser.set_defaults(run=update)
    update_parser.add_argument("project", type=Path, help="root directory of the project")
    update_parser.add_argument("-f", "--force", action="store_true",
                               help="discard the changes made to the files in the project")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)

    # Names may have characters that the console encoding lacks.
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="backslashreplace")

    args.run(args)


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.CalledProcessError) as e:
        die(e)
