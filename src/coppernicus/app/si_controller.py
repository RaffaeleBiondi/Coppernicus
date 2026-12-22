"""The SI pages' runs and results (0.6.x Task 2.1, spec A1, D10): one :class:`SiController` per window
(``window.si``) owns the service :class:`~coppernicus.service.session.Session` (the board the window
opened is adopted into it), a temporary results folder (removed on close), the one
:class:`~coppernicus.app.si_worker.SiWorker` running at a time, and each channel's latest result
(:class:`SiHeldResult`).

A run solves a copy of the window's project as it is at the start (in memory: never saved for it; the
same functions as the command line, so the same numbers), at an extraction level (:data:`LEVELS`, the
values of the documents' ``extraction_mode.mode``; :func:`level_flags` maps one to the service's flags).
The level travels in a :class:`SiRunSettings`, so a later setting joins it without changing the calls.
Every level is explicit (0.6.x Task 3.2's target in the app): "target" passes the accuracy target
(:data:`TARGET_PCT`) as the command line's ``--target 5`` does, and the other levels run as chosen even when
the project sets ``si.options.target_pct`` (Full asks for the full level as ``--full`` does: the service's
``FULL_LEVEL_PCT``). A project that sets the key, when it
opens, preselects the target for its runs (:meth:`SiController.level_reason` says why), without changing the
level kept in the app's settings.

Results (Review Focus 3): each channel's result carries the :func:`fingerprint` of its inputs taken from
that copy. It is stale when the fingerprint of the window's project now (at the level now chosen)
differs, when the board was changed since (opened, reloaded, another project: :meth:`SiController.board_stale`
tells this cause apart, as the board map is then no longer the result's), or when the IBIS library changed
after a result that said a model file was not in it: an edit made while a run is in flight therefore shows
its result stale, never current. Each board change also starts a new ``generation``: a run started before it
is cancelled, and whatever it still reports is dropped.

Verdicts for the badges (:meth:`SiController.verdicts`) come from the documents as they are; a super
quick result is "not judged" at most, never PASS or FAIL (D16, Global Constraint 2). The navigator's badges
take the worst over every channel of the project (:meth:`SiController.overall`), as the command line's
verdict covers every channel.
"""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
import tempfile
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Union

from PySide6.QtCore import QObject, Signal

from coppernicus.app import settings as app_settings
from coppernicus.app.si_worker import SiWorker
from coppernicus.app.verdict import BADGE_WORDS, worst
from coppernicus.project import TARGET_CHOICES_PCT, Project, _si_out
from coppernicus.service.session import Session
from coppernicus.service.si import FULL_LEVEL_PCT, SiHeld

LEVELS = ("super_quick", "quick", "full", "target")
FIRST_LEVEL = "quick"           # chosen the first time (plan Task 2.3, owner question Q2); then the last kept
LEVEL_SETTING = "si/level"      # the app's settings: the last level chosen
TARGET_PCT = TARGET_CHOICES_PCT[0]      # the accuracy target of the "target" level (5 %: the only one built)
JOB_SIGNAL = {"extract": "extraction_changed", "solve": "solve_changed", "sweep": "sweep_changed"}
NOT_IN_LIBRARY = "si_ibis_not_in_library"      # coppernicus.service.errors' code of a model not imported


def level_flags(level: str) -> Dict[str, Any]:
    """The service's flags of an extraction level (:data:`LEVELS`): ``quick``, ``super_quick`` and
    ``target_pct`` (:data:`TARGET_PCT` at the "target" level, as ``--target 5``; the service's
    ``FULL_LEVEL_PCT`` at "full", as ``--full``, so a project that sets ``si.options.target_pct`` runs the
    full level as chosen; else None)."""
    if level not in LEVELS:
        raise ValueError(f"unknown extraction level {level!r} (the levels: {', '.join(LEVELS)})")
    return {"quick": level == "quick", "super_quick": level == "super_quick",
            "target_pct": TARGET_PCT if level == "target" else FULL_LEVEL_PCT if level == "full" else None}


