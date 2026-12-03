"""Privacy check of a range of commits, to run before ANY push to the public repository.

    python tools/privacy_check.py BASE [HEAD] [--repo PATH] [--allow GLOB]... [--max-kb N]
                                  [--require-denylist]

Scans every commit of ``BASE..HEAD`` (HEAD defaults to ``HEAD``): the lines each commit adds, the
names of the files it adds or renames to, the files it adds or changes, its message and its author
and committer, so a line added in one commit and removed in the next is still found (it stays in
the pushed history). Exit 0: clean. Exit 1: at least one hit. Exit 2: the check could not run (bad
revision, unreadable deny-list or allowlist, or no deny-list with ``--require-denylist``).

Generic line classes, built in (they hold no private word), on added lines and messages:

* ``home path``: an absolute home folder of macOS (``/Users/NAME``), Linux (``/home/NAME``),
  Windows (``C:\\Users\\NAME``) or WSL (``/mnt/c/Users/NAME``), the same folder encoded in a
  folder name (``-Users-NAME-...``, as agent and session folders spell it), and a tilde path
  (``~/NAME``, ``~NAME/``). A few placeholder names (``runner``, ``user``, ``you``, ``NAME``...)
  and the Windows shared folders are not hits; nor is a tilde path into an OS application-data
  folder (``~/Library``, ``~/.cache``, ``~/.config``, ``~/.local``, ``~/AppData``), nor
  ``~/Documents`` or ``~/Downloads`` alone or followed by a standard folder
  (:data:`STANDARD_DOC_FOLDERS`): any other folder under them may be a private one.
* ``ibis notice``: a line starting ``[Copyright]`` or ``[Disclaimer]`` that does not call itself
  synthetic: a vendor's notice, as our synthetic files carry theirs.
* ``e-mail``: an address other than a GitHub noreply one (``...noreply.github.com``),
  ``noreply@anthropic.com`` or one at a reserved example domain, in added lines and messages; and the
  author and committer address of every commit, where only GitHub noreply addresses pass (reported
  as ``author`` or ``committer``, never printing the address).
* ``private key``: a PEM private-key header.

Generic file classes, on every file a commit adds or changes, in any folder (Step C fix-wave ruling
V-I2), each cleared only by an entry of the allowlist (below) with the file's path and the sha256
of its content at that commit:

* ``binary file``: git's binary heuristic (a NUL byte in the first 8000 bytes, or a binary diff).
* ``board file``: a board, schematic or fabrication file by suffix (:data:`BOARD_SUFFIXES`, inner
  gerber layers ``.g1``..``.g99``, ``.gl2``, ``.gp1``..., an ODB++ ``matrix/matrix``) or by its
  opening (a KiCad board or schematic, a gerber format statement, an Excellon ``M48`` header, an
  IPC-2581 root element).
* ``ibis file``: an ``.ibs``, ``.pkg`` or ``.ebd`` file, or one whose first keyword (after blank
  and ``|`` comment lines) is ``[IBIS Ver]``: vendor IBIS models are not ours to publish.
* ``large file``: over ``--max-kb`` (default 256).

Allowlist: :data:`ALLOWLIST_PATH` as committed at HEAD (never the working copy): one
``SHA256  PATH`` line per synthetic file of ours (the format of ``sha256sum``; blank lines and
``#`` comments ignored). A file whose content changes no longer matches its entry and is found
again, so each new version is a new, reviewed entry.

Private deny-list: the file named by the environment variable ``COPPERNICUS_PRIVATE_DENYLIST``
(one pattern per line, kept outside every repository; blank lines and ``#`` comments ignored). A
plain line is a case-insensitive substring; a line starting ``re:`` is a case-insensitive regular
expression. A deny-list hit is reported by pattern number and place only (commit, file number,
line), never with the pattern, the matched text or a file name that contains it, so the report
repeats no private word. With the variable unset the tool says so loudly and checks only the
generic classes.

The deny-list also goes through the bytes of every binary file (as latin-1), allowlisted or not
(reported as ``PATH (content)``), and the author and committer names (reported as ``author name``
or ``committer name``).

``--allow GLOB`` (repeatable) skips the generic line classes on the paths it matches (an
:func:`fnmatch.fnmatch` glob on the repository path); it never clears a file class nor the
deny-list. Review each one with the tool's output.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Collection, List, Optional, Sequence, Set, Tuple

DENYLIST_ENV = "COPPERNICUS_PRIVATE_DENYLIST"
# The committed list of our synthetic files that the file classes would flag (path + sha256).
ALLOWLIST_PATH = "tools/privacy_allowlist.txt"
IBIS_SUFFIXES = (".ibs", ".pkg", ".ebd")
# Board, schematic and fabrication formats: KiCad, Allegro/Altium/Eagle, HyperLynx, IPC-2581, ODB++
# (single file), gerber (generic and per-layer Protel names) and drill.
BOARD_SUFFIXES = (".kicad_pcb", ".kicad_sch", ".kicad_pro", ".kicad_prl", ".kicad_dru", ".brd", ".pcbdoc",
                  ".schdoc", ".prjpcb", ".hyp", ".cvg", ".odb", ".gbr", ".ger", ".pho", ".art", ".gtl",
                  ".gbl", ".gto", ".gbo", ".gts", ".gbs", ".gtp", ".gbp", ".gko", ".gm1", ".gml", ".drl",
                  ".xln")
DEFAULT_MAX_KB = 256
# Folders a program makes under ~/Documents or ~/Downloads: they name no user and no private folder.
STANDARD_DOC_FOLDERS = {"kicad", "coppernicus", "examples"}
_SNIFF_BYTES = 8000                             # git's binary heuristic looks this far

# Folder names that stand for "your user name" in documentation, and Windows' shared profiles.
_PLACEHOLDER_USERS = {"runner", "user", "username", "name", "you", "yourname", "your-name", "me",
                      "example", "someone", "public", "default", "shared", "all users", "guest"}
_HOME_UNIX = re.compile(r"(?<![\w.~-])/(?:Users|home)/([A-Za-z0-9_][A-Za-z0-9._-]*)")
_HOME_WSL = re.compile(r"(?<![\w.~-])/mnt/[A-Za-z]/(?:[Uu]sers|home)/([A-Za-z0-9_][A-Za-z0-9._-]*)")
_HOME_WIN = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]+Users[\\/]+([A-Za-z0-9_][A-Za-z0-9._-]*)",
                       re.IGNORECASE)
# A home folder encoded in one folder name, "/" turned into "-" (agent and session folders).
_HOME_ENCODED = re.compile(r"(?:^|(?<=[/\s'\"`(=]))-(?:Users|home)-([A-Za-z0-9_][A-Za-z0-9._]*)")
# First folders of a home directory where programs keep their data: a tilde path into them names no
# user; ~/Documents and ~/Downloads name none either, but a folder under them may be private.
_APP_DATA_FOLDERS = {"library", ".cache", ".config", ".local", "appdata"}
_USER_DOC_FOLDERS = {"documents", "downloads"}
_HOME_TILDE = re.compile(r"(?<![\w.~$])~/([A-Za-z0-9_.][A-Za-z0-9._-]*)(?:/([A-Za-z0-9_.][A-Za-z0-9._-]*))?")
_HOME_TILDE_USER = re.compile(r"(?<![\w.~$/])~([A-Za-z_][A-Za-z0-9._-]*)/")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_RESERVED_DOMAINS = ("example.com", "example.net", "example.org")
_RESERVED_TLDS = ("example", "invalid", "test", "localhost")
_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----")
_IBIS_NOTICE = re.compile(r"^\s*\[(?:Copyright|Disclaimer)\]", re.IGNORECASE)
_IBIS_FIRST = re.compile(rb"^\[IBIS[ _]Ver\]", re.IGNORECASE)
_GERBER_INNER = re.compile(r"\.g(?:[1-9][0-9]?|[lp][0-9]{1,2})$")
_ODB_MATRIX = re.compile(r"(?:^|/)matrix/matrix$")
_BOARD_OPENING = re.compile(rb"\A\s*(?:\(kicad_(?:pcb|sch)\b|M48[ \t]*(?:\r?\n|\Z))")
_BOARD_ANYWHERE = re.compile(rb"(?m)^(?:%FS[LT][AI]X|\s*<IPC-2581\b)")
_ALLOW_LINE = re.compile(r"([0-9a-f]{64})\s+(\S.*)")


@dataclass(frozen=True)
class Hit:
    """One finding. ``kind``: a generic class name or ``deny-list``; ``where``: where it is
    (commit, file, line), already safe to print; ``detail``: what matched (generic classes) or
    ``pattern #N`` (deny-list)."""
    kind: str
    where: str
    detail: str


