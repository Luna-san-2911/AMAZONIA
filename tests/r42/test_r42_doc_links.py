"""Every relative link and #anchor in the kept documents resolves to a file and a heading."""
import re
from pathlib import Path
from urllib.parse import unquote

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOCS = sorted([ROOT / "README.md", ROOT / "AGENTS.md", *(ROOT / "docs").glob("*.md")])
LINK = re.compile(r"\[[^\]\n]*\]\(([^)\s]+)\)")
SOURCE = re.compile(r"""\b(?:src|href)=["']([^"']+)["']""")


def _slug(heading):
    """GitHub's heading anchor: lowercase, punctuation dropped, spaces become hyphens."""
    text = re.sub(r"[`*_~]", "", heading.strip()).lower()
    return re.sub(r"\s", "-", re.sub(r"[^\w\s-]", "", text))


def _anchors(path):
    anchors, seen, fence = set(), {}, False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.lstrip().startswith("```"):
            fence = not fence
        match = None if fence else re.match(r"#{1,6}\s+(.*?)\s*#*\s*$", line)
        if match:
            slug = _slug(match.group(1))
            count = seen.get(slug, 0)
            anchors.add(slug if count == 0 else f"{slug}-{count}")
            seen[slug] = count + 1
    return anchors


def _links(path):
    text = path.read_text(encoding="utf-8")
    text = re.sub(r"```.*?```", "", text, flags=re.S)  # code samples are not links
    return LINK.findall(text) + SOURCE.findall(text)


def _name(path):
    return str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else path.name


def _broken(doc):
    problems = []
    for target in _links(doc):
        if re.match(r"[a-z][a-z0-9+.-]*:", target) or target.startswith("<"):
            continue  # external URLs and mailto
        file_part, _, anchor = unquote(target).partition("#")
        dest = (doc.parent / file_part).resolve() if file_part else doc
        if not dest.exists():
            problems.append(f"{_name(doc)}: {target} (no such file)")
            continue
        if anchor and dest.suffix == ".md" and anchor not in _anchors(dest):
            problems.append(f"{_name(doc)}: {target} (no such heading)")
    return problems


@pytest.mark.parametrize("doc", DOCS, ids=lambda p: str(p.relative_to(ROOT)))
def test_every_relative_link_and_anchor_resolves(doc):
    assert _broken(doc) == []


def test_the_checker_finds_links_and_headings():
    deployment = ROOT / "docs" / "DEPLOYMENT.md"
    assert "site-acceptance-checklist" in _anchors(deployment)
    assert "known-limits-for-t3-and-long-runs" in _anchors(deployment)
    assert "upgrade-from-r37-home-chats" in _anchors(deployment)
    assert "docs/assets/architecture.svg" in _links(ROOT / "README.md")


def test_a_broken_anchor_and_a_missing_file_are_reported(tmp_path):
    doc = tmp_path / "doc.md"
    other = tmp_path / "other.md"
    other.write_text("# Present heading\n", encoding="utf-8")
    doc.write_text("[ok](other.md#present-heading) [bad](other.md#absent) [gone](missing.md)\n", encoding="utf-8")
    problems = _broken(doc)
    assert any("absent" in p for p in problems) and any("missing.md" in p for p in problems)
    assert not any("present-heading" in p for p in problems)
