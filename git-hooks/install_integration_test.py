"""
Tests of running install.py against a real repository with its own small set of hook files: how the
command line, git and the steps of the installation fit together. The rules of what gets replaced or
removed are covered by install_test.py.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HOOKS_SOURCE = Path(__file__).resolve().parent
STAMP = 'install-stamp.json'
CONFIGURING_VARS = ('GIT_', 'PYTHONPATH')


def script(body):
    return f'#!/bin/sh\n{body}\n'.encode()


def write_script(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(script(body))
    path.chmod(0o755)


class Repo:
    def __init__(self, root):
        self.root = root
        self.tools = root / 'tools'
        self.hooks = root / '.git' / 'hooks'
        # Keep the tests away from the configuration of the user and from a surrounding git hook.
        config = root.parent / 'gitconfig'
        config.write_bytes(b'[core]\n\tautocrlf = false\n')
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(CONFIGURING_VARS)}
        self.env |= {'GIT_CONFIG_GLOBAL': str(config), 'GIT_CONFIG_NOSYSTEM': '1'}

    def install(self, *args):
        return subprocess.run([sys.executable, str(self.tools / 'install.py'), *args],
                              env=self.env, capture_output=True, text=True, check=False)

    def installed(self, name):
        return (self.hooks / name).read_bytes()


@pytest.fixture
def repo(tmp_path):
    result = Repo(tmp_path / 'repo')
    result.root.mkdir()
    subprocess.run(['git', 'init', '-q', str(result.root)], env=result.env, check=True)
    result.tools.mkdir()
    for name in ('install.py', 'git.py', 'stamp.py'):
        shutil.copy(HOOKS_SOURCE / name, result.tools / name)
    write_script(result.tools / 'pre-commit', 'HOOKS_SOURCE_DIR=unset')
    write_script(result.tools / 'pre-commit.d' / 'a.sh', 'echo a')
    write_script(result.tools / 'pre-commit.d' / 'b.sh', 'echo b')
    return result


@pytest.fixture
def installed(repo):
    result = repo.install()
    assert result.returncode == 0, result.stderr
    return repo


def test_install_records_the_files(installed):
    stamp = json.loads(installed.installed(STAMP))

    assert sorted(stamp['files']) == ['pre-commit', 'pre-commit.d/a.sh', 'pre-commit.d/b.sh']
    assert installed.installed('pre-commit') == script('HOOKS_SOURCE_DIR=tools')
    assert installed.install('--verify').returncode == 0


def test_update_replaces_unmodified_files_and_removes_stale_ones(installed):
    write_script(installed.tools / 'pre-commit.d' / 'a.sh', 'echo new a')
    (installed.tools / 'pre-commit.d' / 'b.sh').unlink()

    assert installed.install('--verify').returncode == 1

    result = installed.install()

    assert result.returncode == 0, result.stderr
    assert installed.installed('pre-commit.d/a.sh') == script('echo new a')
    assert not (installed.hooks / 'pre-commit.d' / 'b.sh').exists()
    assert installed.install('--verify').returncode == 0


def test_conflict_changes_nothing_unless_forced(installed):
    write_script(installed.hooks / 'pre-commit.d' / 'b.sh', 'echo mine')
    write_script(installed.tools / 'pre-commit.d' / 'a.sh', 'echo new a')

    result = installed.install()

    assert result.returncode == 1
    assert 'was modified' in result.stderr
    assert installed.installed('pre-commit.d/a.sh') == script('echo a')
    assert installed.installed('pre-commit.d/b.sh') == script('echo mine')

    assert installed.install('--force').returncode == 0
    assert installed.installed('pre-commit.d/a.sh') == script('echo new a')
    assert installed.installed('pre-commit.d/b.sh') == script('echo b')


def test_moved_tools_are_updated_without_force(installed):
    installed.tools = installed.tools.rename(installed.root / 'moved')

    result = installed.install()

    assert result.returncode == 0, result.stderr
    assert installed.installed('pre-commit') == script('HOOKS_SOURCE_DIR=moved')


def test_bad_stamp_is_rejected_unless_forced(installed):
    (installed.hooks / STAMP).write_text('not json')

    assert installed.install().returncode == 1
    assert installed.install('--force').returncode == 0
    assert installed.install('--verify').returncode == 0