class CheckError(Exception):
    """The check could not run (exit 2)."""


# ---------------------------------------------------------------------- patterns

def load_denylist(path: Optional[str]) -> Optional[List[Tuple[int, "re.Pattern[str]"]]]:
    """The deny-list's patterns as ``(number, compiled)``, numbered from 1 in file order over
    pattern lines only; None when ``path`` is None. Raises :class:`CheckError` when it cannot be
    read or a ``re:`` line is not a valid expression (without repeating the line)."""
    if path is None:
        return None
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise CheckError(f"the deny-list file cannot be read ({type(e).__name__})") from None
    out: List[Tuple[int, "re.Pattern[str]"]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        number = len(out) + 1
        try:
            out.append((number, re.compile(line[3:] if line.startswith("re:") else re.escape(line),
                                           re.IGNORECASE)))
        except re.error:
            raise CheckError(f"deny-list pattern #{number} is not a valid regular expression") from None
    return out


def _email_ok(address: str) -> bool:
    local, _, domain = address.rpartition("@")
    domain = domain.lower()
    return ((local.lower() in ("noreply", "no-reply") and domain == "anthropic.com")
            or domain.endswith("noreply.github.com")
            or domain in _RESERVED_DOMAINS or domain.rpartition(".")[2] in _RESERVED_TLDS)


def _tilde_ok(first: str, second: Optional[str]) -> bool:
    first = first.lower()
    if first in _PLACEHOLDER_USERS or first in _APP_DATA_FOLDERS:
        return True
    return first in _USER_DOC_FOLDERS and (second is None or second.lower() in STANDARD_DOC_FOLDERS)


def generic_hits(text: str) -> List[str]:
    """The generic classes ``text`` (one added line or message line) hits, as class names."""
    out: List[str] = []
    if any(m.group(1).strip().lower() not in _PLACEHOLDER_USERS
           for rx in (_HOME_UNIX, _HOME_WSL, _HOME_WIN, _HOME_ENCODED, _HOME_TILDE_USER)
           for m in rx.finditer(text)) or any(
            not _tilde_ok(m.group(1), m.group(2)) for m in _HOME_TILDE.finditer(text)):
        out.append("home path")
    if any(not _email_ok(m.group(0)) for m in _EMAIL.finditer(text)):
        out.append("e-mail")
    if _PRIVATE_KEY.search(text):
        out.append("private key")
    if _IBIS_NOTICE.match(text) and "synthetic" not in text.lower():
        out.append("ibis notice")
    return out


def _first_keyword_line(head: bytes) -> bytes:
    """The first line of ``head`` that is neither blank nor an IBIS ``|`` comment."""
    for line in head.splitlines():
        line = line.strip()
        if line and not line.startswith(b"|"):
            return line
    return b""


def file_classes(path: str, data: bytes, max_kb: int = DEFAULT_MAX_KB,
                 binary: bool = False) -> List[Tuple[str, str]]:
    """The file classes of the content ``data`` at ``path`` as ``(class, detail)`` (module
    docstring); ``binary``: git showed the file's diff as binary."""
    head = data[:_SNIFF_BYTES]
    name = path.lower()
    out: List[Tuple[str, str]] = []
    if binary or b"\0" in head:
        out.append(("binary file", ""))
    if (name.endswith(BOARD_SUFFIXES) or _GERBER_INNER.search(name) or _ODB_MATRIX.search(name)
            or _BOARD_OPENING.match(head) or _BOARD_ANYWHERE.search(head[:2048])):
        out.append(("board file", ""))
    if name.endswith(IBIS_SUFFIXES) or _IBIS_FIRST.match(_first_keyword_line(head)):
        out.append(("ibis file", ""))
    if len(data) > max_kb * 1024:
        out.append(("large file", f"{len(data) // 1024} kB, over {max_kb} kB"))
    return out


def parse_allowlist(text: str) -> Set[Tuple[str, str]]:
    """The allowlist's entries as ``(path, sha256)``. Raises :class:`CheckError` for a line that is
    not ``SHA256  PATH`` (by line number only)."""
    out: Set[Tuple[str, str]] = set()
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = _ALLOW_LINE.fullmatch(line)
        if m is None:
            raise CheckError(f"allowlist line {number} is not 'SHA256  PATH'")
        out.add((m.group(2), m.group(1)))
    return out


def _allowed(path: str, allow: Sequence[str]) -> bool:
    return any(fnmatch.fnmatch(path, g) for g in allow)


# ---------------------------------------------------------------------- git

def _git(repo: str, *args: str) -> str:
    return _git_bytes(repo, *args).decode("utf-8", "replace")


def _git_bytes(repo: str, *args: str) -> bytes:
    done = subprocess.run(["git", "-C", repo, "-c", "core.quotepath=off", *args], capture_output=True)
    if done.returncode != 0:
        lines = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise CheckError(f"git {args[0]} failed: {lines[0] if lines else 'no message'}")
    return done.stdout


def _blob(repo: str, sha: str, path: str) -> Optional[bytes]:
    """The content of ``path`` at commit ``sha``; None when it is not a file there."""
    try:
        return _git_bytes(repo, "cat-file", "blob", f"{sha}:{path}")
    except CheckError:
        return None


def _committed_allowlist(repo: str, head: str) -> Set[Tuple[str, str]]:
    """:data:`ALLOWLIST_PATH` as committed at ``head`` (none there: empty)."""
    data = _blob(repo, head, ALLOWLIST_PATH)
    if data is None:
        return set()
    try:
        return parse_allowlist(data.decode("utf-8"))
    except UnicodeDecodeError:
        raise CheckError("the allowlist is not UTF-8 text") from None


def _unquote(path: str) -> str:
    """A path as a diff header prints it: a trailing tab (names with spaces) dropped, C-style
    quoting undone."""
    path = path.rstrip("\t")
    if len(path) >= 2 and path[0] == path[-1] == '"':
        try:
            return path[1:-1].encode("latin-1", "backslashreplace").decode("unicode_escape") \
                .encode("latin-1").decode("utf-8", "replace")
        except UnicodeError:
            return path[1:-1]
    return path


@dataclass
class _File:
    path: str
    number: int
    new: bool = False
    binary: bool = False
    renamed_to: bool = False
    deleted: bool = False


_HEADER = re.compile(r'^diff --git (?:a/.*|"a/.*") (?:b/(.*)|"b/(.*)")$')


def _commit_diff(repo: str, sha: str):
    """``(files, added)`` of one commit against its parent (a merge: what it adds beyond every
    parent): the files in diff order and ``(file, line number, text)`` of each added line."""
    text = _git(repo, "diff-tree", "-p", "-r", "-U0", "--no-color", "--no-commit-id", "--root",
                "--cc", "-M", sha)
    files: List[_File] = []
    added: List[Tuple[_File, int, str]] = []
    cur: Optional[_File] = None
    cols = 1                                    # diff columns: one per parent
    lineno = 0
    in_hunk = False
    for raw in text.split("\n"):
        if raw.startswith("diff "):
            in_hunk = False
            if raw.startswith("diff --git "):
                m = _HEADER.match(raw)
                name = (m.group(1) or _unquote('"' + (m.group(2) or "") + '"')) if m else raw
            else:                               # diff --cc PATH / diff --combined PATH
                name = _unquote(raw.split(" ", 2)[2])
            cur = _File(name, len(files) + 1)
            files.append(cur)
        elif cur is None:
            continue
        elif raw.startswith("@@"):
            in_hunk = True
            cols = len(raw) - len(raw.lstrip("@")) - 1
            m = re.search(r"\+(\d+)", raw)
            lineno = int(m.group(1)) - 1 if m else 0
        elif in_hunk:
            marks = raw[:cols]
            if len(marks) == cols and set(marks) <= set(" +-") and "-" not in marks:
                lineno += 1                     # a line of the result
                if set(marks) == {"+"}:
                    added.append((cur, lineno, raw[cols:]))
        elif raw.startswith("new file mode"):
            cur.new = True
        elif raw.startswith("deleted file mode"):
            cur.deleted = True
        elif raw.startswith("rename to "):
            cur.path = _unquote(raw[len("rename to "):])
            cur.renamed_to = True
        elif raw.startswith(("Binary files", "GIT binary patch")):
            cur.binary = True
        elif raw.startswith("--- ") and raw[4:] == "/dev/null":
            cur.new = True
    return files, added


def _commit_message(repo: str, sha: str) -> str:
    return _git(repo, "show", "-s", "--format=%B", sha)


# ---------------------------------------------------------------------- the check

def check(repo: str, base: str, head: str = "HEAD", denylist: Optional[Sequence] = None,
          allow: Sequence[str] = (), max_kb: int = DEFAULT_MAX_KB,
          allowlist: Optional[Collection[Tuple[str, str]]] = None) -> List[Hit]:
    """Every hit in the commits of ``base..head`` of the repository ``repo``. ``denylist``:
    :func:`load_denylist`'s patterns (None or empty: generic classes only). ``allowlist``: the
    ``(path, sha256)`` entries that clear the file classes (None: :data:`ALLOWLIST_PATH` as committed
    at ``head``)."""
    deny = list(denylist or [])
    if base.startswith("-") or head.startswith("-"):
        raise CheckError("a revision cannot start with '-'")
    shas = _git(repo, "rev-list", "--reverse", f"{base}..{head}").split()
    listed = _committed_allowlist(repo, head) if allowlist is None else set(allowlist)
    hits: List[Hit] = []

    def deny_hits(text: str) -> List[int]:
        return [n for n, rx in deny if rx.search(text)]

    for sha in shas:
        short = sha[:7]
        message = _commit_message(repo, sha)
        for i, line in enumerate(message.splitlines(), 1):
            where = f"{short} message line {i}"
            hits += [Hit(k, where, "") for k in generic_hits(line)]
            hits += [Hit("deny-list", where, f"pattern #{n}") for n in deny_hits(line)]
        who = _git(repo, "show", "-s", "--format=%ae%n%ce%n%an%n%cn", sha).split("\n")
        for role, address, name in zip(("author", "committer"), who[:2], who[2:4]):
            address = address.strip()
            if not address.lower().endswith("@users.noreply.github.com") and not address.lower() \
                    .endswith(".noreply.github.com"):
                hits.append(Hit("e-mail", f"{short} {role}", role))
            hits += [Hit("deny-list", f"{short} {role}", f"pattern #{n}") for n in deny_hits(address)]
            hits += [Hit("deny-list", f"{short} {role} name", f"pattern #{n}") for n in deny_hits(name)]
        files, added = _commit_diff(repo, sha)

        def name_of(f: _File) -> str:
            return f"file #{f.number}" if deny_hits(f.path) else f.path

        for f in files:
            where = f"{short} {name_of(f)}"
            if f.new or f.renamed_to:
                hits += [Hit("deny-list", f"{short} file #{f.number} (name)", f"pattern #{n}")
                         for n in deny_hits(f.path)]
            data = None if f.deleted else _blob(repo, sha, f.path)
            if data is None:
                continue
            classes = file_classes(f.path, data, max_kb, f.binary)
            if classes and (f.path, hashlib.sha256(data).hexdigest()) not in listed:
                hits += [Hit(k, where, detail) for k, detail in classes]
            if any(k == "binary file" for k, _ in classes):
                hits += [Hit("deny-list", f"{where} (content)", f"pattern #{n}")
                         for n in deny_hits(data.decode("latin-1"))]
        for f, lineno, text in added:
            where = f"{short} {name_of(f)}:{lineno}"
            if not _allowed(f.path, allow):
                hits += [Hit(k, where, "") for k in generic_hits(text)]
            hits += [Hit("deny-list", where, f"pattern #{n}") for n in deny_hits(text)]
    return hits


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="privacy_check", description="Privacy check of BASE..HEAD "
                                 "before a push to the public repository.")
    ap.add_argument("base", help="the revision the push starts from (e.g. origin/main)")
    ap.add_argument("head", nargs="?", default="HEAD", help="the last commit to push (default HEAD)")
    ap.add_argument("--repo", default=".", help="the repository (default: the current folder)")
    ap.add_argument("--allow", action="append", default=[], metavar="GLOB",
                    help="skip the generic line classes on paths matching this glob (repeatable; never "
                         "a file class: those need the committed allowlist)")
    ap.add_argument("--max-kb", type=int, default=DEFAULT_MAX_KB,
                    help=f"largest file not in the allowlist, in kB (default {DEFAULT_MAX_KB})")
    ap.add_argument("--require-denylist", action="store_true",
                    help=f"exit 2 when {DENYLIST_ENV} is unset or holds no pattern")
    args = ap.parse_args(argv)
    try:
        path = os.environ.get(DENYLIST_ENV) or None
        deny = load_denylist(path)
        if not deny:
            note = (f"{DENYLIST_ENV} is not set" if path is None
                    else "the deny-list holds no pattern")
            print("!" * 72, file=sys.stderr)
            print(f"!! PRIVATE DENY-LIST NOT APPLIED: {note}.", file=sys.stderr)
            print("!! Only the generic classes are checked: board, vendor and company names are NOT.",
                  file=sys.stderr)
            print("!" * 72, file=sys.stderr)
            if args.require_denylist:
                raise CheckError("no deny-list and --require-denylist was given")
        hits = check(args.repo, args.base, args.head, deny, args.allow, args.max_kb)
    except CheckError as e:
        print(f"privacy_check: cannot check: {e}", file=sys.stderr)
        return 2
    for h in hits:
        print(f"HIT {h.kind}: {h.where}" + (f" ({h.detail})" if h.detail else ""))
    count = len(deny or [])
    print(f"privacy_check: {len(hits)} hit(s); {count} deny-list pattern(s) applied", file=sys.stderr)
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
