"""tools/privacy_check.py: the privacy check of a range of commits before a public push (Task 6.0).

Gates: on a temporary git repository with planted hits each generic class is found (in an added
line, in a file name, in a commit message and in a commit whose line a later commit removed); a
clean repository exits 0; a deny-list hit is reported by pattern number and place, never with the
word, and a deny-list or revision that cannot be used is exit 2, not a pass. The file classes
(binary, board, IBIS, large) are found anywhere and cleared only by the committed allowlist's path
and sha256 (Step C fix-wave ruling V-I2).

Every planted string here is invented and built from pieces at run time, so this file itself
holds no home path, address, key header or notice for the tool to find in the pushed diff (a
test checks that the tool and this file are clean).
"""

import hashlib
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "privacy_check.py"
_spec = importlib.util.spec_from_file_location("privacy_check", SCRIPT)
pc = importlib.util.module_from_spec(_spec)
sys.modules["privacy_check"] = pc
_spec.loader.exec_module(pc)

# Invented pieces, joined at run time.
USERS = "/" + "Users" + "/" + "zorblax" + "/Projects"
HOME = "/" + "home" + "/" + "quuxine" + "/work"
WIN = "C:" + "\\" + "Users" + "\\" + "wibblet" + "\\Documents"
TILDE = "~" + "/" + "secretfolder"
MAIL = "jane" + "." + "doe" + "@" + "acme-widgets" + ".org"
KEY = "-----BEGIN " + "RSA PRIVATE" + " KEY-----"
NOTICE = "[Copy" + "right]  (c) Acme Widgets Ltd, all rights reserved"
DISCLAIMER = "[Disc" + "laimer] Acme Widgets makes no warranty"
DENY_WORD = "frobnicatorium"


AUTHOR = "1234+tester" + "@" + "users.noreply.github.com"
IBIS_HEAD = "|" + " an invented model\n|\n" + "[IBIS " + "Ver]   5.0\n[File Name]  s.ibs\n"


def sha(content) -> str:
    return hashlib.sha256(content if isinstance(content, bytes) else content.encode("utf-8")).hexdigest()


def git(repo: Path, *args: str, author: str = "", name: str = "") -> str:
    env = {**os.environ, "GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": AUTHOR,
           "GIT_COMMITTER_NAME": "T", "GIT_COMMITTER_EMAIL": AUTHOR}
    if author:
        env.update(GIT_AUTHOR_EMAIL=author, GIT_COMMITTER_EMAIL=author)
    if name:
        env.update(GIT_AUTHOR_NAME=name, GIT_COMMITTER_NAME=name)
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, env=env,
                          check=True)
    return done.stdout.strip()


def commit(repo: Path, files: dict, message: str = "add files", remove=()) -> str:
    for rel, content in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
    for rel in remove:
        (repo / rel).unlink()
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", message)
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "r"
    r.mkdir()
    git(r, "init", "-q", "-b", "main")
    commit(r, {"README.md": "hello\n"}, "base")
    git(r, "tag", "base")
    return r


def kinds(hits):
    return sorted({h.kind for h in hits})


def run_cli(repo: Path, *args: str, env=None):
    full = {k: v for k, v in os.environ.items() if k != pc.DENYLIST_ENV}
    full.update(env or {})
    return subprocess.run([sys.executable, str(SCRIPT), "base", "--repo", str(repo), *args],
                          capture_output=True, text=True, env=full)


# ---------------------------------------------------------------------- generic classes

@pytest.mark.parametrize("text", [f"path = '{USERS}'", f"see {HOME}/x", f"dir {WIN}", f"cd {TILDE}",
                                  "C:/" + "Users" + "/wibblet/x",
                                  # review V-M2: the encoded form of agent folders, WSL, ~NAME/, and a
                                  # private folder under an OS-standard one
                                  "in /private/tmp/agent-1/-" + "Users" + "-zorblax-Desktop-x",
                                  "see .agent/projects/-" + "home" + "-quuxine-work",
                                  "at /mnt/c/" + "Users" + "/zorblax/x", "cd ~" + "zorblax" + "/x",
                                  "in ~" + "/Documents/snarfle-notes/x", "~" + "/Downloads/acme-files/x"])
