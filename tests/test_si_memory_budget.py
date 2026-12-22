"""The memory an SI extraction may take (engine/si/memory_budget.py): what each system says is available, the
three quarters of the machine, the stand-in, and the admission that uses them. Mocked figures: no test
depends on the machine it runs on."""

import builtins
import io
import subprocess
import sys

import pytest

from coppernicus.engine.si import memory_budget as M

GB = 2 ** 30
VM_STAT = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                              65536.
Pages active:                           500000.
Pages inactive:                         327680.
Pages speculative:                       65536.
Pages throttled:                             0.
Pages wired down:                       190000.
Pages purgeable:                         17026.
"Translation faults":               3576010248.
"""                                             # free 1 GiB, inactive 5 GiB, speculative 1 GiB


@pytest.fixture(autouse=True)
def one_memory_reading():
    """Not here (tests/conftest.py's): the reading itself is tested."""


def _vm_stat(monkeypatch, out):
    """macOS, whose vm_stat prints ``out`` (an exception: it raises it)."""
    def run(cmd, **kw):
        assert cmd == ["/usr/bin/vm_stat"] and kw["timeout"]
        if isinstance(out, Exception):
            raise out
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(M.subprocess, "run", run)


def test_macos_counts_free_speculative_and_inactive_pages(monkeypatch):
    _vm_stat(monkeypatch, VM_STAT)
    assert M.available_memory() == 7 * GB                       # purgeable not added: already in the queues
    _vm_stat(monkeypatch, VM_STAT.replace("16384", "4096"))
    assert M.available_memory() == 7 * GB // 4


@pytest.mark.parametrize("out", [FileNotFoundError("vm_stat"), subprocess.TimeoutExpired("vm_stat", 5),
                                 subprocess.CalledProcessError(1, "vm_stat"), "", "Pages free: 12.\n",
                                 VM_STAT.replace("Pages inactive", "Pages idle")])
def test_macos_without_a_usable_vm_stat_takes_half_the_machine(monkeypatch, out):
    _vm_stat(monkeypatch, out)
    monkeypatch.setattr(M, "machine_memory", lambda: 24 * GB)
    assert M.available_memory() is None
    b = M.memory_budget()
    assert (b.total_bytes, b.limited_by) == (12 * GB, "stand-in")
    assert "half of this machine's memory: what is available could not be read" in b.text


def test_linux_reads_mem_available(monkeypatch):
    real = builtins.open
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(builtins, "open", lambda f, *a, **k: io.StringIO(
        "MemTotal:       33554432 kB\nMemFree:         1048576 kB\nMemAvailable:    9437184 kB\n")
        if f == "/proc/meminfo" else real(f, *a, **k))
    assert M.available_memory() == 9 * GB


def test_windows_reads_the_available_physical_memory(monkeypatch):
    import ctypes
    import types

    def status(ref):
        ref._obj.ullTotalPhys, ref._obj.ullAvailPhys = 32 * GB, 6 * GB
        return 1
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(
        kernel32=types.SimpleNamespace(GlobalMemoryStatusEx=status)), raising=False)
    assert M.available_memory() == 6 * GB and M.machine_memory() == 32 * GB
    b = M.memory_budget()
    assert (b.total_bytes, b.solves_bytes, b.limited_by) == (6 * GB, 4 * GB, "available")


@pytest.mark.parametrize("machine,available,total,limited_by", [
    (24, 23, 18, "share"), (24, 18, 18, "share"), (24, 10, 10, "available"), (24, 1, 1, "available"),
    (24, None, 12, "stand-in"), (None, 10, 10, "available"), (None, None, None, ""),
])
def test_three_quarters_of_the_machine_never_above_what_is_available(monkeypatch, machine, available, total,
                                                                     limited_by):
    gb = lambda x: None if x is None else x * GB                                    # noqa: E731
    monkeypatch.setattr(M, "machine_memory", lambda: gb(machine))
    monkeypatch.setattr(M, "available_memory", lambda: gb(available))
    b = M.memory_budget()
    assert (b.total_bytes, b.limited_by) == (gb(total), limited_by)
    assert b.solves_bytes == (None if total is None else max(total - 2, 0) * GB)
    if limited_by == "share":
        assert b.text == ("memory budget 18 GB (75% of this machine's 24 GB), "
                          "2 GB of it for the main process")
    elif limited_by == "available":
        assert b.text.startswith(f"memory budget {total} GB (what is available now")
        assert ("less than 75% of this machine's 24 GB" in b.text) == (machine is not None)
    elif not limited_by:
        assert "could not be read" in b.text


def test_this_machine_has_a_budget():
    """The real reading, on whichever system the tests run."""
    b = M.memory_budget()
    assert b.machine_bytes and b.available_bytes and b.limited_by in ("share", "available")
    assert 0 < b.total_bytes <= M.MEMORY_SHARE * b.machine_bytes and b.total_bytes <= b.available_bytes
