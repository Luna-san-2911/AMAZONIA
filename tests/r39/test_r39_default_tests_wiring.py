import pytest
from amazonia import managed_code
from amazonia.actions import Actions
from amazonia.grant_conditions import holds
from amazonia.presentation import describe
from amazonia.project_tests_cli import set_tests
from amazonia.resume_rules import intact
from r39.test_r39_continuation import repo  # noqa: F401
ARGV = ['python', '-m', 'pytest', '-q']
def propose(home):
    return Actions(home).propose('code_task', {'project': 'repo-1', 'task_id': 'fix-1', 'objective': 'Alpha first step', 'write': True}, 'replay')
# Tests (each with monkeypatch.setenv('AMAZONIA_MODEL', 'ollama-local:fixture')):
def test_default_tests_enter_the_fingerprinted_proposal(home, repo, monkeypatch):
    set_tests(home.store, 'repo-1', ARGV)
    monkeypatch.setattr(managed_code, 'test_runtime_available', lambda store: True)
    rec = propose(home)
    assert rec['parameters']['preflight_tests'] == [ARGV] and intact(rec) and 'tests_note' not in rec
    assert 'pytest' in describe(rec)
def test_no_runtime_shows_a_note_and_adds_no_tests(home, repo, monkeypatch):
    set_tests(home.store, 'repo-1', ARGV)
    monkeypatch.setattr(managed_code, 'test_runtime_available', lambda store: False)
    rec = propose(home)
    assert 'preflight_tests' not in rec['parameters'] and 'not added' in rec['tests_note'] and rec['tests_note'] in describe(rec) and intact(rec)
def test_without_a_default_nothing_changes(home, repo, monkeypatch):
    rec = propose(home)
    assert 'preflight_tests' not in rec['parameters'] and 'tests_note' not in rec and intact(rec)
def test_code_task_with_tests_needs_the_managed_sandbox(home, monkeypatch):
    params = {'model': 'ollama-local:fixture', 'preflight_tests': [ARGV]}
    monkeypatch.delenv('AMAZONIA_TEST_SANDBOX', raising=False)
    monkeypatch.delenv('AMAZONIA_TEST_SANDBOX_SHA256', raising=False)
    assert holds(home, home.store, 'code_task', params)
    monkeypatch.setenv('AMAZONIA_TEST_SANDBOX', 'wrapper')
    assert not holds(home, home.store, 'code_task', params)
    assert holds(home, home.store, 'code_task', {'model': 'ollama-local:fixture'})
