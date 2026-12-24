"""
Unit tests of kickoff.py: what `update` replaces, removes and refuses to touch. They work on plain
directories, without git.
"""

import json
from pathlib import Path

import pytest

import kickoff

TOOLS_DIR = Path('tools')
FILES = {
    'install.py': 'echo install',
    'git.py': 'not a script',
    'pre-commit.d/a.sh': 'echo a',
}


def content(body):
    return (f'#!/bin/sh\n{body}\n' if body.startswith('echo') else f'{body}\n').encode()


@pytest.fixture
def scaffold(tmp_path):
    return tmp_path / 'scaffold'


@pytest.fixture
def project(tmp_path):
    result = tmp_path / 'project'
    (result / '.git').mkdir(parents=True)
    return result.resolve()


@pytest.fixture
def target(project):
    return project / TOOLS_DIR


def make_sources(scaffold, files):
    sources = {}
    for name, body in files.items():
        path = scaffold / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content(body))
        executable = content(body).startswith(b'#!')
        path.chmod(0o755 if executable else 0o644)
        record = kickoff.make_record(content(body), executable)
        sources[name] = kickoff.Source(path, content(body), record)
    return sources


def without(files, name):
    return {k: v for k, v in files.items() if k != name}


@pytest.fixture
def records(scaffold, project, target):
    """Writes FILES into the project and returns what got recorded."""
    sources = make_sources(scaffold, FILES)
    kickoff.apply_update(target, sources, {})
    kickoff.write_stamp(project, TOOLS_DIR, sources)
    return kickoff.read_stamp(project)[1]


def test_stamp_remembers_the_tools_directory_and_the_files(scaffold, project, records):
    tools_dir, stored = kickoff.read_stamp(project)

    assert tools_dir == TOOLS_DIR
    assert stored == {n: s.record for n, s in make_sources(scaffold, FILES).items()}


def test_untouched_files_are_updated_added_and_removed(scaffold, target, records):
    sources = make_sources(scaffold, without(FILES, 'git.py')
                           | {'pre-commit.d/a.sh': 'echo new a', 'lib/new.py': 'new'})

    assert kickoff.check_update(target, sources, records) == []
    written, removed = kickoff.apply_update(target, sources, records)

    assert written == ['lib/new.py', 'pre-commit.d/a.sh']
    assert removed == ['git.py']
    assert (target / 'pre-commit.d/a.sh').read_bytes() == content('echo new a')
    assert (target / 'lib/new.py').read_bytes() == content('new')
    assert not (target / 'git.py').exists()


@pytest.mark.parametrize('new_files', [
    FILES,  # The scaffold hasn't changed the file.
    FILES | {'pre-commit.d/a.sh': 'echo new a'},
    without(FILES, 'pre-commit.d/a.sh'),
])
def test_edited_file_is_a_conflict(scaffold, target, records, new_files):
    (target / 'pre-commit.d/a.sh').write_bytes(content('echo mine'))

    conflicts = kickoff.check_update(target, make_sources(scaffold, new_files), records)

    assert conflicts == [f"{target / 'pre-commit.d/a.sh'} was modified"]


def test_deleted_file_is_a_conflict(scaffold, target, records):
    (target / 'git.py').unlink()

    conflicts = kickoff.check_update(target, make_sources(scaffold, FILES), records)

    assert conflicts == [f"{target / 'git.py'} was deleted"]


def test_change_that_the_scaffold_has_too_is_fine(scaffold, target, records):
    (target / 'pre-commit.d/a.sh').write_bytes(content('echo absorbed'))
    (target / 'git.py').unlink()
    sources = make_sources(scaffold, without(FILES, 'git.py')
                           | {'pre-commit.d/a.sh': 'echo absorbed'})

    assert kickoff.check_update(target, sources, records) == []


def test_line_endings_changed_in_the_project_are_a_conflict(scaffold, target, records):
    (target / 'git.py').write_bytes(b'not a script\r\n')

    conflicts = kickoff.check_update(target, make_sources(scaffold, FILES), records)

    assert conflicts == [f"{target / 'git.py'} was modified"]


def test_sources_get_lf_line_endings(scaffold, monkeypatch):
    class FakeGit:
        def __init__(self, root):
            pass

        def list_files(self, *dirs):
            return [Path('git-hooks/a.sh')]

    (scaffold / 'git-hooks').mkdir(parents=True)
    (scaffold / 'git-hooks/a.sh').write_bytes(b'#!/bin/sh\r\necho a\r\n')
    monkeypatch.setattr(kickoff, 'SOURCE_ROOT', scaffold)
    monkeypatch.setattr(kickoff, 'Git', FakeGit)

    source = kickoff.collect_sources()['git-hooks/a.sh']

    assert source.content == content('echo a')
    assert source.record == kickoff.make_record(content('echo a'), True)


