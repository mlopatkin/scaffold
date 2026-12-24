"""
Tests of the 01-lint.sh hook: real commits in a real repository, with the hooks installed by
install.py. The hook must check what is being committed, regardless of the working copy.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HOOKS_SOURCE = Path(__file__).resolve().parent.parent
CONFIGURING_VARS = ('GIT_', 'PYTHONPATH')
NOTE = 'Only the staged content is checked, but these files have unstaged changes too:'

CLEAN = b'clean\n'
BAD = b'bad \n'


class Repo:
    def __init__(self, root, tmp_dir):
        self.root = root
        self.tmp_dir = tmp_dir
        # Keep the tests away from the configuration of the user and from a surrounding git hook.
        config = root.parent / 'gitconfig'
        config.write_bytes(b'[core]\n\tautocrlf = false\n'
                           b'[user]\n\tname = Test\n\temail = test@example.com\n')
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(CONFIGURING_VARS)}
        self.env |= {'GIT_CONFIG_GLOBAL': str(config), 'GIT_CONFIG_NOSYSTEM': '1',
                     'TMPDIR': tmp_dir.as_posix()}

    def git(self, *args):
        subprocess.run(['git', *args], cwd=self.root, env=self.env, check=True)

    def write(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    def stage(self, name, content):
        self.write(name, content)
        self.git('add', '--', name)

    def commit(self, *args, cwd='.'):
        return subprocess.run(['git', 'commit', '-q', '-m', 'test', *args], cwd=self.root / cwd,
                              env=self.env, capture_output=True, encoding='utf-8', check=False)


@pytest.fixture
def repo(tmp_path):
    tmp_dir = tmp_path / 'tmp'
    tmp_dir.mkdir()
    result = Repo(tmp_path / 'repo', tmp_dir)
    tools = result.root / 'tools'
    shutil.copytree(HOOKS_SOURCE, tools, ignore=shutil.ignore_patterns('*_test.py', '__pycache__'))
    result.git('init', '-q')
    subprocess.run([sys.executable, str(tools / 'install.py')], env=result.env, check=True)
    result.git('add', '.')
    result.git('commit', '-q', '-m', 'initial')
    yield result
    assert list(tmp_dir.iterdir()) == [], 'the hook left temporary files behind'


def assert_passed(result):
    assert result.returncode == 0, result.stdout + result.stderr


def assert_failed(result, *errors, unstaged=()):
    """Checks the reported positions of the errors, and the files listed in the note, if any."""
    assert result.returncode != 0
    # Git redirects the stdout of the hooks to stderr.
    lines = result.stderr.splitlines()
    assert [ln.split(':')[0] for ln in lines if ln.endswith(':Trailing whitespace')] == list(errors)
    assert (NOTE in lines) == bool(unstaged)
    if unstaged:
        start = lines.index(NOTE) + 1
        assert lines[start:start + len(unstaged)] == list(unstaged)
        assert lines[start + len(unstaged)].startswith('pre-commit: ')


def test_clean_commit_passes(repo):
    repo.stage('a.txt', CLEAN)

    assert_passed(repo.commit())


def test_paths_are_relative_to_the_root(repo):
    repo.stage('dir/with space/a.txt', BAD)
    repo.stage('dir/b[1].txt', BAD)

    assert_failed(repo.commit(cwd='dir'), 'dir/b[1].txt', 'dir/with space/a.txt')


def test_file_names_starting_with_dash_are_not_options(repo):
    repo.stage('--help', BAD)

    assert_failed(repo.commit(), '--help')


def test_names_missing_in_console_encoding_are_escaped(repo):
    repo.env['PYTHONIOENCODING'] = 'cp866'
    repo.stage('김치.txt', BAD)

    assert_failed(repo.commit(), '\\uae40\\uce58.txt')


def test_non_ascii_names_with_unstaged_changes_are_not_quoted(repo):
    # Makes the output of lint.py ASCII, while git always prints UTF-8.
    repo.env['PYTHONIOENCODING'] = 'cp866'
    repo.stage('김치.txt', BAD)
    repo.write('김치.txt', CLEAN)

    assert_failed(repo.commit(), '\\uae40\\uce58.txt', unstaged=['김치.txt'])


def test_non_ascii_names_in_nolint_apply(repo):
    repo.stage('.nolint', '김치.txt\n人*.txt\n'.encode())
    repo.stage('김치.txt', BAD)
    repo.stage('人.txt', BAD)

    assert_passed(repo.commit())


def test_error_fixed_only_in_the_working_copy_is_reported(repo):
    repo.stage('a.txt', BAD)
    repo.write('a.txt', CLEAN)

    assert_failed(repo.commit(), 'a.txt', unstaged=['a.txt'])


def test_error_in_a_file_deleted_from_the_working_copy_is_reported(repo):
    repo.stage('a.txt', BAD)
    (repo.root / 'a.txt').unlink()

    assert_failed(repo.commit(), 'a.txt', unstaged=['a.txt'])


def test_error_only_in_the_working_copy_is_not_reported(repo):
    repo.stage('a.txt', CLEAN)
    repo.write('a.txt', BAD)

    result = repo.commit()

    assert_passed(result)
    assert NOTE not in result.stderr


def test_unstaged_changes_of_files_out_of_the_commit_are_not_mentioned(repo):
    repo.stage('other.txt', CLEAN)
    assert_passed(repo.commit())
    repo.write('other.txt', b'changed\n')
    repo.stage('a.txt', BAD)

    assert_failed(repo.commit(), 'a.txt')


def test_committed_nolint_applies(repo):
    repo.stage('.nolint', b'a.txt\n')
    assert_passed(repo.commit())
    repo.stage('a.txt', BAD)

    assert_passed(repo.commit())


def test_nolint_staged_together_with_the_file_applies(repo):
    repo.stage('.nolint', b'a.txt\n')
    repo.stage('a.txt', BAD)

    assert_passed(repo.commit())


def test_unstaged_nolint_changes_do_not_apply(repo):
    repo.stage('.nolint', b'# nothing\n')
    assert_passed(repo.commit())
    repo.write('.nolint', b'a.txt\n')
    repo.stage('a.txt', BAD)

    assert_failed(repo.commit(), 'a.txt', unstaged=['.nolint'])


def test_untracked_nolint_does_not_apply(repo):
    repo.write('.nolint', b'a.txt\n')
    repo.stage('a.txt', BAD)

    assert_failed(repo.commit(), 'a.txt')


def test_line_endings_are_checked_as_in_a_checkout(repo):
    # The index has LF because of the attribute, but lint.py wants CRLF in *.bat.
    repo.stage('.gitattributes', b'*.bat text eol=crlf\n')
    repo.stage('a.bat', b'echo\r\n')

    assert_passed(repo.commit())


def test_partial_commit_checks_only_the_given_files(repo):
    repo.stage('a.txt', CLEAN)
    repo.stage('b.txt', CLEAN)
    assert_passed(repo.commit())
    repo.stage('a.txt', BAD)
    repo.write('b.txt', b'changed\n')

    assert_passed(repo.commit('--', 'b.txt'))
    assert_failed(repo.commit('--', 'a.txt'), 'a.txt')


def test_commits_without_files_to_check_pass(repo):
    repo.stage('a.txt', CLEAN)
    repo.stage('binary', b'\0 \n')
    assert_passed(repo.commit())
    repo.git('rm', '-q', 'a.txt')

    assert_passed(repo.commit())
    assert_passed(repo.commit('--allow-empty'))