@dataclass(frozen=True)
class SiRunSettings:
    """How a run extracts: the extraction ``level`` (the accuracy target is the "target" level). One object,
    so that a later choice joins it here, in :meth:`service_kwargs` and :meth:`key`, without changing the
    controller's calls."""
    level: str = FIRST_LEVEL

    def __post_init__(self):
        level_flags(self.level)                      # refused when unknown

    def service_kwargs(self) -> Dict[str, Any]:
        return level_flags(self.level)

    def key(self) -> str:
        """What the fingerprint takes of these settings (the target's value with the target)."""
        return f"target {TARGET_PCT:g}" if self.level == "target" else self.level

    def run_project(self, project: Project) -> Project:
        """``project`` (the run's own copy) as this level runs it: unchanged. Every level asks the service
        for itself (:func:`level_flags`: Full as ``--full``, quick and super quick by their flags), so the
        project's ``si.options.target_pct`` is kept and the run is the command line's."""
        return project


def run_settings(level: Union[str, SiRunSettings, None], default: SiRunSettings) -> SiRunSettings:
    if level is None:
        return default
    return level if isinstance(level, SiRunSettings) else SiRunSettings(str(level))


def board_stamp(project: Project) -> str:
    """The board file's path, modification time and size ("" when it cannot be read)."""
    try:
        p = project.board_path().expanduser().resolve()
        st = p.stat()
    except OSError:
        return ""
    return f"{p.as_posix()}|{st.st_mtime_ns}|{st.st_size}"


def fingerprint(project: Project, channel: str, level: Union[str, SiRunSettings]) -> str:
    """The hash of what a channel's result depends on: its ``si: channels:`` entry, ``si.options``,
    ``si.materials``, ``si.models``, ``si.stackup_variants`` (a sweep's), PI's ``settings.copper_temp_c``
    (the copper's temperature when ``si.options`` sets none), the level (the run settings' key) and the
    board file's stamp."""
    si = _si_out(project.si)
    entry = next((c for c in si.get("channels", []) if c.get("name") == channel), None)
    key = level.key() if isinstance(level, SiRunSettings) else str(level)
    data = {"channel": entry, "options": si.get("options"), "materials": si.get("materials"),
            "models": si.get("models"), "stackup_variants": si.get("stackup_variants"),
            "copper_temp_c": project.settings.copper_temp_c, "level": key, "board": board_stamp(project)}
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode("utf-8")).hexdigest()


@dataclass
class SiRunWaves:
    """One run's waveforms of a channel, with what they are drawn with: each corner's ``waves``, the
    receivers' ``thresholds`` and the driver's (low, high) ``levels`` (a solve's, or a sweep's reference
    run's)."""
    waves: list
    thresholds: dict
    levels: tuple


@dataclass
class SiHeldResult:
    """One channel's latest result: its entry of each document (``extract_doc``: the extraction's, from
    ``si extract`` or from the solve or sweep that last extracted it, so it always matches ``held``'s
    extraction and cuts; ``solve_doc``; ``sweep_doc``: the sweep's whole document), what the run held for
    it (``held``, this channel's part), the ``level``, the ``fingerprint`` of the inputs it ran with,
    ``stale`` (see the module docstring) and the ``files`` the runs wrote. A run of another fingerprint
    replaces the whole result; one of the same fingerprint replaces only what it made.

    ``run_doc``: the whole document of the run ``extract_doc`` comes from (its disclaimer, extraction mode,
    assumptions, warnings, summary file); ``solve_run_doc``: the whole document of the solve ``solve_doc``
    comes from. ``run_waves``: by job ("solve", "sweep"), that run's waveforms (a sweep's: its reference
    run's), kept apart so that a page draws the waves of the run whose numbers it shows."""
    extract_doc: Optional[dict]
    solve_doc: Optional[dict]
    sweep_doc: Optional[dict]
    held: SiHeld
    level: str
    fingerprint: str
    stale: bool = False
    files: List[Path] = field(default_factory=list)
    run_doc: Optional[dict] = None
    solve_run_doc: Optional[dict] = None
    run_waves: Dict[str, SiRunWaves] = field(default_factory=dict)