def test_a_home_path_is_found(repo, text):
    commit(repo, {"a.txt": f"x\n{text}\n"})
    hits = pc.check(str(repo), "base")
    assert kinds(hits) == ["home path"] and hits[0].where.endswith("a.txt:2")


@pytest.mark.parametrize("text", ["see ~/Library/Caches and ~/.cache/x", "~/Documents/KiCad/9.0/x",
                                  "~/.config/app", "/" + "Users" + "/<name>/x", "/" + "home" + "/runner/work",
                                  "C:" + "\\" + "Users" + "\\Public", "/" + "Users" + "/you/x",
                                  "see ~ and ~/ alone", "a/b/c", "/usr/local/bin", "save to ~/Documents",
                                  "a x-home-run-y here", "about ~5/10", "/mnt/c/" + "Users" + "/Public",
                                  "~" + "user/x", "/-" + "Users" + "-NAME-x",
                                  # Task 3.5: the default IBIS library the docs name
                                  "the library is ~/Documents/Coppernicus/IBIS/<sha256>/fpga.ibs"])
def test_placeholders_and_system_paths_are_not_hits(repo, text):
    commit(repo, {"a.txt": text + "\n"})
    assert pc.check(str(repo), "base") == []


def test_a_tilde_path_to_another_folder_is_still_found(repo):
    commit(repo, {"a.txt": "~" + "/Desktop/acme-files/x\n"})
    assert kinds(pc.check(str(repo), "base")) == ["home path"]


def test_author_and_committer_addresses_pass_only_when_github_noreply(repo):
    assert pc.check(str(repo), "base") == []
    (repo / "a.txt").write_text("x\n")
    git(repo, "add", "-A")
    env_commit = subprocess.run(
        ["git", "-C", str(repo), "commit", "-q", "-m", "m"], capture_output=True, text=True,
        env={**os.environ, "GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": MAIL,
             "GIT_COMMITTER_NAME": "T", "GIT_COMMITTER_EMAIL": "x" + "@" + "corp-mail.test.org"})
    assert env_commit.returncode == 0
    hits = pc.check(str(repo), "base")
    assert sorted(h.detail for h in hits) == ["author", "committer"] and kinds(hits) == ["e-mail"]
    assert "acme" not in repr(hits) and "corp-mail" not in repr(hits)


def test_a_denylist_word_in_an_author_address_is_found_by_number(repo, tmp_path):
    deny = pc.load_denylist(_denylist(tmp_path, DENY_WORD))
    commit(repo, {"a.txt": "x\n"})
    git(repo, "commit", "-q", "--amend", "--no-edit", "--reset-author",
        author="p@" + DENY_WORD + ".org")
    hits = pc.check(str(repo), "base", denylist=deny)
    assert any(h.kind == "deny-list" and "author" in h.where for h in hits) and DENY_WORD not in repr(hits)


def where(hits):
    return sorted(h.where.split(" ", 1)[1] for h in hits)


def test_an_ibis_file_is_found_anywhere_by_name_or_content(repo):
    """Ruling V-I2: an IBIS file is found by its suffix or by its first keyword ([IBIS Ver], after
    comment lines), in any folder, the synthetic ones too; IBIS lines after other text are not one."""
    commit(repo, {"models/vendor.ibs": "x\n", "tools/part.PKG": "x\n", "docs/e.ebd": "x\n",
                  "tests/data/ibis/s.ibs": "x\n", "models/renamed.txt": IBIS_HEAD,
                  "src/p.py": "def f():\n    return 1\n" + IBIS_HEAD})
    hits = pc.check(str(repo), "base")
    assert kinds(hits) == ["ibis file"]
    assert where(hits) == ["docs/e.ebd", "models/renamed.txt", "models/vendor.ibs", "tests/data/ibis/s.ibs",
                           "tools/part.PKG"]


