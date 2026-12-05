"""Every relative link in the documentation resolves (SI Task 6.3 gate): the README, the CHANGELOG,
every Markdown page under docs/ and every skill. A link is a Markdown link or image, or an HTML
``<a href>`` / ``<img src>``; a link with a scheme (https:, mailto:) is not checked. The target file
must exist (percent-escapes decoded, relative to the page); a ``#fragment`` into a Markdown page must
name one of its headings, slugged as GitHub does (lower case, punctuation other than ``-`` and ``_``
dropped, spaces to ``-``, a repeated heading ``-1``, ``-2``...). Code fences, inline code and HTML
comments are not links."""

import re
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]

LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)"
                  r"|<img\b[^>]*\bsrc=\"([^\"]+)\"|<a\b[^>]*\bhref=\"([^\"]+)\"")
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")


def _pages():
    return [ROOT / "README.md", ROOT / "CHANGELOG.md", *sorted((ROOT / "docs").rglob("*.md")),
            *sorted((ROOT / "skills").rglob("*.md"))]


def _text(path: Path, inline_code: bool) -> str:
    """The page without HTML comments and code fences; without inline code unless ``inline_code``."""
    text = re.sub(r"<!--.*?-->", "", path.read_text(encoding="utf-8"), flags=re.S)
    out, fence = [], False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fence = not fence
            out.append("")
            continue
        out.append("" if fence else (line if inline_code else re.sub(r"`[^`]*`", "", line)))
    return "\n".join(out)


def _slug(heading: str) -> str:
    heading = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading).replace("`", "")
    return re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")


def _anchors(path: Path) -> set:
    seen, out = {}, set()
    for line in _text(path, inline_code=True).splitlines():
        m = HEADING.match(line)
        if m:
            base = _slug(m.group(2))
            n = seen.get(base, 0)
            seen[base] = n + 1
            out.add(base if n == 0 else f"{base}-{n}")
    return out


def _links(path: Path):
    for m in LINK.finditer(_text(path, inline_code=False)):
        url = next(g for g in m.groups() if g)
        if not (re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", url) or url.startswith("//")):
            yield url


def _broken(path: Path):
    for url in _links(path):
        target_part, _, fragment = url.partition("#")
        target = path if not target_part else path.parent / unquote(target_part)
        if not target.exists():
            yield url, "no such file"
        elif fragment and target.suffix == ".md" and fragment not in _anchors(target):
            yield url, "no such heading"


def test_every_relative_link_in_the_docs_resolves():
    broken = [(str(p.relative_to(ROOT)), url, why) for p in _pages() for url, why in _broken(p)]
    assert broken == []


def test_the_si_and_pdn_skills_link_each_other():
    pdn = ROOT / "skills" / "analyzing-pdn-with-coppernicus" / "SKILL.md"
    si = ROOT / "skills" / "analyzing-si-with-coppernicus" / "SKILL.md"
    assert "../analyzing-si-with-coppernicus/SKILL.md" in list(_links(pdn))
    assert "../analyzing-pdn-with-coppernicus/SKILL.md" in list(_links(si))


def test_the_checker_finds_links_and_catches_a_broken_one(tmp_path):
    """The check can fail: a missing file and a missing heading are found, a good link is not."""
    (tmp_path / "b.md").write_text("# A heading: here\n\n## Repeat\n\n## Repeat\n", encoding="utf-8")
    page = tmp_path / "a.md"
    page.write_text("[ok](b.md#a-heading-here) [ok2](b.md#repeat-1) [gone](c.md) [bad](b.md#nope)\n"
                    "`[code](c.md)` <!-- [comment](c.md) -->\n```\n[fence](c.md)\n```\n"
                    "[web](https://example.com/x.md)\n", encoding="utf-8")
    assert sorted(_broken(page)) == [("b.md#nope", "no such heading"), ("c.md", "no such file")]
    assert sum(1 for p in _pages() for _ in _links(p)) > 300