def _held_part(held: Optional[SiHeld], name: str) -> SiHeld:
    """``name``'s part of a run's :class:`SiHeld`."""
    if held is None:
        return SiHeld()
    out = SiHeld(out_dir=held.out_dir)
    for part in ("extractions", "cuts", "waves", "thresholds", "sweep_runs", "walks", "levels"):
        source = getattr(held, part)
        if name in source:
            getattr(out, part)[name] = source[name]
    return out


def _merged(old: SiHeld, new: SiHeld) -> SiHeld:
    """``old`` with what ``new`` holds put over it, part by part (an extraction and its cuts and walks
    always together)."""
    out = replace(old, **{p: dict(getattr(old, p)) for p in ("extractions", "cuts", "waves", "thresholds",
                                                               "sweep_runs", "walks", "levels")})
    if new.extractions:
        out.extractions, out.cuts, out.walks = dict(new.extractions), dict(new.cuts), dict(new.walks)
    for part in ("waves", "thresholds", "sweep_runs", "levels"):
        getattr(out, part).update(getattr(new, part))
    out.out_dir = new.out_dir or old.out_dir
    return out


def _files(doc: Any, folder: Optional[Path]) -> List[Path]:
    """The files a document names that the run wrote (inside ``folder``)."""
    found: List[Path] = []

    def walk(x):
        if isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
        elif isinstance(x, str) and x.endswith((".json", ".csv", ".png")) and folder is not None:
            p = Path(x)
            try:
                if p.is_file() and p.resolve().is_relative_to(folder.resolve()):
                    found.append(p)
            except OSError:
                pass
    walk(doc)
    return list(dict.fromkeys(found))