def test_synthetic_files_pass_only_by_path_and_sha256_in_the_committed_allowlist(repo):
    """Ruling V-I2: the synthetic folders exempt nothing by name; the allowlist committed at the head
    (tools/privacy_allowlist.txt, "sha256  path" lines) clears a file whose path and content match an
    entry. A changed file no longer matches: found again. ``allowlist=`` replaces the committed one."""
    files = {"tests/data/ibis/s.ibs": "[Disc" + "laimer] Synthetic data\n", "tests/si_refs/s.pkg": "x\n",
             "examples/si/s.ibs": "y\n"}
    commit(repo, files)
    assert kinds(pc.check(str(repo), "base")) == ["ibis file"] and len(pc.check(str(repo), "base")) == 3
    listed = "".join(f"{sha(c)}  {p}\n" for p, c in files.items())
    commit(repo, {pc.ALLOWLIST_PATH: "# our synthetic files\n\n" + listed}, "allowlist")
    assert pc.check(str(repo), "base") == []
    assert len(pc.check(str(repo), "base", allowlist=())) == 3
    commit(repo, {"examples/si/s.ibs": "changed\n"}, "change")
    hits = pc.check(str(repo), "base")
    assert kinds(hits) == ["ibis file"] and where(hits) == ["examples/si/s.ibs"]
    moved = {("elsewhere/s.ibs", sha("changed\n"))}
    assert len(pc.check(str(repo), "base", allowlist=moved)) == 4


def test_a_malformed_allowlist_is_exit_2(repo):
    commit(repo, {pc.ALLOWLIST_PATH: "not a sha256 and a path\n"})
    with pytest.raises(pc.CheckError, match="allowlist line 1"):
        pc.check(str(repo), "base")
    assert run_cli(repo).returncode == 2


def test_an_allow_glob_skips_the_line_classes_never_a_file_class(repo):
    """Ruling V-I2: --allow skips the line classes on a reviewed path; a file class needs the
    allowlist."""
    commit(repo, {"fixtures/kept.ibs": "x\n", "fixtures/notes.txt": f"{USERS}\n"})
    assert kinds(pc.check(str(repo), "base")) == ["home path", "ibis file"]
    assert kinds(pc.check(str(repo), "base", allow=["fixtures/*"])) == ["ibis file"]


def test_a_board_file_is_found_by_name_or_content(repo):
    """Ruling V-I2: board and fabrication files (KiCad, gerber and drill, Allegro/Altium, HyperLynx,
    IPC-2581, ODB++) by suffix or by their opening (a KiCad board or schematic, a gerber format
    statement, an Excellon header, an IPC-2581 root element), in any folder."""
    by_name = ["b/x.kicad_pcb", "b/x.kicad_sch", "b/x.kicad_pro", "fab/x.gbr", "fab/x.GTL", "fab/x.g2",
               "fab/x.drl", "alt/x.brd", "alt/x.PcbDoc", "ipc/x.cvg", "odb/x/matrix/matrix", "hl/x.hyp"]
    by_content = {"b/renamed.txt": "(kicad_pcb (version 20240108)\n",
                  "fab/renamed.txt": "G04 an invented header*\n%FSLAX46Y46*%\n",
                  "fab/drill.txt": "M48\n;an invented drill file\n",
                  "ipc/renamed.xml": '<?xml version="1.0"?>\n<IPC-2581 revision="C">\n'}
    clean = {"src/k.py": "SEXPR = '(kicad_pcb'\n", "docs/g.md": "# gerber\nuse %FSLA here\n"}
    commit(repo, {**{n: "x\n" for n in by_name}, **by_content, **clean})
    hits = pc.check(str(repo), "base")
    assert kinds(hits) == ["board file"] and where(hits) == sorted(by_name + list(by_content))


