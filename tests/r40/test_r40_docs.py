"""the documentation matches the code: every command, flag and env var they name exists in the code.

The docs are the operator's only guide, so a renamed flag or a variable the code never reads must
fail here. Commands are taken from the docs' code spans and fenced blocks that start with `amazonia`.
"""
import contextlib
import io
import re
import shlex
import sys
from pathlib import Path

import pytest

from amazonia import cli, env_file

ROOT = Path(__file__).resolve().parents[2]
DOCS = [ROOT / "README.md", ROOT / "docs" / "DEPLOYMENT.md", ROOT / "docs" / "R40.md",
        ROOT / "docs" / "ARCHITECTURE.md"]
R40_SECTIONS = {  # only the text currently documented is checked in the older shared files
    "README.md": ("## New in R40", "## What needs your approval"),
    "docs/DEPLOYMENT.md": ("## T3 Code, ACP and long runs (R40)", "## Development and GitHub review"),
    "docs/ARCHITECTURE.md": ("## Events, surfaces and long work (R40)", "## Runtime module boundaries"),
}


def _text(path):
    text = path.read_text(encoding="utf-8")
    key = str(path.relative_to(ROOT))
    if key in R40_SECTIONS:
        start, end = R40_SECTIONS[key]
        text = text[text.index(start):text.index(end)]
    return text


def _commands():
    """Every `amazonia...` command in code spans and fenced blocks of the documented text."""
    found = set()
    for path in DOCS:
        text = _text(path)
        spans = re.findall(r"`([^`\n]+)`", text) + [
            line for block in re.findall(r"```(?:sh|text)?\n(.*?)```", text, re.S) for line in block.splitlines()]
        for span in spans:
            span = span.split("   #")[0].strip()
            if span.startswith("amazonia ") and "|" not in span:
                found.add((path.name, span))
    return sorted(found)


def _argv(span):
    """Argument vector for a documented command, with placeholders replaced by plain values."""
    span = re.sub(r"\[[^\]]*\]", "", span)  # optional parts such as [--continue N]
    span = re.sub(r"(--(?:max-steps|max-hours|slices|hours)) <[^>]*>", r"\1 3", span)
    span = re.sub(r"<[^>]*>", "x", span)
    span = span.replace("--class ...", "--class read").replace("...", "").replace("--session S", "--session s")
    span = re.sub(r"\b[NH]\b", "3", span)
    return shlex.split(span)[1:]


def _parse(monkeypatch, argv):
    monkeypatch.setattr(sys, "argv", ["amazonia", *argv])
    with contextlib.redirect_stderr(io.StringIO()):
        return cli.parse()


def _help(monkeypatch, name):
    out = io.StringIO()
    monkeypatch.setattr(sys, "argv", ["amazonia", name, "--help"])
    with contextlib.redirect_stdout(out), pytest.raises(SystemExit):
        cli.parse()
    return out.getvalue()


def test_the_docs_name_the_new_commands():
    spans = [s for _, s in _commands()]
    for needle in ("amazonia acp", "amazonia run", "amazonia approve", "amazonia autonomy continue",
                   "amazonia covered-route declare"):
        assert any(s.startswith(needle) for s in spans), needle


@pytest.mark.parametrize("source,span", _commands())
def test_every_documented_command_parses(monkeypatch, source, span):
    argv = _argv(span)
    if len(argv) < 2:
        pytest.skip("a bare command name in prose")
    try:
        _parse(monkeypatch, argv)
    except SystemExit as exc:  # argparse already printed the reason
        pytest.fail(f"{source}: `{span}` does not parse (exit {exc.code})")


def test_documented_flags_exist_in_the_parser(monkeypatch):
    flags = {"acp": ["--env-file", "--state", "--model"],
             "run": ["--session", "--events", "--continue", "--hours", "--model"],
             "approve": ["--list", "--session"],
             "autonomy": ["--slices", "--hours", "--all-sessions", "--revoke", "--class"],
             "covered-route": ["--max-steps", "--max-hours"]}
    for name, names in flags.items():
        text = _help(monkeypatch, name)
        for flag in names:
            assert flag in text, (name, flag)


def test_every_env_var_the_docs_name_is_read_by_the_code():
    sources = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "src" / "amazonia").glob("*.py"))
    names = set()
    for path in DOCS:
        names |= set(re.findall(r"\bAMAZONIA_[A-Z0-9_]+\b", _text(path)))
    names -= {"AMAZONIA_BYOK_"}  # the pattern AMAZONIA_BYOK_<NAME>_API_KEY, checked below
    assert {"AMAZONIA_LITERATURE_EMAIL", "AMAZONIA_S2_API_KEY", "AMAZONIA_NCBI_API_KEY"} <= names
    for name in sorted(names):
        assert name in sources, f"{name} is documented but the code never reads it"


def test_the_documented_env_file_names_are_the_accepted_ones():
    text = _text(ROOT / "docs" / "DEPLOYMENT.md")
    for name in ("AMAZONIA_MODEL", "AMAZONIA_LITERATURE_EMAIL", "AMAZONIA_S2_API_KEY",
                 "AMAZONIA_NCBI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OLLAMA_API_KEY"):
        assert env_file.allowed(name) and name in text, name
    assert env_file.allowed("AMAZONIA_BYOK_X_API_KEY") and "AMAZONIA_BYOK_<NAME>_API_KEY" in text
    assert not env_file.allowed("AWS_SECRET_ACCESS_KEY")


def test_the_covered_route_example_follows_slices_times_the_slice_steps():
    from amazonia.continuation_view import STEPS_PER_SLICE
    text = _text(ROOT / "README.md") + _text(ROOT / "docs" / "DEPLOYMENT.md")
    assert 6 * STEPS_PER_SLICE == 180 and "--max-steps 180" in text and "--slices 6" in text


def test_exit_codes_scripts_and_links_in_the_docs_are_real():
    from amazonia import headless
    assert (headless.DONE, headless.FAILED, headless.BUDGET, headless.WAITING) == (0, 1, 3, 4)
    assert "0 done, 1 error, 3 slice budget spent" in _text(ROOT / "docs" / "DEPLOYMENT.md")
    assert (ROOT / "scripts" / "r40_reliability.py").exists()
    for path in DOCS:
        for target in re.findall(r"\]\(([A-Za-z0-9_./-]+\.md)(?:#[^)]*)?\)", path.read_text(encoding="utf-8")):
            assert (path.parent / target).exists() or (ROOT / target).exists(), (path.name, target)
    assert "DEPLOYMENT.md#t3-code-acp-and-long-runs-r40" in _text(ROOT / "docs" / "R40.md")
    assert "## T3 Code, ACP and long runs (R40)" in (ROOT / "docs" / "DEPLOYMENT.md").read_text(encoding="utf-8")


def test_no_credential_looks_real_in_the_docs():
    for path in DOCS:
        assert not re.search(r"(sk-[A-Za-z0-9]{16,}|AKIA[0-9A-Z]{12,})", _text(path)), path