class SiController(QObject):
    """See the module docstring. ``window``: has ``project`` (the user's project, as the window edits it)
    and ``board`` (the board it opened, or None)."""

    extraction_changed = Signal(str)     # channel: its extraction result changed (or its stale mark)
    solve_changed = Signal(str)
    sweep_changed = Signal(str)
    proposed = Signal(object)            # the si_propose_channel document (a dict)
    estimate = Signal(str, object)       # channel, its estimate (the service's said, or extract_estimate's)
    progress = Signal(str, int)          # the last progress line, its whole percent (-1: none given)
    busy_changed = Signal(bool)
    level_changed = Signal(str)          # the level of the next runs (chosen, or preselected by a project)
    failed = Signal(str, object)         # the job, its ServiceError (or a text for an unexpected error)
    cancelled = Signal(str)              # the job (the results are kept as they were)
    # the job a model file not in the IBIS library stopped, its channels (None: every one); ("", None) when
    # the question is over (another run, another board)
    file_missing = Signal(str, object)

    def __init__(self, window, parent=None):
        super().__init__(parent if parent is not None else window)
        self._win = window
        self.folder: Optional[Path] = None                   # the results folder, made by the first run
        self.session = Session()                             # no mesher: SI meshes with rust (D2)
        self.worker: Optional[SiWorker] = None
        self._old: List[SiWorker] = []                       # workers still running from a dropped run
        self.generation = 0
        self._runs = 0
        self._results: Dict[str, SiHeldResult] = {}
        self._marked: set = set()                            # stale since a board change
        self._library_marked: set = set()                    # "not in the library" since a library change
        self._text, self._percent = "", -1
        saved = str(app_settings().value(LEVEL_SETTING, FIRST_LEVEL))
        self._settings = SiRunSettings(saved if saved in LEVELS else FIRST_LEVEL)
        self._project = None                                 # the project last opened (its preselection)
        self._preselected = False                            # the level is the project's target, not chosen

    # ------------------------------------------------------------------ level
    def level(self) -> str:
        return self._settings.level

    def run_settings(self) -> SiRunSettings:
        return self._settings

    def set_level(self, level: str) -> None:
        """The level of the next runs (the user's choice), kept in the app's settings; each result's stale
        mark follows."""
        level_flags(str(level))                              # refused when unknown, before it is kept
        self._preselected = False
        app_settings().setValue(LEVEL_SETTING, str(level))
        self._use_level(str(level))

    def _use_level(self, level: str) -> None:
        settings = replace(self._settings, level=level)
        if settings == self._settings:
            return
        self._settings = settings
        self.level_changed.emit(level)
        self.setup_changed()

    def level_reason(self) -> str:
        """Why the target is preselected: the open project sets ``si.options.target_pct`` ("" when it does
        not)."""
        t = self._win.project.si.options.target_pct
        if t is None:
            return ""
        return (f"This project sets si.options.target_pct: {t:g}, so its runs start at the accuracy target "
                f"(Target {t:g} %) when it opens. Choose another level to run that level instead.")

    def project_opened(self) -> None:
        """A project opened (another project object than the last one; a reload keeps its object and the
        level chosen): one that sets ``si.options.target_pct`` preselects the "target" level, not kept in
        the app's settings; another project goes back to the level kept there if the last one was
        preselected."""
        project = self._win.project
        if project is self._project:
            return
        self._project = project
        if project.si.options.target_pct is not None:
            self._preselected = True
            self._use_level("target")
        elif self._preselected:
            self._preselected = False
            saved = str(app_settings().value(LEVEL_SETTING, FIRST_LEVEL))
            self._use_level(saved if saved in LEVELS else FIRST_LEVEL)
        self.level_changed.emit(self.level())             # the level box's tooltip: this project's reason

    # ------------------------------------------------------------------ results
    def fingerprint(self, project: Project, channel: str, level: Union[str, SiRunSettings]) -> str:
        return fingerprint(project, channel, level)

    def result(self, channel: str) -> Optional[SiHeldResult]:
        """``channel``'s latest result, its stale mark as of now (None: never run)."""
        r = self._results.get(channel)
        if r is not None:
            now = fingerprint(self._win.project, channel, self._settings)
            r.stale = channel in self._marked or channel in self._library_marked or now != r.fingerprint
        return r

    def board_stale(self, channel: str) -> bool:
        """``channel``'s result is from before a board change (opened, reloaded, another project): its
        copper path may be another board's. Stale for another cause (an edit, the level, the library) is
        not this."""
        return channel in self._marked

    def channels(self) -> List[str]:
        """The channels with a result."""
        return list(self._results)

    def verdicts(self, channel: str) -> Dict[str, tuple]:
        """The badges' verdicts of ``channel``: {"channel": (verdict, stale), "waveforms": (...)}; a verdict
        None when not solved (or when the channel's entry is an error), "not judged" at most at the super
        quick level."""
        r = self.result(channel)
        out = {"channel": (None, False), "waveforms": (None, False)}
        if r is None:
            return out
        for page, doc in (("channel", r.extract_doc), ("waveforms", r.solve_doc or r.sweep_doc)):
            verdict = doc.get("verdict") if isinstance(doc, dict) else None
            if verdict not in ("pass", "fail", "not_judged") or doc.get("error"):
                verdict = None                # an entry with an error (an IBIS file not imported): unsolved
            elif r.level == "super_quick" or (isinstance(doc, dict) and doc.get("super_quick")):
                verdict = "not_judged"
            out[page] = (verdict, r.stale)
        return out

    def overall(self, channels: Sequence[str]) -> Dict[str, tuple]:
        """The navigator's badges over ``channels`` (the project's): per page, (the worst verdict of the
        channels that have one, FAIL > not judged > PASS; stale when every channel giving it is stale).
        A channel not solved (or whose entry is an error) is left out, as a group leaves out its pages not
        solved; :meth:`channels_line` names it. (None, False) when none has a verdict."""
        each = [self.verdicts(name) for name in channels]
        out = {}
        for page in ("channel", "waveforms"):
            got = [v[page] for v in each if v[page][0] is not None]
            verdict = worst(v for v, _ in got)
            out[page] = (verdict, verdict is not None and all(stale for v, stale in got if v == verdict))
        return out

    def channels_line(self, channels: Sequence[str], page: str) -> str:
        """With more than one channel: each one's verdict on ``page`` ("channel" or "waveforms"), so that
        a channel not shown is never hidden behind the one shown ("" with one channel or none)."""
        if len(channels) < 2:
            return ""
        parts = []
        for name in channels:
            verdict, stale = self.verdicts(name)[page]
            word = BADGE_WORDS.get(verdict, "not judged") if verdict is not None else "not solved"
            parts.append(f"{name} {word}" + (" (stale)" if stale and verdict is not None else ""))
        return f"{len(channels)} channels: " + ", ".join(parts)

    # ------------------------------------------------------------------ runs
    def busy(self) -> bool:
        return self.worker is not None

    def propose(self, net: Optional[str] = None, driver: Optional[str] = None) -> Optional[SiWorker]:
        """The channel proposal from a net or a driver pin on the window's board (``proposed``)."""
        path = getattr(getattr(self._win, "board", None), "path", None)
        if path is None:                      # no board: nothing to propose from
            return None
        return self._start("propose", {"board": str(path), "net": net, "driver": driver}, [])

    def extract_estimate(self, channels: Optional[Sequence[str]] = None,
                         level: Union[str, SiRunSettings, None] = None) -> Optional[SiWorker]:
        """What an extraction would cost, channel by channel (``estimate`` per channel)."""
        settings = run_settings(level, self._settings)
        return self._start("extract_estimate", dict(channels=_names(channels), **settings.service_kwargs()),
                           [], settings)

    def extract(self, channels: Optional[Sequence[str]] = None,
                level: Union[str, SiRunSettings, None] = None) -> Optional[SiWorker]:
        """Extract ``channels`` (None: every one) at ``level`` (None: the controller's)."""
        settings = run_settings(level, self._settings)
        return self._start("extract", dict(channels=_names(channels), **settings.service_kwargs()),
                           channels, settings)

    def solve(self, channels: Optional[Sequence[str]] = None, level: Union[str, SiRunSettings, None] = None,
              confirm_large: bool = False) -> Optional[SiWorker]:
        """Solve ``channels`` (None: every one): waveforms, measurements, verdicts."""
        settings = run_settings(level, self._settings)
        names = _names(channels)
        return self._start("solve", dict(channel=names, confirm_large=bool(confirm_large),
                                         **settings.service_kwargs()), channels, settings)

    def sweep(self, channel: str, kinds: Union[bool, str, Sequence[str]] = True,
              level: Union[str, SiRunSettings, None] = None,
              confirm_large: bool = False) -> Optional[SiWorker]:
        """Sweep ``channel``: ``kinds`` True (every kind it defines) or the kinds to run."""
        settings = run_settings(level, self._settings)
        sweep = list(kinds) if isinstance(kinds, (list, tuple)) else kinds
        return self._start("sweep", dict(channel=str(channel), sweep=sweep, confirm_large=bool(confirm_large),
                                         **settings.service_kwargs()), [channel], settings)

    def cancel(self) -> None:
        """Stop the run at the service's next check (``cancelled`` then; the results stay as they were)."""
        if self.worker is not None:
            self.worker.cancel()

    def _start(self, job: str, kwargs: Dict[str, Any], channels: Optional[Iterable[str]],
               settings: Optional[SiRunSettings] = None) -> Optional[SiWorker]:
        if self.worker is not None:
            return None                       # one run at a time: the pages disable their verbs while busy
        fingerprints: Dict[str, str] = {}
        if job in JOB_SIGNAL:
            project = copy.deepcopy(self._win.project)       # the run's own copy, taken now
            settings = settings or self._settings
            names = list(dict.fromkeys((_names(channels) or []) + [c.name for c in project.si.channels]))
            # the inputs as the user's project has them (taken before the level's run copy below)
            fingerprints = {n: fingerprint(project, n, settings) for n in names}
            settings.run_project(project)
            if self.folder is None:
                self.folder = Path(tempfile.mkdtemp(prefix="coppernicus-si-"))
            self._runs += 1
            kwargs = dict(kwargs, project=project, out_dir=self.folder / f"run-{self._runs}", held=SiHeld())
        elif job == "extract_estimate":
            run = settings or self._settings
            kwargs = dict(kwargs, project=run.run_project(copy.deepcopy(self._win.project)))
        self.file_missing.emit("", None)
        worker = SiWorker(job, kwargs, session=self.session, parent=self)
        worker.generation = self.generation
        worker.fingerprints = fingerprints                  # each channel's, from the run's copy
        worker.level = (settings or self._settings).level
        worker.message.connect(lambda text, w=worker: self._message(w, text))
        worker.percent.connect(lambda pct, w=worker: self._percent_of(w, pct))
        worker.said.connect(lambda ch, est, w=worker: self._said(w, ch, est))
        worker.succeeded.connect(lambda doc, w=worker: self._succeeded(w, doc))
        worker.failed.connect(lambda error, w=worker: self._failed(w, error))
        worker.cancelled.connect(lambda w=worker: self._cancelled(w))
        worker.finished.connect(lambda w=worker: self._finished(w))
        self.worker = worker
        self._text, self._percent = "", -1
        self.busy_changed.emit(True)
        worker.start()
        return worker

    def _current(self, worker: SiWorker) -> bool:
        return worker.generation == self.generation and worker is self.worker

    def _end(self, worker: SiWorker) -> None:
        if worker is self.worker:
            self.worker = None
            self.busy_changed.emit(False)

    def _message(self, worker: SiWorker, text: str) -> None:
        if self._current(worker):
            self._text = text
            self.progress.emit(text, self._percent)

    def _percent_of(self, worker: SiWorker, pct: int) -> None:
        if self._current(worker):
            self._percent = pct
            self.progress.emit(self._text, pct)

    def _said(self, worker: SiWorker, channel: str, estimate: dict) -> None:
        if self._current(worker):
            self.estimate.emit(channel, estimate)

    def _failed(self, worker: SiWorker, error) -> None:
        if not self._current(worker):
            return
        self._end(worker)
        job, asked = worker.job, worker.kwargs.get("channels", worker.kwargs.get("channel"))
        self.failed.emit(job, error)
        if getattr(error, "code", None) == NOT_IN_LIBRARY and job != "propose":
            self.file_missing.emit(job, _names(asked))

    def _cancelled(self, worker: SiWorker) -> None:
        if not self._current(worker):
            return
        self._end(worker)
        self.cancelled.emit(worker.job)

    def _finished(self, worker: SiWorker) -> None:
        """The worker's thread ended (its result signals came before this): released, with its project
        copy and what it held, so that a replaced result's waveforms are not kept."""
        if worker in self._old:
            self._old.remove(worker)
        if worker is self.worker and worker.generation == self.generation:   # ended with no signal
            self._end(worker)
        worker.kwargs.clear()
        worker.deleteLater()

    def running(self) -> bool:
        """A worker's thread still runs (the current run, or one dropped by a board change)."""
        return any(w.isRunning() for w in [self.worker, *self._old] if w is not None)

    def _succeeded(self, worker: SiWorker, doc) -> None:
        if not self._current(worker):
            return                            # an older generation's run: dropped
        self._end(worker)
        job = worker.job
        if job == "propose":
            self.proposed.emit(doc)
            return
        if job == "extract_estimate":
            for entry in doc.get("channels", []):
                self.estimate.emit(str(entry.get("channel", "")), dict(entry))
            return
        held = worker.kwargs.get("held")
        folder = getattr(held, "out_dir", None) or worker.kwargs.get("out_dir")
        entries = [doc] if job == "sweep" else list(doc.get("channels", []))
        summary = [doc.get("summary_file")] if job != "sweep" else []
        missing = []
        for entry in entries:
            name = str(entry.get("channel") if job == "sweep" else entry.get("name"))
            fp = worker.fingerprints.get(name) or fingerprint(worker.kwargs["project"], name, worker.level)
            part = _held_part(held, name)
            old = self._results.get(name)
            same = old is not None and old.fingerprint == fp and name not in self._marked
            r = old if same else SiHeldResult(None, None, None, SiHeld(), worker.level, fp)
            if job == "extract":
                r.extract_doc, r.run_doc = entry, doc
            elif job == "solve":
                r.solve_doc, r.solve_run_doc = entry, doc
                if "extraction" in entry or not same:
                    r.extract_doc = entry.get("extraction")
                    r.run_doc = doc if r.extract_doc is not None else None
            else:
                r.sweep_doc = entry
                runs = entry.get("runs", [])
                ref = next((x["channel"] for x in runs if isinstance(x.get("channel"), dict)), None)
                if ref is not None or not same:
                    r.extract_doc = ref.get("extraction") if ref is not None else None
                    r.run_doc = entry if r.extract_doc is not None else None
            if job in ("solve", "sweep"):
                if name in part.waves:
                    r.run_waves[job] = SiRunWaves(list(part.waves[name]), dict(part.thresholds.get(name, {})),
                                                  tuple(part.levels.get(name, (None, None))))
                else:
                    r.run_waves.pop(job, None)          # this run drew none: an older run's are not its
            r.held = _merged(r.held, part) if same else part
            if _says_not_in_library([entry]):
                missing.append(name)
            r.files = list(dict.fromkeys((r.files if same else []) + _files([entry] + summary, folder)))
            self._results[name] = r
            self._marked.discard(name)
            self._library_marked.discard(name)
            getattr(self, JOB_SIGNAL[job]).emit(name)
        if missing:
            self.file_missing.emit(job, missing)

    # ------------------------------------------------------------------ the window's events
    def board_changed(self, board=None, mtime_ns: Optional[int] = None) -> None:
        """A board opened, reloaded or another project: adopt ``board`` into the session, start a new
        generation (a run in flight is cancelled and whatever it reports dropped) and mark every result
        stale.
        ``mtime_ns``: the file's stamp taken before the read (a file changed since is not adopted)."""
        if board is not None:
            self.session.adopt_board(board, mtime_ns=mtime_ns)
        self.generation += 1
        if self.worker is not None:
            self.worker.cancel()
            self._old.append(self.worker)
            self.worker = None
            self.busy_changed.emit(False)
        self._marked |= set(self._results)
        self.file_missing.emit("", None)
        self.project_opened()
        self.setup_changed()

    def library_changed(self) -> None:
        """The IBIS library changed (an import, another folder): a result that said a model file was not in
        it is stale now (a run again reads the library)."""
        for name, r in self._results.items():
            if _not_in_library(r):
                self._library_marked.add(name)
        self.setup_changed()

    def setup_changed(self) -> None:
        """The setup changed (or the level): every held result's pages re-read it (its stale mark)."""
        for name, r in self._results.items():
            self.extraction_changed.emit(name)
            if r.solve_doc is not None:
                self.solve_changed.emit(name)
            if r.sweep_doc is not None:
                self.sweep_changed.emit(name)

    def close(self) -> None:
        """Before the window closes: stop the run (waiting for its thread) and remove the results folder."""
        for worker in [w for w in [self.worker, *self._old] if w is not None]:
            for signal in (worker.message, worker.percent, worker.said, worker.succeeded, worker.failed,
                           worker.cancelled):
                try:
                    signal.disconnect()
                except (RuntimeError, TypeError):
                    pass
            worker.cancel()
            worker.wait()
        self.worker, self._old = None, []
        if self.folder is not None:
            shutil.rmtree(self.folder, ignore_errors=True)


def _not_in_library(r: SiHeldResult) -> bool:
    """A result whose solve or sweep (or one of its runs) said a model file is not in the IBIS library."""
    return _says_not_in_library([d for d in (r.extract_doc, r.solve_doc, r.sweep_doc) if isinstance(d, dict)])


def _says_not_in_library(docs: Sequence[Dict[str, Any]]) -> bool:
    errors = [d.get("error") for d in docs] + [e for d in docs for e in d.get("errors", []) or []]
    errors += [run.get("error") for d in docs for run in d.get("runs", []) or [] if isinstance(run, dict)]
    return any(isinstance(e, dict) and e.get("code") == NOT_IN_LIBRARY for e in errors)


def _names(channels: Optional[Sequence[str]]) -> Optional[List[str]]:
    if channels is None:
        return None
    if isinstance(channels, str):
        return [channels]
    return [str(c) for c in channels] or None