def test_a_binary_or_large_file_is_found_anywhere(repo):
    """Ruling V-I2: a binary file in any folder, and a file over --max-kb (default 256) in any folder."""
    commit(repo, {"tests/data/blob.bin": b"\x00\x01\x02" * 100,
                  "tests/data/big.txt": "0123456789\n" * 30000, "tests/data/small.txt": "fine\n",
                  "other/blob.bin": b"\x00" * 10, "docs/render.png": b"\x89PNG\r\n\x1a\n\x00" + b"x" * 20,
                  "docs/big.md": "word\n" * 60000})
    hits = pc.check(str(repo), "base")
    assert sorted((h.kind, h.where.split(" ", 1)[1]) for h in hits) == [
        ("binary file", "docs/render.png"), ("binary file", "other/blob.bin"),
        ("binary file", "tests/data/blob.bin"), ("large file", "docs/big.md"),
        ("large file", "tests/data/big.txt")]
    assert kinds(pc.check(str(repo), "base", max_kb=1024)) == ["binary file"]


def test_the_denylist_searches_the_bytes_of_a_binary_file_even_an_allowlisted_one(repo, tmp_path):
    """Review V-I2: a binary blob's bytes (as latin-1) go through the deny-list; the allowlist clears
    the file classes only. Reported by number, never with the word."""
    deny = pc.load_denylist(_denylist(tmp_path, DENY_WORD))
    blob = b"\x00\x01 " + DENY_WORD.encode() + b" \x02"
    commit(repo, {"docs/r.png": blob, pc.ALLOWLIST_PATH: f"{sha(blob)}  docs/r.png\n"})
    hits = pc.check(str(repo), "base", denylist=deny)
    assert [(h.kind, h.detail) for h in hits] == [("deny-list", "pattern #1")]
    assert hits[0].where.endswith("docs/r.png (content)") and DENY_WORD not in repr(hits)


def test_a_denylist_word_in_an_author_or_committer_name_is_found_by_role(repo, tmp_path):
    """Review V-M1: the author and committer names go through the deny-list too (the role printed,
    never the name)."""
    deny = pc.load_denylist(_denylist(tmp_path, DENY_WORD))
    commit(repo, {"a.txt": "x\n"})
    git(repo, "commit", "-q", "--amend", "--no-edit", "--reset-author", name="Jo " + DENY_WORD)
    hits = pc.check(str(repo), "base", denylist=deny)
    assert where(hits) == ["author name", "committer name"] and {h.detail for h in hits} == {"pattern #1"}
    assert DENY_WORD not in repr(hits)


def test_an_ibis_copyright_or_disclaimer_notice_is_found_unless_synthetic(repo):
    commit(repo, {"a.txt": f"{NOTICE}\n{DISCLAIMER}\n[Disc" + "laimer] Synthetic data for tests\n"})
    hits = pc.check(str(repo), "base")
    assert kinds(hits) == ["ibis notice"] and [h.where.rsplit(":", 1)[1] for h in hits] == ["1", "2"]


def test_a_keyword_inside_code_is_not_a_notice(repo):
    commit(repo, {"p.py": 'KEYS = ("[Copy' + 'right]", "[Disc' + 'laimer]")\n'})
    assert pc.check(str(repo), "base") == []


def test_an_email_is_found_except_noreply_and_reserved_domains(repo):
    """Review V-M2: a noreply address passes only at GitHub's noreply domain, anthropic.com or a
    reserved domain."""
    commit(repo, {"a.txt": f"{MAIL}\nnoreply" + "@" + "acme-widgets.org\n"})
    assert kinds(pc.check(str(repo), "base")) == ["e-mail"] and len(pc.check(str(repo), "base")) == 2
    ok = ("noreply@anthropic.com", "12345+someone@users.noreply.github.com", "a@example.com",
          "b@host.example", "pkg@1.2.3", "@types/node", "x@y")
    commit(repo, {"b.txt": "\n".join(ok) + "\n"})
    assert len(pc.check(str(repo), "base")) == 2


def test_a_private_key_header_is_found(repo):
    commit(repo, {"k.txt": f"{KEY}\nabc\n"})
    assert kinds(pc.check(str(repo), "base")) == ["private key"]


