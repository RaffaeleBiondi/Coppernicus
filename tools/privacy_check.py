"""Privacy check of a range of commits, to run before ANY push to the public repository.

    python tools/privacy_check.py BASE [HEAD] [--repo PATH] [--allow GLOB]... [--max-kb N]
                                  [--require-denylist]

Scans every commit of ``BASE..HEAD`` (HEAD defaults to ``HEAD``): the lines each commit adds, the
names of the files it adds or renames to, and its message, so a line added in one commit and
removed in the next is still found (it stays in the pushed history). Exit 0: clean. Exit 1: at
least one hit. Exit 2: the check could not run (bad revision, unreadable deny-list, or no
deny-list with ``--require-denylist``).

Generic classes, built in (they hold no private word):

* ``home path``: an absolute home folder of macOS (``/Users/NAME``), Linux (``/home/NAME``) or
  Windows (``C:\\Users\\NAME``), and a tilde path (``~/NAME``). A few placeholder names
  (``runner``, ``user``, ``you``, ``NAME``...) and the Windows shared folders are not hits; nor
  is a tilde path into an OS-standard folder (``~/Library``, ``~/Documents``, ``~/Downloads``,
  ``~/.cache``, ``~/.config``, ``~/.local``), which names no user.
* ``ibis file``: a new ``.ibs``, ``.pkg`` or ``.ebd`` file outside the synthetic folders
  (:data:`SYNTHETIC_DIRS`) and the ``--allow`` globs: vendor IBIS models are not ours to publish.
* ``ibis notice``: a line starting ``[Copyright]`` or ``[Disclaimer]`` that does not call itself
  synthetic: a vendor's notice, as our synthetic files carry theirs.
* ``e-mail``: an address other than a ``noreply`` one or one of the reserved example domains,
  in added lines and messages; and the author and committer address of every commit, where only
  GitHub noreply addresses (``...@users.noreply.github.com``) pass (reported as ``author`` or
  ``committer``, never printing the address).
* ``private key``: a PEM private-key header.
* ``data file``: a binary file, or one over ``--max-kb`` (default 256), added or changed under
  ``tests/data``: test data are small and generated.

Private deny-list: the file named by the environment variable ``COPPERNICUS_PRIVATE_DENYLIST``
(one pattern per line, kept outside every repository; blank lines and ``#`` comments ignored). A
plain line is a case-insensitive substring; a line starting ``re:`` is a case-insensitive regular
expression. A deny-list hit is reported by pattern number and place only (commit, file number,
line), never with the pattern, the matched text or a file name that contains it, so the report
repeats no private word. With the variable unset the tool says so loudly and checks only the
generic classes.

``--allow GLOB`` (repeatable) skips the generic classes on the paths it matches (an
:func:`fnmatch.fnmatch` glob on the repository path); review each one with the tool's output.
"""

from __future__ import annotations

import argparse
import fnmatch
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

DENYLIST_ENV = "COPPERNICUS_PRIVATE_DENYLIST"
# Synthetic IBIS files and the reference models that write them live here (our own data).
SYNTHETIC_DIRS = ("tests/data/ibis/", "tests/si_refs/", "examples/")
IBIS_SUFFIXES = (".ibs", ".pkg", ".ebd")
DATA_DIR = "tests/data/"
DEFAULT_MAX_KB = 256

# Folder names that stand for "your user name" in documentation, and Windows' shared profiles.
_PLACEHOLDER_USERS = {"runner", "user", "username", "name", "you", "yourname", "your-name", "me",
                      "example", "someone", "public", "default", "shared", "all users", "guest"}
_HOME_UNIX = re.compile(r"(?<![\w.~-])/(?:Users|home)/([A-Za-z0-9_][A-Za-z0-9._-]*)")
_HOME_WIN = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]+Users[\\/]+([A-Za-z0-9_][A-Za-z0-9._-]*)",
                       re.IGNORECASE)
# First folders of a home directory that every OS makes: a tilde path into them names no user.
_OS_HOME_FOLDERS = {"library", "documents", "downloads", ".cache", ".config", ".local", "appdata"}
_HOME_TILDE = re.compile(r"(?<![\w.~$])~/([A-Za-z0-9_.][A-Za-z0-9._-]*)")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_RESERVED_DOMAINS = ("example.com", "example.net", "example.org")
_RESERVED_TLDS = ("example", "invalid", "test", "localhost")
_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----")
_IBIS_NOTICE = re.compile(r"^\s*\[(?:Copyright|Disclaimer)\]", re.IGNORECASE)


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
    return (local.lower() in ("noreply", "no-reply") or domain.endswith("noreply.github.com")
            or domain in _RESERVED_DOMAINS or domain.rpartition(".")[2] in _RESERVED_TLDS)


