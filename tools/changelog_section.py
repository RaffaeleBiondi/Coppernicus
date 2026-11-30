"""Print one version's section of CHANGELOG.md: the release notes of that version.

    python tools/changelog_section.py <version> [CHANGELOG.md]

The section starts after the line ``## <version> (`` and ends before the next ``## `` line (or at
the end of the file). Stdout is the body without the heading line, trimmed of blank lines at both
ends. Exits 1 with a message on stderr when the section is missing or empty.
"""

import sys
from pathlib import Path

DEFAULT = Path(__file__).resolve().parents[1] / "CHANGELOG.md"


def section(text: str, version: str) -> str | None:
    """The body of ``## <version> (...)``, or None when the heading is absent."""
    lines = text.splitlines()
    start = f"## {version} ("
    for i, line in enumerate(lines):
        if line.startswith(start):
            body = []
            for nxt in lines[i + 1:]:
                if nxt.startswith("## "):
                    break
                body.append(nxt)
            return "\n".join(body).strip("\n").strip()
    return None


def main(argv: list[str]) -> int:
    if len(argv) not in (2, 3):
        print(__doc__, file=sys.stderr)
        return 2
    version, path = argv[1], Path(argv[2]) if len(argv) == 3 else DEFAULT
    body = section(path.read_text(encoding="utf-8"), version)
    if body is None:
        print(f"{path.name} has no section '## {version} (' : add it before releasing",
              file=sys.stderr)
        return 1
    if not body:
        print(f"{path.name}: the section for {version} is empty", file=sys.stderr)
        return 1
    sys.stdout.reconfigure(encoding="utf-8")
    print(body)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