# ---------------------------------------------------------------------- the whole range

def test_a_hit_in_a_commit_message_is_found(repo):
    commit(repo, {"a.txt": "ok\n"}, f"fix\n\nworked in {USERS}\nCo-Authored-By: A <noreply@anthropic.com>")
    hits = pc.check(str(repo), "base")
    assert kinds(hits) == ["home path"] and "message line 3" in hits[0].where


def test_a_line_added_then_removed_inside_the_range_is_still_found(repo):
    commit(repo, {"a.txt": f"{USERS}\n"}, "oops")
    commit(repo, {"a.txt": "clean\n"}, "fixed")
    assert (repo / "a.txt").read_text() == "clean\n"            # the tree is clean...
    assert kinds(pc.check(str(repo), "base")) == ["home path"]  # ...the history is not


def test_only_the_commits_after_base_are_checked(repo):
    commit(repo, {"a.txt": f"{USERS}\n"}, "old")
    git(repo, "tag", "pushed")
    commit(repo, {"b.txt": "clean\n"}, "new")
    assert pc.check(str(repo), "pushed") == []
    assert kinds(pc.check(str(repo), "base")) == ["home path"]


def test_a_merge_is_checked_by_what_it_adds_and_a_side_branch_commit_by_its_own_diff(repo):
    git(repo, "checkout", "-q", "-b", "side")
    commit(repo, {"s.txt": f"{HOME}\n"}, "side work")
    git(repo, "checkout", "-q", "main")
    commit(repo, {"m.txt": "main\n"}, "main work")
    git(repo, "merge", "-q", "--no-ff", "-m", "merge side", "side")
    hits = pc.check(str(repo), "base")
    assert kinds(hits) == ["home path"] and len(hits) == 1      # once, not again at the merge


def test_a_renamed_file_counts_as_new(repo):
    commit(repo, {"models/a.txt": "same content here\nmore\nlines\n"})
    git(repo, "tag", "pushed")
    git(repo, "mv", "models/a.txt", "models/a.ibs")
    git(repo, "commit", "-q", "-m", "rename")
    assert kinds(pc.check(str(repo), "pushed")) == ["ibis file"]


def test_a_file_name_with_a_space_and_a_removal_are_handled(repo):
    commit(repo, {"my file.txt": f"{USERS}\n", "gone.txt": "x\n"}, remove=())
    commit(repo, {}, "drop", remove=["gone.txt"])
    hits = pc.check(str(repo), "base")
    assert kinds(hits) == ["home path"] and hits[0].where.endswith("my file.txt:1")


def test_a_clean_repository_has_no_hits(repo):
    commit(repo, {"src/m.py": "def f():\n    return 1\n", "docs/a.md": "# t\n"}, "clean work")
    assert pc.check(str(repo), "base") == []


def test_line_numbers_follow_the_new_file(repo):
    commit(repo, {"a.txt": "1\n2\n3\n"})
    commit(repo, {"a.txt": f"1\n2\n3\n4\n{USERS}\n"}, "more")
    hits = pc.check(str(repo), "base")
    assert [h.where.rsplit(":", 1)[1] for h in hits] == ["5"]


# ---------------------------------------------------------------------- the private deny-list

def _denylist(tmp_path, text) -> str:
    path = tmp_path / "deny.txt"
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_the_denylist_numbers_its_patterns_from_one_skipping_comments(tmp_path):
    deny = pc.load_denylist(_denylist(tmp_path, f"# private\n\nalpha\nre:be+ta\n  {DENY_WORD}  \n"))
    assert [n for n, _ in deny] == [1, 2, 3]
    assert deny[0][1].search("an ALPHA word") and deny[1][1].search("BEEETA") and deny[2][1].search(DENY_WORD)
    assert pc.load_denylist(None) is None