def generic_hits(text: str) -> List[str]:
    """The generic classes ``text`` (one added line or message line) hits, as class names."""
    out: List[str] = []
    if any(m.group(1).strip().lower() not in _PLACEHOLDER_USERS
           for rx in (_HOME_UNIX, _HOME_WIN) for m in rx.finditer(text)) or any(
            m.group(1).lower() not in _PLACEHOLDER_USERS | _OS_HOME_FOLDERS
            for m in _HOME_TILDE.finditer(text)):
        out.append("home path")
    if any(not _email_ok(m.group(0)) for m in _EMAIL.finditer(text)):
        out.append("e-mail")
    if _PRIVATE_KEY.search(text):
        out.append("private key")
    if _IBIS_NOTICE.match(text) and "synthetic" not in text.lower():
        out.append("ibis notice")
    return out


def _is_vendor_ibis_name(path: str) -> bool:
    """A new file with an IBIS suffix outside the synthetic folders."""
    return path.lower().endswith(IBIS_SUFFIXES) and not path.startswith(SYNTHETIC_DIRS)


def _allowed(path: str, allow: Sequence[str]) -> bool:
    return any(fnmatch.fnmatch(path, g) for g in allow)


# ---------------------------------------------------------------------- git

def _git(repo: str, *args: str) -> str:
    done = subprocess.run(["git", "-C", repo, "-c", "core.quotepath=off", *args],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    if done.returncode != 0:
        lines = done.stderr.strip().splitlines()
        raise CheckError(f"git {args[0]} failed: {lines[0] if lines else 'no message'}")
    return done.stdout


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
          allow: Sequence[str] = (), max_kb: int = DEFAULT_MAX_KB) -> List[Hit]:
    """Every hit in the commits of ``base..head`` of the repository ``repo``. ``denylist``:
    :func:`load_denylist`'s patterns (None or empty: generic classes only)."""
    deny = list(denylist or [])
    if base.startswith("-") or head.startswith("-"):
        raise CheckError("a revision cannot start with '-'")
    shas = _git(repo, "rev-list", "--reverse", f"{base}..{head}").split()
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
        who = _git(repo, "show", "-s", "--format=%ae%n%ce", sha).split("\n")
        for role, address in zip(("author", "committer"), who):
            address = address.strip()
            if not address.lower().endswith("@users.noreply.github.com") and not address.lower() \
                    .endswith(".noreply.github.com"):
                hits.append(Hit("e-mail", f"{short} {role}", role))
            hits += [Hit("deny-list", f"{short} {role}", f"pattern #{n}") for n in deny_hits(address)]
        files, added = _commit_diff(repo, sha)

        def name_of(f: _File) -> str:
            return f"file #{f.number}" if deny_hits(f.path) else f.path

        for f in files:
            where = f"{short} {name_of(f)}"
            allowed = _allowed(f.path, allow)
            if (f.new or f.renamed_to) and not allowed and _is_vendor_ibis_name(f.path):
                hits.append(Hit("ibis file", where, ""))
            if f.new or f.renamed_to:
                hits += [Hit("deny-list", f"{short} file #{f.number} (name)", f"pattern #{n}")
                         for n in deny_hits(f.path)]
            if f.path.startswith(DATA_DIR) and not allowed:
                if f.binary:
                    hits.append(Hit("data file", where, "binary"))
                else:
                    size = _blob_size(repo, sha, f.path)
                    if size is not None and size > max_kb * 1024:
                        hits.append(Hit("data file", where, f"{size // 1024} kB, over {max_kb} kB"))
        for f, lineno, text in added:
            where = f"{short} {name_of(f)}:{lineno}"
            if not _allowed(f.path, allow):
                hits += [Hit(k, where, "") for k in generic_hits(text)]
            hits += [Hit("deny-list", where, f"pattern #{n}") for n in deny_hits(text)]
    return hits


def _blob_size(repo: str, sha: str, path: str) -> Optional[int]:
    try:
        return int(_git(repo, "cat-file", "-s", f"{sha}:{path}").strip())
    except (CheckError, ValueError):
        return None


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="privacy_check", description="Privacy check of BASE..HEAD "
                                 "before a push to the public repository.")
    ap.add_argument("base", help="the revision the push starts from (e.g. origin/main)")
    ap.add_argument("head", nargs="?", default="HEAD", help="the last commit to push (default HEAD)")
    ap.add_argument("--repo", default=".", help="the repository (default: the current folder)")
    ap.add_argument("--allow", action="append", default=[], metavar="GLOB",
                    help="skip the generic classes on paths matching this glob (repeatable)")
    ap.add_argument("--max-kb", type=int, default=DEFAULT_MAX_KB,
                    help=f"largest file under tests/data, in kB (default {DEFAULT_MAX_KB})")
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
