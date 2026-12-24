"""
Unit tests of the handling of the list of ignored files (.nolint) in lint.py.
"""

import lint
import pytest

FILES = ['a.txt', 'b.md', 'sub/a.txt', 'sub/deep/c.txt']


@pytest.fixture(autouse=True)
def current_dir(tmp_path, monkeypatch):
    """Relative file names are resolved against the current directory."""
    monkeypatch.chdir(tmp_path)
    return tmp_path


def write_list(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode())
    return str(path)


@pytest.mark.parametrize(('filename', 'masks', 'expected'), [
    ('a.txt', [], False),
    ('a.txt', ['a.txt'], True),
    ('sub/a.txt', ['a.txt'], False),
    ('sub/a.txt', ['sub/a.txt'], True),
    ('sub/a.txt', ['sub/*'], True),
    # "*" matches across directories.
    ('sub/deep/c.txt', ['*.txt'], True),
    ('b.md', ['*.txt'], False),
    ('b.md', ['*.txt', 'b.md'], True),
])
def test_is_ignored(current_dir, filename, masks, expected):
    assert lint.is_ignored(filename, str(current_dir), masks) == expected


def test_is_ignored_matches_relative_to_base_dir(current_dir):
    assert lint.is_ignored('sub/a.txt', str(current_dir / 'sub'), ['a.txt'])


def test_is_ignored_accepts_absolute_file_name(current_dir):
    assert lint.is_ignored(str(current_dir / 'a.txt'), str(current_dir), ['a.txt'])


def test_is_ignored_never_ignores_files_outside_base_dir(current_dir):
    assert not lint.is_ignored('a.txt', str(current_dir / 'sub'), ['*'])


def test_missing_list_ignores_nothing(current_dir):
    assert lint.filter_ignored_files(str(current_dir / '.nolint'), FILES) == FILES


def test_comments_and_blank_lines_are_skipped(current_dir):
    ignore_list = write_list(current_dir / '.nolint', '# a.txt\n\n  b.md  \n')

    assert lint.filter_ignored_files(ignore_list, FILES) == ['a.txt', 'sub/a.txt', 'sub/deep/c.txt']


def test_patterns_are_relative_to_list_dir(current_dir):
    ignore_list = write_list(current_dir / 'sub' / '.nolint', 'a.txt\n')

    assert lint.filter_ignored_files(ignore_list, FILES) == ['a.txt', 'b.md', 'sub/deep/c.txt']


@pytest.mark.parametrize('pattern', [
    '..', '../a.txt', 'sub/../a.txt', './a.txt', 'sub//a.txt', 'sub/'
])
def test_not_normalized_pattern_is_an_error(current_dir, pattern):
    ignore_list = write_list(current_dir / '.nolint', pattern + '\n')

    with pytest.raises(SystemExit) as error:
        lint.filter_ignored_files(ignore_list, FILES)

    assert error.value.code == f'{ignore_list}: not a normalized relative path: {pattern}'