def test_a_denylist_hit_is_reported_by_number_and_place_without_the_word(repo, tmp_path):
    deny = pc.load_denylist(_denylist(tmp_path, f"nothing-here\n{DENY_WORD}\n"))
    commit(repo, {"ok.txt": "fine\n", "notes.txt": f"line one\nthe {DENY_WORD} board\n"},
           f"work on the {DENY_WORD}")
    hits = pc.check(str(repo), "base", denylist=deny)
    assert {h.kind for h in hits} == {"deny-list"} and {h.detail for h in hits} == {"pattern #2"}
    assert {h.where.split(" ", 1)[1] for h in hits} == {"message line 1", "notes.txt:2"}
    assert DENY_WORD not in repr(hits)


def test_a_denylist_word_in_a_new_file_name_is_found_and_the_name_is_not_printed(repo, tmp_path):
    deny = pc.load_denylist(_denylist(tmp_path, DENY_WORD))
    commit(repo, {f"data/{DENY_WORD}_board.txt": f"{DENY_WORD}\n"})
    hits = pc.check(str(repo), "base", denylist=deny)
    assert len(hits) == 2 and DENY_WORD not in repr(hits)
    assert any("(name)" in h.where for h in hits) and any(h.where.endswith(":1") for h in hits)


def test_the_cli_exit_codes_and_output(repo, tmp_path):
    clean = run_cli(repo)
    assert clean.returncode == 0 and "NOT APPLIED" in clean.stderr      # loud when the env is unset
    commit(repo, {"a.txt": f"{USERS}\n{DENY_WORD}\n"})
    deny = _denylist(tmp_path, f"{DENY_WORD}\n")
    done = run_cli(repo, env={pc.DENYLIST_ENV: deny})
    assert done.returncode == 1 and "NOT APPLIED" not in done.stderr
    assert "HIT home path:" in done.stdout and "HIT deny-list:" in done.stdout
    assert "pattern #1" in done.stdout and DENY_WORD not in done.stdout + done.stderr
    assert "2 hit(s); 1 deny-list pattern(s) applied" in done.stderr


def test_a_clean_range_with_a_denylist_exits_zero(repo, tmp_path):
    commit(repo, {"a.txt": "nothing private\n"})
    done = run_cli(repo, env={pc.DENYLIST_ENV: _denylist(tmp_path, f"{DENY_WORD}\n")})
    assert done.returncode == 0 and "NOT APPLIED" not in done.stderr and done.stdout == ""


def test_a_denylist_that_cannot_be_used_is_exit_2_never_a_pass(repo, tmp_path):
    missing = run_cli(repo, env={pc.DENYLIST_ENV: str(tmp_path / "nope.txt")})
    assert missing.returncode == 2 and "cannot be read" in missing.stderr
    bad = run_cli(repo, env={pc.DENYLIST_ENV: _denylist(tmp_path, f"re:({DENY_WORD}\n")})
    assert bad.returncode == 2 and "pattern #1" in bad.stderr and DENY_WORD not in bad.stderr
    empty = run_cli(repo, "--require-denylist", env={pc.DENYLIST_ENV: _denylist(tmp_path, "# none\n")})
    assert empty.returncode == 2 and "NOT APPLIED" in empty.stderr
    unset = run_cli(repo, "--require-denylist")
    assert unset.returncode == 2


def test_a_bad_revision_is_exit_2(repo):
    done = subprocess.run([sys.executable, str(SCRIPT), "no-such-rev", "--repo", str(repo)],
                          capture_output=True, text=True)
    assert done.returncode == 2 and "cannot check" in done.stderr


# ---------------------------------------------------------------------- the tool holds nothing private

def test_the_tool_and_its_test_are_clean_by_their_own_check(repo):
    """What would be pushed: the two files as added lines. A pattern spelled in either would be a
    hit on itself."""
    commit(repo, {"tools/privacy_check.py": SCRIPT.read_text(encoding="utf-8"),
                  "tests/test_privacy_check.py": Path(__file__).read_text(encoding="utf-8")},
           "add the privacy check")
    assert pc.check(str(repo), "base") == []
