"""
Tests of running kickoff.py against real repositories, from a scaffold with its own small set of
hook files. The rules of what gets replaced or removed are covered by kickoff_test.py.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCAFFOLD_SOURCE = Path(__file__).resolve().parent
CONFIGURING_VARS = ('GIT_', 'PYTHONPATH')


def script(body):
    return f'#!/bin/sh\n{body}\n'.encode()


def write_script(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(script(body))
    path.chmod(0o755)


class Scaffold:
    def __init__(self, root):
        self.root = root / 'scaffold'
        self.hooks = self.root / 'git-hooks'
        self.project = root / 'project'
        # Keep the tests away from the configuration and the keys of the user.
        config = root / 'gitconfig'
        config.write_bytes(b'[core]\n\tautocrlf = false\n[gpg]\n\tprogram = no-such-gpg\n')
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(CONFIGURING_VARS)}
        self.env |= {'GIT_CONFIG_GLOBAL': str(config), 'GIT_CONFIG_NOSYSTEM': '1'}

    def git(self, root, *args):
        return subprocess.run(['git', '-C', str(root), *args], env=self.env, capture_output=True,
                              text=True, check=True).stdout

    def kickoff(self, *args):
        return subprocess.run([sys.executable, str(self.root / 'kickoff.py'), *args],
                              env=self.env, capture_output=True, text=True, check=False)

    def staged(self):
        """Returns the modes of the files in the index of the project."""
        lines = self.git(self.project, 'ls-files', '-s').splitlines()
        return {line.split('\t')[1]: line.split()[0] for line in lines}


@pytest.fixture
def scaffold(tmp_path):
    result = Scaffold(tmp_path)
    result.hooks.mkdir(parents=True)
    shutil.copy(SCAFFOLD_SOURCE / 'kickoff.py', result.root / 'kickoff.py')
    for name in ('install.py', 'git.py', 'stamp.py'):
        shutil.copy(SCAFFOLD_SOURCE / 'git-hooks' / name, result.hooks / name)
    (result.hooks / '.gitignore').write_bytes(b'__pycache__/\n')
    write_script(result.hooks / 'pre-commit', 'HOOKS_SOURCE_DIR=unset')
    write_script(result.hooks / 'pre-commit.d' / 'a.sh', 'echo a')
    result.git(result.root, 'init', '-q')
    return result


@pytest.fixture
def initialized(scaffold):
    result = scaffold.kickoff('init', str(scaffold.project))
    assert result.returncode == 0, result.stderr
    scaffold.git(scaffold.project, '-c', 'user.name=t', '-c', 'user.email=t@example.com',
                 '-c', 'commit.gpgsign=false', 'commit', '-q', '--no-verify', '-m', 'init')
    return scaffold


def test_init_stages_everything_and_installs_the_hooks(scaffold):
    result = scaffold.kickoff('init', str(scaffold.project))

    assert result.returncode == 0, result.stderr
    staged = scaffold.staged()
    assert staged['.project-scaffold'] == '100644'
    assert staged['.gitignore'] == '100644'
    assert staged['tools/git-hooks/git.py'] == '100644'
    assert staged['tools/git-hooks/pre-commit.d/a.sh'] == '100755'
    assert (scaffold.project / '.git/hooks/pre-commit.d/a.sh').is_file()
    assert scaffold.kickoff('init', str(scaffold.project)).returncode == 1


def test_init_keeps_what_the_tools_directory_has(scaffold):
    own = scaffold.project / 'build-tools/own/tool.sh'
    write_script(own, 'echo own')

    result = scaffold.kickoff('init', str(scaffold.project), '--tools-dir', 'build-tools')

    assert result.returncode == 0, result.stderr
    assert own.read_bytes() == script('echo own')
    staged = scaffold.staged()
    assert 'build-tools/git-hooks/install.py' in staged
    assert 'build-tools/own/tool.sh' not in staged
    installed = scaffold.project / '.git/hooks/pre-commit'
    assert installed.read_bytes() == script('HOOKS_SOURCE_DIR=build-tools/git-hooks')
    assert scaffold.kickoff('update', str(scaffold.project)).returncode == 0
    assert own.read_bytes() == script('echo own')


def test_update_stages_the_changes_and_reinstalls(initialized):
    write_script(initialized.hooks / 'pre-commit.d' / 'b.sh', 'echo b')
    (initialized.hooks / 'pre-commit.d' / 'a.sh').unlink()

    result = initialized.kickoff('update', str(initialized.project))

    assert result.returncode == 0, result.stderr
    staged = initialized.staged()
    assert staged['tools/git-hooks/pre-commit.d/b.sh'] == '100755'
    assert 'tools/git-hooks/pre-commit.d/a.sh' not in staged
    assert (initialized.project / '.git/hooks/pre-commit.d/b.sh').is_file()
    assert not (initialized.project / '.git/hooks/pre-commit.d/a.sh').exists()
    # Nothing is left unstaged.
    assert initialized.git(initialized.project, 'diff', '--name-only') == ''


def test_ignored_hook_scripts_get_installed(scaffold, tmp_path):
    # The installer skips ignored files, unless they are staged by the time it runs.
    excludes = tmp_path / 'excludes'
    excludes.write_bytes(b'*.sh\n')
    scaffold.git(scaffold.root, 'config', '--global', 'core.excludesFile', excludes.as_posix())
    # The scripts of the scaffold itself must not be ignored.
    scaffold.git(scaffold.root, 'config', 'core.excludesFile', os.devnull)
    installed = scaffold.project / '.git/hooks/pre-commit.d'

    result = scaffold.kickoff('init', str(scaffold.project))

    assert result.returncode == 0, result.stderr
    assert (installed / 'a.sh').is_file()

    write_script(scaffold.hooks / 'pre-commit.d' / 'b.sh', 'echo b')
    result = scaffold.kickoff('update', str(scaffold.project))

    assert result.returncode == 0, result.stderr
    assert (installed / 'b.sh').is_file()


def test_init_can_be_repeated_after_failed_staging(scaffold):
    scaffold.git(scaffold.root, 'init', '-q', str(scaffold.project))
    lock = scaffold.project / '.git/index.lock'
    lock.touch()
    assert scaffold.kickoff('init', str(scaffold.project)).returncode == 1
    assert (scaffold.project / 'tools/git-hooks/install.py').is_file()
    assert scaffold.staged() == {}
    lock.unlink()

    result = scaffold.kickoff('init', str(scaffold.project))

    assert result.returncode == 0, result.stderr
    staged = scaffold.staged()
    assert staged['.project-scaffold'] == '100644'
    assert staged['.gitignore'] == '100644'
    assert staged['tools/git-hooks/pre-commit.d/a.sh'] == '100755'
    assert scaffold.git(scaffold.project, 'status', '--short', '-uall').count('?? ') == 0


@pytest.mark.parametrize('name', [
    '.gitignore', 'tools/git-hooks/install.py', 'tools/git-hooks/own.sh', 'tools/git-hooks',
])
def test_init_refuses_to_touch_files_of_the_project(scaffold, name):
    own = scaffold.project / name
    write_script(own, 'echo own')

    result = scaffold.kickoff('init', str(scaffold.project))

    assert result.returncode == 1
    assert f'{own.name} already exists' in result.stderr
    assert own.read_bytes() == script('echo own')
    assert not (scaffold.project / '.git').exists()


def test_update_can_be_repeated_after_failed_staging(initialized):
    write_script(initialized.hooks / 'pre-commit.d' / 'b.sh', 'echo b')
    (initialized.hooks / 'pre-commit.d' / 'a.sh').unlink()
    before = initialized.staged()
    lock = initialized.project / '.git/index.lock'
    lock.touch()
    assert initialized.kickoff('update', str(initialized.project)).returncode == 1
    assert initialized.staged() == before
    lock.unlink()

    result = initialized.kickoff('update', str(initialized.project))

    assert result.returncode == 0, result.stderr
    staged = initialized.staged()
    assert staged['tools/git-hooks/pre-commit.d/b.sh'] == '100755'
    assert 'tools/git-hooks/pre-commit.d/a.sh' not in staged
    status = initialized.git(initialized.project, 'status', '--short', '-uall').splitlines()
    assert 'M  .project-scaffold' in status
    # Nothing is left unstaged.
    assert all(line[1] == ' ' for line in status)


def test_update_stages_the_stamp_even_if_nothing_changed(scaffold):
    assert scaffold.kickoff('init', str(scaffold.project)).returncode == 0
    # As if staging the stamp has failed.
    scaffold.git(scaffold.project, 'rm', '-q', '--cached', '.project-scaffold')

    result = scaffold.kickoff('update', str(scaffold.project))

    assert result.returncode == 0, result.stderr
    assert '.project-scaffold' in scaffold.staged()


def test_update_reports_that_the_hooks_were_not_installed(initialized):
    (initialized.project / '.git/hooks/pre-commit').write_bytes(script('echo mine'))
    write_script(initialized.hooks / 'pre-commit.d' / 'a.sh', 'echo new a')

    result = initialized.kickoff('update', str(initialized.project))

    assert result.returncode == 1
    assert "hooks aren't installed" in result.stderr
    updated = initialized.project / 'tools/git-hooks/pre-commit.d/a.sh'
    assert updated.read_bytes() == script('echo new a')
