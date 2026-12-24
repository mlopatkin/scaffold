#!/usr/bin/env python3

# Initializes an empty project.
#
# Sets up:
# - A basic `.gitignore` (ignores `.*`, but not git-specific files and `.nolint`)
# - Hooks (copies `git-hooks` from this repo into `tools/git-hooks` or a user-provided relative path)
#
# Also runs `git init` if the project isn't a repository yet, and stages the hooks to record that the
# scripts are executable: a file system without an executable bit (Windows) would lose it.
# Runs the copied `install.py` to enable the hooks in this checkout.
# Finally reports the identity and the signing setup of git, warning about what is missing.
# Existing files are never overwritten.

import argparse
import io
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

# And the list of files the linter skips.
!.nolint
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
        # Tests of the hooks stay in this repository.
        if name.name.endswith("_test.py"):
            continue
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(SOURCE_HOOKS / name, path)
        files.append(path)
        if path.read_bytes().startswith(b"#!"):
            path.chmod(path.stat().st_mode | 0o111)
            scripts.append(path)
    return files, scripts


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


def main():
    parser = argparse.ArgumentParser(description="Initializes an empty project.")
    parser.add_argument("project", type=Path,
                        help="root directory of the new project, created if missing")
    parser.add_argument("--hooks-dir", default="tools/git-hooks",
                        help="where to put the git hooks, relative to the project "
                             "(default: %(default)s)")
    args = parser.parse_args()

    # Names may have characters that the console encoding lacks.
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="backslashreplace")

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

    # Before anything gets staged or checked out.
    if not git.is_autocrlf_disabled():
        warn("setting core.autocrlf to false for this repository, the hooks need LF line endings")
    # Explicitly, to not depend on the global setting staying as it is.
    git("config", "core.autocrlf", "false")

    gitignore.write_bytes(GITIGNORE.encode())
    files, scripts = copy_hooks(target)
    files.append(gitignore)

    # The installer reports what it does, and why it fails.
    sys.stdout.flush()
    installer = [sys.executable, str(target / "install.py")]
    installed = subprocess.run(installer, check=False).returncode == 0

    # Forced, as everything copied belongs to the project, even if some ignore rule matches it.
    for options, paths in (([], files), (["--chmod=+x"], scripts)):
        git("add", "--force", *options, "--",
            *(p.relative_to(project).as_posix() for p in paths))

    if not installed:
        python = "python" if os.name == "nt" else "python3"
        command = f"{python} {shlex.quote((hooks_dir / 'install.py').as_posix())}"
        die(f"the project is set up, but the hooks aren't installed. "
            f"Fix the problem and run from the project root: {command}")

    print(f"Initialized {project}")
    report_identity(git)
    report_signing(git)


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.CalledProcessError) as e:
        die(e)
