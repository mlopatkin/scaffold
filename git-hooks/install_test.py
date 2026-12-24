"""
Unit tests of the rules in install.py for what gets installed, replaced and removed. They work on
plain directories, without git.
"""

import os

import install
import pytest
import stamp as stamp_lib

FILES = {
    'pre-commit': 'echo main',
    'pre-commit.d/a.sh': 'echo a',
    'pre-commit.d/b.sh': 'echo b',
}


def script(body):
    return f'#!/bin/sh\n{body}\n'.encode()


def write_script(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(script(body))
    path.chmod(0o755)


@pytest.fixture
def tools(tmp_path):
    return tmp_path / 'tools'


@pytest.fixture
def hooks(tmp_path):
    result = tmp_path / 'hooks'
    result.mkdir()
    return result


def make_sources(tools, files):
    sources = {}
    for name, body in files.items():
        path = tools / name
        write_script(path, body)
        record = install.make_record(script(body), install.is_executable(path))
        sources[name] = install.Source(path, script(body), record)
    return sources


def without(files, name):
    return {k: v for k, v in files.items() if k != name}


@pytest.fixture
def stamp(tools, hooks):
    """Installs FILES and returns what got recorded."""
    install.install(hooks, make_sources(tools, FILES), {})
    return install.read_stamp(hooks)


def test_install_records_what_it_writes(tools, hooks, stamp):
    sources = make_sources(tools, FILES)

    assert stamp == {name: source.record for name, source in sources.items()}
    assert (hooks / 'pre-commit.d' / 'a.sh').read_bytes() == script('echo a')
    assert install.verify_install(hooks, sources, stamp) == []


def test_unmodified_files_can_be_updated_and_removed(tools, hooks, stamp):
    sources = make_sources(tools, without(FILES, 'pre-commit.d/b.sh')
                           | {'pre-commit.d/a.sh': 'echo new a'})

    assert install.check_install(hooks, sources, stamp) == []
    install.install(hooks, sources, stamp)

    assert (hooks / 'pre-commit.d' / 'a.sh').read_bytes() == script('echo new a')
    assert not (hooks / 'pre-commit.d' / 'b.sh').exists()
    assert sorted(install.read_stamp(hooks)) == ['pre-commit', 'pre-commit.d/a.sh']


@pytest.mark.parametrize('removed_from_source', [False, True])
def test_modified_file_is_a_conflict(tools, hooks, stamp, removed_from_source):
    write_script(hooks / 'pre-commit.d' / 'b.sh', 'echo mine')
    files = without(FILES, 'pre-commit.d/b.sh') if removed_from_source else FILES

    conflicts = install.check_install(hooks, make_sources(tools, files), stamp)

    assert conflicts == [f"{hooks / 'pre-commit.d/b.sh'} was modified after installation"]


def test_unlisted_file_in_the_way_is_a_conflict(tools, hooks, stamp):
    write_script(hooks / 'pre-commit.d' / 'c.sh', 'echo mine')
    sources = make_sources(tools, FILES | {'pre-commit.d/c.sh': 'echo c'})

    conflicts = install.check_install(hooks, sources, stamp)

    assert conflicts == [f"{hooks / 'pre-commit.d/c.sh'} already exists"]


def test_files_of_the_user_are_left_alone(tools, hooks, stamp):
    write_script(hooks / 'pre-commit.d' / 'own.sh', 'echo own')
    sources = make_sources(tools, FILES)

    assert install.check_install(hooks, sources, stamp) == []
    install.install(hooks, sources, stamp)

    assert (hooks / 'pre-commit.d' / 'own.sh').read_bytes() == script('echo own')
    assert install.verify_install(hooks, sources, stamp) == []


def test_identical_files_need_no_record(tools, hooks, stamp):
    assert install.check_install(hooks, make_sources(tools, FILES), {}) == []


def test_missing_file_is_not_a_conflict(tools, hooks, stamp):
    (hooks / 'pre-commit.d' / 'b.sh').unlink()

    assert install.check_install(hooks, make_sources(tools, FILES), stamp) == []


def test_file_in_place_of_hook_directory_is_a_conflict(tools, hooks):
    (hooks / 'pre-commit.d').write_bytes(b'')

    conflicts = install.check_install(hooks, make_sources(tools, FILES), {})

    assert conflicts == [f"{hooks / 'pre-commit.d'} already exists"]


def test_directory_in_place_of_hook_file_is_fatal(tools, hooks):
    (hooks / 'pre-commit.d' / 'b.sh').mkdir(parents=True)

    with pytest.raises(SystemExit, match='is a directory'):
        install.check_install(hooks, make_sources(tools, FILES), {})


def test_verify_reports_each_difference(tools, hooks, stamp):
    (hooks / 'pre-commit').unlink()
    write_script(hooks / 'pre-commit.d' / 'a.sh', 'echo mine')
    sources = make_sources(tools, without(FILES, 'pre-commit.d/b.sh'))

    problems = install.verify_install(hooks, sources, stamp)

    assert problems == [
        f"{hooks / 'pre-commit'} is missing",
        f"{hooks / 'pre-commit.d/a.sh'} differs from {tools / 'pre-commit.d/a.sh'}",
        f"{hooks / 'pre-commit.d/b.sh'} is left over from an earlier installation",
    ]


@pytest.mark.skipif(os.name == 'nt', reason='there is no executable bit to clear')
def test_disabled_script_is_not_silently_enabled(tools, hooks, stamp):
    (hooks / 'pre-commit.d' / 'a.sh').chmod(0o644)

    assert install.check_install(hooks, make_sources(tools, FILES), stamp) != []


@pytest.mark.parametrize('content', [
    'not json',
    '[]',
    '{}',
    '{"files": []}',
    '{"files": {"a": {}}}',
])
def test_malformed_stamp_is_rejected(hooks, content):
    (hooks / install.STAMP_NAME).write_text(content)

    with pytest.raises(ValueError, match='cannot read'):
        install.read_stamp(hooks)


@pytest.mark.parametrize('name', ['', '..', 'a/..', '../victim', 'a/../../victim', '/victim'])
def test_stamp_must_not_point_outside_of_hooks_directory(hooks, name):
    record = stamp_lib.Record('', False)
    install.write_stamp(hooks, {name: install.Source(hooks, b'', record)})

    with pytest.raises(ValueError, match='unsafe path'):
        install.read_stamp(hooks)


def test_failure_to_write_stamp_keeps_the_old_one(tools, hooks, stamp, monkeypatch):
    def fail(*args):
        raise OSError('no luck')

    monkeypatch.setattr(install.Path, 'replace', fail)

    with pytest.raises(OSError, match='no luck'):
        install.write_stamp(hooks, make_sources(tools, without(FILES, 'pre-commit')))

    assert install.read_stamp(hooks) == stamp
    assert not list(hooks.glob('*.tmp'))


def test_interrupted_write_keeps_the_old_file(tools, hooks, stamp, monkeypatch):
    def fail(*args):
        raise OSError('no luck')

    sources = make_sources(tools, FILES | {'pre-commit': 'echo new main'})
    monkeypatch.setattr(stamp_lib.shutil, 'copymode', fail)

    with pytest.raises(OSError, match='no luck'):
        install.install(hooks, sources, stamp)

    assert (hooks / 'pre-commit').read_bytes() == script('echo main')
    assert not list(hooks.rglob('*.tmp'))