def test_new_file_must_not_overwrite_a_file_of_the_project(scaffold, target, records):
    (target / 'own.py').write_bytes(b'own\n')
    sources = make_sources(scaffold, FILES | {'own.py': 'theirs'})

    conflicts = kickoff.check_update(target, sources, records)

    assert conflicts == [f"{target / 'own.py'} already exists"]


def test_files_of_the_project_are_left_alone(scaffold, target, records):
    (target / 'own.py').write_bytes(b'own\n')
    sources = make_sources(scaffold, FILES)

    assert kickoff.check_update(target, sources, records) == []
    kickoff.apply_update(target, sources, records)

    assert (target / 'own.py').read_bytes() == b'own\n'


def test_other_directories_of_the_project_are_left_alone(scaffold, target, records):
    (target / 'own').mkdir()
    (target / 'own/tool.py').write_bytes(b'own\n')
    sources = make_sources(scaffold, without(FILES, 'pre-commit.d/a.sh'))

    assert kickoff.check_update(target, sources, records) == []
    kickoff.apply_update(target, sources, records)

    assert (target / 'own/tool.py').read_bytes() == b'own\n'


def test_file_in_place_of_a_directory_is_a_conflict(scaffold, target, records):
    (target / 'lib').write_bytes(b'own\n')
    sources = make_sources(scaffold, FILES | {'lib/new.py': 'new'})

    conflicts = kickoff.check_update(target, sources, records)

    assert conflicts == [f"{target / 'lib'} is not a directory"]


def test_file_may_be_replaced_by_a_directory(scaffold, target, records):
    sources = make_sources(scaffold / 'new', without(FILES, 'git.py') | {'git.py/a': 'new'})

    assert kickoff.check_update(target, sources, records) == []
    kickoff.apply_update(target, sources, records)

    assert (target / 'git.py/a').read_bytes() == content('new')


@pytest.mark.parametrize('data', [
    'not json',
    '{}',
    '{"tools_dir": "tools", "files": []}',
    '{"tools_dir": 1, "files": {}}',
    '{"tools_dir": "../out", "files": {}}',
    '{"tools_dir": "tools", "files": {"../../out": {"sha256": "", "executable": false}}}',
])
def test_bad_stamp_is_rejected(project, data):
    (project / kickoff.STAMP_NAME).write_text(data)

    with pytest.raises(SystemExit):
        kickoff.read_stamp(project)


@pytest.fixture
def update(scaffold, project, records, monkeypatch):
    """Runs `update` with the given scaffold files, without git and the installer."""
    staged = []
    monkeypatch.setattr(kickoff, 'stage', lambda *args: staged.append(args[3:]))
    monkeypatch.setattr(kickoff, 'stage_stamp', lambda *args: None)
    monkeypatch.setattr(kickoff, 'run_installer', lambda *args: None)

    def run(files, *options):
        sources = make_sources(scaffold, files)
        monkeypatch.setattr(kickoff, 'collect_sources', lambda: sources)
        kickoff.main(['update', str(project), *options])
        return staged[-1]

    return run


def test_update_stages_what_changed_and_records_it(project, update):
    written, removed = update(without(FILES, 'git.py') | {'pre-commit.d/a.sh': 'echo new a'})

    assert (written, removed) == (['pre-commit.d/a.sh'], ['git.py'])
    data = json.loads((project / kickoff.STAMP_NAME).read_bytes())
    assert sorted(data['files']) == ['install.py', 'pre-commit.d/a.sh']


def test_conflict_changes_nothing_unless_forced(project, target, update):
    stamp = (project / kickoff.STAMP_NAME).read_bytes()
    (target / 'pre-commit.d/a.sh').write_bytes(content('echo mine'))
    (target / 'git.py').unlink()
    new_files = FILES | {'install.py': 'echo new install'}

    with pytest.raises(SystemExit, match='nothing was updated'):
        update(new_files)
    assert (target / 'install.py').read_bytes() == content('echo install')
    assert (project / kickoff.STAMP_NAME).read_bytes() == stamp

    update(new_files, '--force')

    assert (target / 'install.py').read_bytes() == content('echo new install')
    assert (target / 'pre-commit.d/a.sh').read_bytes() == content('echo a')
    assert (target / 'git.py').read_bytes() == content('not a script')


def test_update_needs_a_stamp(project):
    with pytest.raises(SystemExit, match="set up with 'init'"):
        kickoff.main(['update', str(project)])
