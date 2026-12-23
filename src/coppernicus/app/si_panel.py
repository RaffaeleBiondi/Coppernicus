"""The SI setup (0.6.x, spec D7, D8, D9, D10, D12, D15): the right-hand panel of the Signal integrity
pages, its tabs Channel, Models, Stimulus, Sweep and Limits.

- **Channel.** The project's channels and "New channel": a channel starts from the signal net chosen in
  the Nets list (``propose(net=...)``); its driver is chosen from the list of the net's pins, the
  proposal's driver candidates marked (another pin proposes again from it: ``propose(driver=...)``; the
  Channel page's map calls :meth:`SiSetupPanel.set_driver`). The proposal is a checklist: each series and
  shunt part with the value read from its Value, each reference net per layer, the driver and the
  receivers, each with "confirmed", and the issues, the blocking ones first. Nothing starts confirmed,
  editing a value clears its tick, and "Add to project" writes the entry with ``confirmed: true`` only
  where ticked. An existing channel opens in the same checklist, its edits going to the project.
- **Models.** The driver and each receiver: a simple model or an IBIS model (a file of the user's IBIS
  library, its component, its buffer and, for the driver, the corners); each receiver's thresholds: from
  the IBIS model, a JESD8 preset or the user's own Vinl and Vinh. Nothing is prefilled. A model whose
  file is not in the library says so with the service's hint and an Import button (Review Focus 5).
  "IBIS library…" opens :class:`~coppernicus.app.ibis_window.IbisWindow`.
- **Stimulus**, **Limits** (every ``SiLimits`` key, empty by default; ``si.options``, each default shown
  as a placeholder, never as a value) and **Sweep** (corners, series_r_ohm, buffers, c_load_f, and the
  project's ``si.stackup_variants``).

Every edit is built as a new entry (``dataclasses.replace``) and goes through the project's own checks,
the save's (:func:`checked_si`): what the loader would refuse is never held, the previous value stays
and the loader's message is shown. A group whose fields only make sense together (a simple driver, a
stimulus, Vinl and Vinh, an IBIS file and buffer) is held once complete; until then the fields keep what
was typed and the project keeps its previous entry.
"""

from __future__ import annotations

import copy
import dataclasses
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import yaml
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from coppernicus.app.units import Unit, UnitEdit
from coppernicus.project import (
    SI_CORNERS,
    SI_LIMIT_KEYS,
    SI_PRBS_ORDERS,
    SI_STIMULUS_KINDS,
    SI_THRESHOLD_PRESETS,
    SI_Z0_LIMIT_KEYS,
    IbisFileRef,
    Project,
    ProjectError,
    SiChannel,
    SiModel,
    SiOptions,
    SiPartValue,
    SiProject,
    SiReceiver,
    SiReferenceNet,
    SiSimpleDriver,
    SiStimulus,
    SiThresholds,
    _si_out,
    check_si_stimulus,
)
from coppernicus.service.errors import ServiceError

TABS = ("Channel", "Models", "Stimulus", "Sweep", "Limits")
SEVERITY_ORDER = {"error": 0, "ambiguity": 1, "warning": 2, "info": 3}     # the blocking ones first
VALUE_KEYS = ("resistance_ohm", "capacitance_f", "inductance_h")
VALUE_UNITS = {"resistance_ohm": Unit("Ω", None), "capacitance_f": Unit("F", None),
               "inductance_h": Unit("H", None)}
KIND_KEY = {"resistor": "resistance_ohm", "capacitor": "capacitance_f", "inductor": "inductance_h"}
VOLT, SECOND, FARAD, OHM, HERTZ = (Unit("V", None), Unit("s", None), Unit("F", None), Unit("Ω", None),
                                   Unit("Hz", None))
PLAIN = Unit("", 0)
NOT_IN_LIBRARY = "not in your IBIS library"
EDITS_GO_TO_PROJECT = "Edits apply to the project."

# Models: a driver's simple model (required first, then optional) and a receiver's.
SIMPLE_DRIVER = (("r_out_ohm", "R out", OHM, True), ("v_high_v", "V high", VOLT, True),
                 ("edge_10_90_s", "Edge 10-90 %", SECOND, True), ("v_low_v", "V low", VOLT, False),
                 ("c_comp_f", "C comp", FARAD, False))
SIMPLE_RECEIVER = (("c_in_f", "C in", FARAD, True),)
THRESHOLD_SOURCES = (("ibis", "From the IBIS model"), ("preset", "JESD8 preset"),
                     ("own", "Your own Vinl, Vinh"))

# Limits: the unit of each key (by its name's suffix).
LIMIT_UNITS = {"_v": VOLT, "_s": SECOND, "_ohm": OHM}
# si.options in the Limits tab: (key, label, unit, the default's text when it is not the dataclass's).
OPTION_FIELDS = (("extraction_error_pct", "Extraction error target", Unit("%"), None),
                 ("quick_error_pct", "Quick level's target", Unit("%"), None),
                 ("waveform_error_pct_of_swing", "Waveform error (of the swing)", Unit("%"), None),
                 ("window_mm", "Coupling window", Unit("mm"), None),
                 ("max_window_factor", "Window cap (× the window)", PLAIN, None),
                 ("timestep_factor", "Time step factor", PLAIN, None))

# Stimulus fields: key -> (label, kind of field: a unit, "int", "bits", "times", "fractions", "order").
STIMULUS_FIELDS = {"delay_s": ("Delay", SECOND), "stop_s": ("Stop", SECOND), "width_s": ("Width", SECOND),
                   "frequency_hz": ("Frequency", HERTZ), "duty": ("Duty (0 to 1)", PLAIN),
                   "periods": ("Periods", "int"), "bits": ("Bits", "bits"), "ui_s": ("Unit interval", SECOND),
                   "times_s": ("Times", "times"), "values_fraction": ("Levels (fractions of the swing)",
                                                                     "fractions"),
                   "order": ("Order", "order"), "seed": ("Seed", "int")}
STIMULUS_DEFAULTS = {"delay_s": "0 s", "duty": "0.5", "seed": "1"}
LIST_SEPARATOR = ";"     # a comma is a decimal sign in the app's fields


# ---------------------------------------------------------------------- the project's checks

def reason(e: Exception) -> str:
    """The loader's own words for a refused edit (without the save's "refusing to save" wrapper)."""
    cause = e.__cause__
    return str(cause) if cause is not None else str(e)


def checked_si(project: Project, si: SiProject) -> SiProject:
    """``si`` through the project's own checks, the save's (each stimulus and thresholds through the one
    schema, then the block as written read back by the loader); returns the block as it loads back.
    Raises :class:`ProjectError`."""
    trial = copy.copy(project)
    trial.si = si
    trial._check_si_writable()
    return Project.from_dict({"si": _si_out(si)}).si


def only_channel(si: SiProject, ch: SiChannel) -> SiProject:
    """``si`` with ``ch`` as its one channel, to check a channel on its own: without the pairs and the
    crosstalk groups, which name channels left out."""
    return dataclasses.replace(si, channels=[ch], pairs=[], crosstalk=[])


def channel_users(si: SiProject, name: str) -> List[str]:
    """The pairs and crosstalk groups of ``si`` that name the channel ``name``."""
    users = [f"pair {p.name}" for p in si.pairs if name in (p.p, p.n)]
    for g in si.crosstalk:
        listed = [a.channel for a in g.aggressors] if g.aggressors != "auto" else []
        if name == g.victim or name in listed:
            users.append(f"crosstalk group {g.name}")
    return users


def channel_from_entry(entry: Dict[str, Any]) -> SiChannel:
    """The proposal's ``project_entry`` as the loader reads it."""
    return Project.from_dict({"si": {"channels": [entry]}}).si.channels[0]


def _refs_by_layer(refs) -> Dict[str, List[SiReferenceNet]]:
    return dict(refs) if isinstance(refs, dict) else {"": list(refs)}


def merged(new: SiChannel, old: Optional[SiChannel]) -> SiChannel:
    """A new proposal ``new`` for a channel that was ``old`` (a re-proposal from another driver): what the
    user set on the same parts, reference nets and pins stays (a part whose Value changed is the new
    one); the name, nets, observe, stimulus, limits and sweep are ``old``'s."""
    if old is None:
        return new
    def part(ref: str, p: SiPartValue, olds: Dict[str, SiPartValue]) -> SiPartValue:
        o = olds.get(ref)
        return o if o is not None and o.from_value == p.from_value else p
    series = {ref: part(ref, p, old.series_parts) for ref, p in new.series_parts.items()}
    shunt = {ref: part(ref, p, old.shunt_parts) for ref, p in new.shunt_parts.items()}
    before = _refs_by_layer(old.reference_nets)
    def confirmed(layer: str, net: str) -> bool:
        return any(r.net == net and r.confirmed for r in before.get(layer, []) + before.get("", []))
    refs = new.reference_nets
    if isinstance(refs, dict):
        refs = {layer: [SiReferenceNet(r.net, confirmed(layer, r.net)) for r in items]
                for layer, items in refs.items()}
    else:
        refs = [SiReferenceNet(r.net, confirmed("", r.net)) for r in refs]
    driver = new.driver
    if driver is not None and old.driver is not None and old.driver.pin == driver.pin:
        driver = old.driver
    receivers = [next((o for o in old.receivers if o.pin == r.pin), r) for r in new.receivers]
    return dataclasses.replace(new, name=old.name, nets=list(old.nets), series_parts=series,
                               shunt_parts=shunt,
                               reference_nets=refs, driver=driver, receivers=receivers,
                               observe=list(old.observe), stimulus=old.stimulus, limits=old.limits,
                               sweep=old.sweep)


def driver_choices(doc: Optional[Dict[str, Any]], ch: Optional[SiChannel]) -> List[Tuple[str, bool]]:
    """The pins the driver is chosen from, (pin, a driver candidate of the proposal): the proposal's
    end points and candidates; without one, the channel's own pins."""
    if doc is not None:
        cands = [p["pin"] for p in doc.get("driver_candidates", [])]
        pins = [p["pin"] for p in doc.get("endpoints", [])] + cands
        if doc.get("driver"):
            pins.append(doc["driver"]["pin"])
        return [(p, p in cands) for p in dict.fromkeys(pins)]
    if ch is None:
        return []
    pins = ([ch.driver.pin] if ch.driver else []) + [r.pin for r in ch.receivers]
    return [(p, False) for p in dict.fromkeys(pins)]


def _part_key(p: SiPartValue, kind: str) -> Optional[str]:
    """The value key a part's field edits: the one set, else the part kind's (None: the user chooses)."""
    return next((k for k in VALUE_KEYS if getattr(p, k) is not None), KIND_KEY.get(kind))


def _part_value(p: SiPartValue) -> Optional[float]:
    return next((getattr(p, k) for k in VALUE_KEYS if getattr(p, k) is not None), None)


def _list_text(values: Sequence[float], unit: Unit) -> str:
    return f"{LIST_SEPARATOR} ".join(unit.exact(v) for v in values)


def _list_values(text: str, unit: Unit) -> List[float]:
    out = []
    for item in text.split(LIST_SEPARATOR):
        if item.strip():
            value = unit.parse(item)
            out.append(value)
    return out


# The widgets each tab's build makes (the tests and the window reach them by these names).
TAB_FIELDS = {
    "Channel": ("part_values", "part_keys", "part_from", "part_ticks", "rail_values", "ref_ticks",
                "receiver_ticks", "issue_labels"),
    "Models": ("end_kind", "simple_fields", "ibis_file", "ibis_component", "ibis_buffer", "corner_ticks",
               "threshold_source", "threshold_preset", "threshold_values", "library_notes", "import_buttons"),
    "Stimulus": ("stimulus_fields",),
    "Sweep": ("sweep_corners", "sweep_series"),
    "Limits": ("limit_fields", "option_fields"),
}


def _clear(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        w = item.widget()
        if w is not None:
            w.setParent(None)
            w.deleteLater()
        elif item.layout() is not None:
            _clear(item.layout())


def _show(edit: UnitEdit, value: Optional[float]) -> None:
    """Show the held ``value`` in ``edit`` (its text changes only when it differs)."""
    text = "" if value is None else edit.unit.exact(value)
    if edit.text() != text:
        edit.set_value(value)


def _set_text(edit: QLineEdit, text: str) -> None:
    if edit.text() != text:
        edit.setText(text)


def _combo(items: Sequence[Tuple[str, Any]], current: Any = None) -> QComboBox:
    """A combo whose first entry is empty (nothing chosen: no choice is ever prefilled)."""
    box = QComboBox()
    box.addItem("", None)
    for text, data in items:
        box.addItem(text, data)
    box.setCurrentIndex(max(0, box.findData(current)) if current is not None else 0)
    return box


def _muted(text: str = "") -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setProperty("role", "muted")
    return label


def _scroll(widget: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidget(widget)
    area.setWidgetResizable(True)
    area.setFrameShape(QScrollArea.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    return area


class SiSetupPanel(QWidget):
    """The SI setup, handed to the window's setup panel (:meth:`take_setup`). ``channel_changed(name)``:
    another channel is chosen; ``setup_changed()``: the project's SI setup was edited (the controller
    re-reads each result's stale mark)."""

    channel_changed = Signal(str)
    setup_changed = Signal()

    def __init__(self, window):
        super().__init__(window)
        self._win = window
        self._channel = ""
        self._draft: Optional[SiChannel] = None          # a new channel, not in the project yet
        self._proposal: Optional[Dict[str, Any]] = None   # the proposal document the checklist shows
        self._replaces = ""                               # the project's channel a re-proposal replaces
        self._pending: Optional[Tuple[str, str]] = None   # the proposal asked: ("net"|"driver", value)
        self._pending_base: Optional[SiChannel] = None
        self._queued = False                              # asked while a run went on: asked again after it
        self._building = False
        self._kinds: Dict[Tuple[str, str], str] = {}      # an end's model kind chosen, before it is held
        self._typed: Dict[Tuple[str, ...], str] = {}      # text of a group not complete yet
        # (channel, pin) -> the IBIS file and component chosen, before a buffer makes them held
        self._ibis_choice: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self._part_key_choice: Dict[Tuple[str, str], Optional[str]] = {}   # (channel, ref) -> value key
        self._net: Optional[str] = None                   # the net chosen in the Nets list
        self._sigs: Dict[str, Any] = {}                   # each tab's structure as last built
        self._library: Optional[Dict[str, Any]] = None
        self._inspected: Dict[str, Dict[str, Any]] = {}   # ibis_inspect by sha256
        self.ibis_window = None
        self.missing_dialog = None                        # a run stopped by a file not in the library
        self.setup_area = QWidget()
        layout = QVBoxLayout(self.setup_area)
        layout.setContentsMargins(4, 4, 4, 4)
        self.tabs = QTabWidget()
        self.tabs.setUsesScrollButtons(True)
        self._tab_layouts: Dict[str, QVBoxLayout] = {}
        for name in TABS:
            page = QWidget()
            pl = QVBoxLayout(page)
            pl.setContentsMargins(4, 4, 4, 4)
            pl.setAlignment(Qt.AlignTop)
            self._tab_layouts[name] = pl
            self.tabs.addTab(_scroll(page), name)
        layout.addWidget(self.tabs, 1)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.status)
        for tab in TABS:
            self._fields_reset(tab)
        self.setup_changed.connect(window.si.setup_changed)
        window.si.proposed.connect(self._proposed)
        window.si.failed.connect(self._failed)
        window.si.file_missing.connect(self._file_missing)
        window.si.cancelled.connect(lambda job: job == "propose" and self._drop_pending("Proposal cancelled"))
        window.si.busy_changed.connect(self._busy_changed)
        nets = getattr(window, "nets", None)
        if nets is not None:
            nets.net_selected.connect(self._net_selected)
        self.refresh()

    def _fields_reset(self, tab: str) -> None:
        """Empty the widget maps of ``tab`` (:data:`TAB_FIELDS`) before it is built again."""
        for name in TAB_FIELDS[tab]:
            setattr(self, name, [] if name == "issue_labels" else {})

    def _net_selected(self, net: str) -> None:
        """The Nets list's choice: a new channel starts from it (taken from the signal, as the window may
        set its own ``net`` after this slot)."""
        self._net = net or None
        self._fill_channel_head()

    # ------------------------------------------------------------------ the frame's calls
    def take_setup(self) -> QWidget:
        """The editor, handed to the window's setup panel (layout C)."""
        self.setup_area.setParent(None)
        return self.setup_area

    def channel_names(self) -> List[str]:
        return [c.name for c in self._win.project.si.channels]

    def current_channel(self) -> str:
        """The channel the pages show: the one chosen, else the project's first ("" when it has none)."""
        names = self.channel_names()
        return self._channel if self._channel in names else (names[0] if names else "")

    def board_changed(self) -> None:
        """A board or project was opened: the channel shown is the project's first again, and nothing of a
        new channel or a proposal of the previous board stays."""
        self._channel = ""
        self._draft, self._proposal, self._replaces = None, None, ""
        self._pending, self._pending_base, self._queued = None, None, False
        self._kinds.clear()
        self._typed.clear()
        self._ibis_choice.clear()
        self._part_key_choice.clear()
        self._net = getattr(self._win, "net", None)
        self._library = None
        self._inspected.clear()
        self.status.setText("")
        self.refresh(force=True)
        self.channel_changed.emit(self.current_channel())

    def draft(self) -> Optional[SiChannel]:
        """The new channel the checklist shows, not in the project yet (None: none)."""
        return self._draft

    def draft_nets(self) -> List[str]:
        """The nets of the new channel (its own, else its proposal's, else the net it was proposed from);
        [] when there is no new channel."""
        if self._draft is None:
            return []
        doc = self._proposal or {}
        nets = list(self._draft.nets or doc.get("nets") or [])
        return nets or ([str(doc["start"])] if doc.get("start") else [])

    def proposing(self) -> bool:
        """A proposal was asked and has not come back yet."""
        return self._pending is not None

    def _project_channel(self) -> Optional[SiChannel]:
        name = self.current_channel()
        return self._win.project.si.channel(name) if name else None

    def _shown(self) -> Optional[SiChannel]:
        """The channel the checklist shows: the new one, else the project's chosen one."""
        return self._draft if self._draft is not None else self._project_channel()

    def _say(self, text: str) -> None:
        self.status.setText(text)

    # ------------------------------------------------------------------ edits
    def _commit(self, si: SiProject, what: str = "") -> bool:
        """Hold ``si`` in the window's project once the project's checks pass (dirty; ``setup_changed``);
        else keep the project as it was and say why. True when held."""
        win = self._win
        try:
            held = checked_si(win.project, si)
        except ProjectError as e:
            self._say(f"Not applied: {reason(e)}")
            self.refresh()                       # the fields show what is held again
            return False
        win.project.si = held
        win.dirty = True
        if hasattr(win, "_update_title"):
            win._update_title()
        self._say(what)
        self.setup_changed.emit()
        self.refresh()
        return True

    def _edit_channel(self, change: Callable[[SiChannel], SiChannel], what: str = "") -> bool:
        """Edit the channel the checklist shows (the new one held as a draft; a project channel in the
        project), through the project's checks."""
        ch = self._shown()
        if ch is None:
            return False
        try:
            new = change(ch)
        except (ValueError, TypeError) as e:
            self._say(f"Not applied: {e}")
            self.refresh()
            return False
        if self._draft is not None:
            try:
                held = checked_si(self._win.project, only_channel(self._win.project.si, new))
            except ProjectError as e:
                self._say(f"Not applied: {reason(e)}")
                self.refresh()
                return False
            self._draft = held.channels[0]
            self._say(what)
            self.refresh()
            return True
        return self._edit_project_channel(lambda _ch: new, what, name=ch.name)

    def _edit_project_channel(self, change: Callable[[SiChannel], SiChannel], what: str = "",
                              name: Optional[str] = None) -> bool:
        si = self._win.project.si
        name = name or self.current_channel()
        index = next((i for i, c in enumerate(si.channels) if c.name == name), None)
        if index is None:
            return False
        try:
            new = change(si.channels[index])
        except (ValueError, TypeError) as e:
            self._say(f"Not applied: {e}")
            self.refresh()
            return False
        channels = list(si.channels)
        channels[index] = new
        renamed = new.name != name
        before = self._channel
        if renamed:
            self._channel = new.name                 # the refresh after the commit shows it
        if not self._commit(dataclasses.replace(si, channels=channels), what):
            self._channel = before
            self.refresh()
            return False
        if renamed:
            self.channel_changed.emit(new.name)
        return True

    # ------------------------------------------------------------------ proposals
    def new_channel(self, net: Optional[str] = None) -> None:
        """Propose a new channel from ``net`` (None: the net chosen in the Nets list)."""
        net = net or self._net or getattr(self._win, "net", None)
        if getattr(self._win, "board", None) is None:
            self._say("Open a board first")
            return
        if not net:
            self._say("Choose the channel's signal net in the Nets list, then New channel")
            return
        self._ask(("net", net), None)

    def set_driver(self, pin: str) -> None:
        """Choose ``pin`` ("REF.PIN") as the driver of the channel shown: the channel is proposed again from
        it (the Channel page's map calls this too)."""
        ch = self._shown()
        if ch is not None and ch.driver is not None and ch.driver.pin == pin:
            return
        self._ask(("driver", pin), ch)

    def _ask(self, request: Tuple[str, str], base: Optional[SiChannel]) -> None:
        if self._draft is None and base is not None:
            self._replaces = base.name               # a project channel proposed again: Add replaces it
        elif base is None:
            self._replaces = ""
        self._pending, self._pending_base, self._queued = request, base, False
        if self._win.si.propose(**{request[0]: request[1]}) is None:
            if getattr(self._win, "board", None) is None:
                self._drop_pending("Open a board first")
            else:
                self._queued = True
                self._say("A run is going: the channel is proposed when it ends")
            return
        self._say(f"Proposing the channel from {request[1]}…")

    def _busy_changed(self, busy: bool) -> None:
        # asked again once the run that ended has delivered its own signals (they come right after this)
        if not busy and self._queued and self._pending is not None:
            QTimer.singleShot(0, self._ask_again)

    def _ask_again(self) -> None:
        if self._queued and self._pending is not None:
            self._ask(self._pending, self._pending_base)

    @staticmethod
    def _answers(doc: Dict[str, Any], request: Tuple[str, str]) -> bool:
        """Whether the proposal ``doc`` answers ``request`` (an earlier request's may still arrive)."""
        kind, value = request
        if kind == "driver":
            return (doc.get("driver") or {}).get("pin") == value
        return doc.get("start") == value or value in doc.get("nets", [])

    def _drop_pending(self, text: str) -> None:
        if self._pending is None:
            return
        self._pending, self._pending_base, self._queued = None, None, False
        self._say(text)
        self.refresh()

    def _failed(self, job: str, error) -> None:
        if job != "propose" or self._pending is None or self._queued:
            return                                   # not ours, or an earlier request's
        text = (f"{error.message} ({error.hint})" if getattr(error, "hint", "") else error.message) \
            if isinstance(error, ServiceError) else str(error)
        self._drop_pending(f"No proposal: {text}")

    def _proposed(self, doc) -> None:
        if self._pending is None or self._queued or not self._answers(doc, self._pending):
            return                                   # not ours, or an earlier request's
        base = self._pending_base
        self._pending, self._pending_base, self._queued = None, None, False
        try:
            ch = merged(channel_from_entry(doc["project_entry"]), base)
            if base is None:
                ch = dataclasses.replace(ch, name=doc["project_entry"]["name"])
            ch = checked_si(self._win.project, only_channel(self._win.project.si, ch)).channels[0]
        except (ProjectError, KeyError) as e:
            self._say(f"The proposal cannot be used: {reason(e)}")
            self.refresh()
            return
        self._draft, self._proposal = ch, doc
        note = " Blocked: see the issues." if doc.get("blocked") else ""
        self._say(f"Proposed from {doc.get('start', '')}: tick what you confirm, then Add to project.{note}")
        self.refresh()

    def add_to_project(self) -> bool:
        """Write the new channel into the window's project: ``confirmed: true`` only where ticked."""
        ch = self._draft
        if ch is None:
            return False
        si = self._win.project.si
        names = [c.name for c in si.channels]
        channels = list(si.channels)
        if self._replaces in names:
            if ch.name != self._replaces and ch.name in names:
                self._say(f"Not added: a channel named {ch.name} is in the project; rename this one")
                return False
            channels[names.index(self._replaces)] = ch
        elif ch.name in names:
            self._say(f"Not added: a channel named {ch.name} is in the project; rename this one")
            return False
        else:
            channels.append(ch)
        draft, proposal = self._draft, self._proposal
        self._draft, self._proposal = None, None          # the checklist shows the project's channel next
        self._channel = ch.name
        if not self._commit(dataclasses.replace(si, channels=channels), f"{ch.name} added to the project"):
            self._draft, self._proposal = draft, proposal
            self.refresh()
            return False
        self._replaces = ""
        self.channel_changed.emit(ch.name)
        return True

    def discard_draft(self) -> None:
        self._draft, self._proposal, self._replaces = None, None, ""
        self._say("")
        self.refresh()

    def _drop_draft_ok(self) -> bool:
        """No new channel, or the user lets it go (it is not in the project: its ticks and edits go too)."""
        if self._draft is None:
            return True
        answer = QMessageBox.question(self._win, "New channel not added",
                                      f"The new channel {self._draft.name} is not in the project (Add to "
                                      "project keeps it). Leave it out?", QMessageBox.Yes | QMessageBox.No,
                                      QMessageBox.No)
        return answer == QMessageBox.Yes

    def choose_channel(self, name: str) -> None:
        if name not in self.channel_names():
            return
        if not self._drop_draft_ok():
            box = getattr(self, "channel_box", None)
            if box is not None:                      # the box shows the new channel again (none chosen)
                box.blockSignals(True)
                box.setCurrentIndex(-1)
                box.blockSignals(False)
            return
        if self._draft is not None:
            self._say(f"The new channel {self._draft.name} was left out (not added to the project)")
        self._draft, self._proposal, self._replaces = None, None, ""
        self._channel = name
        self.refresh()
        self.channel_changed.emit(name)

    def remove_channel(self) -> None:
        name = self.current_channel()
        si = self._win.project.si
        if not name or self._draft is not None:
            return
        if users := channel_users(si, name):
            self._say(f"Not removed: {name} is used by {', '.join(users)}; take it out of the project "
                      "file there first")
            return
        answer = QMessageBox.question(self._win, "Remove the channel",
                                      f"Remove {name} from the project, with its models, limits and "
                                      "sweeps?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        self._channel = ""
        if self._commit(dataclasses.replace(si, channels=[c for c in si.channels if c.name != name]),
                        f"{name} removed from the project"):
            self.channel_changed.emit(self.current_channel())

    # ------------------------------------------------------------------ refresh
    def refresh(self, force: bool = False) -> None:
        """Show the project (and the new channel, if any) in every tab: a tab whose structure is the same
        keeps its widgets and shows the held values again (a widget the user moves to is never rebuilt
        under them); another is built again. ``force``: build every tab again."""
        if self._building:
            return
        self._building = True
        try:
            tabs = (("Channel", self._sig_channel, self._fill_channel, self._sync_channel),
                    ("Models", self._sig_models, self._fill_models, self._sync_models),
                    ("Stimulus", self._sig_stimulus, self._fill_stimulus, self._sync_stimulus),
                    ("Sweep", self._sig_sweep, self._fill_sweep, self._sync_sweep),
                    ("Limits", self._sig_limits, self._fill_limits, self._sync_limits))
            for tab, sig, fill, sync in tabs:
                shape = sig()
                if force or shape != self._sigs.get(tab):
                    self._fields_reset(tab)
                    _clear(self._tab_layouts[tab])
                    fill()
                    self._sigs[tab] = shape
                else:
                    sync()
        finally:
            self._building = False

    def _no_channel(self, layout: QVBoxLayout) -> Optional[SiChannel]:
        ch = self._project_channel()
        if ch is None:
            layout.addWidget(_muted("Add a channel to the project first (Channel tab)."))
        elif self._draft is not None:
            layout.addWidget(_muted(f"Showing {ch.name}. The new channel is set up here once it is added to "
                                    "the project."))
        return ch

    # ------------------------------------------------------------------ each tab's structure and values
    def _part_info(self) -> Dict[str, Dict[str, Any]]:
        doc = (self._proposal if self._draft is not None else None) or {}
        return {p["ref"]: p for p in doc.get("series_parts", []) + doc.get("shunt_parts", [])}

    def _sig_channel(self):
        ch = self._shown()
        names = (tuple(self.channel_names()), self.current_channel(), self._draft is not None, self._replaces)
        if ch is None:
            return names
        doc = self._proposal if self._draft is not None else None
        info = self._part_info()
        parts = tuple((ref, ref in ch.shunt_parts, self._part_key_choice.get(
            (ch.name, ref), _part_key(p, info.get(ref, {}).get("kind", ""))))
            for ref, p in {**ch.series_parts, **ch.shunt_parts}.items())
        refs = tuple((layer, r.net) for layer, items in _refs_by_layer(ch.reference_nets).items()
                     for r in items)
        return (names, ch.driver.pin if ch.driver else None, tuple(driver_choices(doc, ch)),
                tuple(r.pin for r in ch.receivers), parts, refs, id(doc))

    def _sync_channel(self) -> None:
        ch = self._shown()
        if ch is None:
            return
        if self.name_edit.text() != ch.name:
            self.name_edit.setText(ch.name)
        self.driver_tick.setEnabled(ch.driver is not None)
        self.driver_tick.setChecked(bool(ch.driver and ch.driver.confirmed))
        for rec in ch.receivers:
            self.receiver_ticks[rec.pin].setChecked(rec.confirmed)
        for ref, part in {**ch.series_parts, **ch.shunt_parts}.items():
            _show(self.part_values[ref], _part_value(part))
            if ref in self.rail_values:
                _show(self.rail_values[ref], part.rail_v)
            self.part_ticks[ref].setEnabled(_part_value(part) is not None)
            self.part_ticks[ref].setChecked(part.confirmed)
        for layer, items in _refs_by_layer(ch.reference_nets).items():
            for r in items:
                self.ref_ticks[(layer, r.net)].setChecked(r.confirmed)

    def _threshold_source(self, ch: SiChannel, end: SiReceiver) -> Optional[str]:
        th = end.thresholds
        if th is not None:
            return "preset" if th.preset else "own"
        return self._kinds.get((ch.name, end.pin, "thresholds")) or ("ibis" if end.model else None)

    def _ends(self, ch: SiChannel) -> List[Tuple[str, Any]]:
        driver = [("driver", ch.driver)] if ch.driver is not None else []
        return driver + [("receiver", r) for r in ch.receivers]

    def _sig_models(self):
        ch = self._project_channel()
        if ch is None:
            return (self._draft is not None,)
        if self._ends(ch):
            self._library_files()                    # read once, so the shape below names it
        ends = tuple((role, end.pin, self._end_kind(ch, role, end), end.model, end.buffer,
                      repr(sorted(self._ibis_choice.get((ch.name, end.pin), {}).items())),
                      self._threshold_source(ch, end) if role == "receiver" else None,
                      end.thresholds.preset if role == "receiver" and end.thresholds is not None else None)
                     for role, end in self._ends(ch))
        return (self._draft is not None, ch.name, id(self._library), ends,
                tuple((m.name, m.ibis, m.component) for m in self._win.project.si.models))

    def _sync_models(self) -> None:
        ch = self._project_channel()
        if ch is None:
            return
        for role, end in self._ends(ch):
            spec = SIMPLE_DRIVER if role == "driver" else SIMPLE_RECEIVER
            for key, *_ in spec:
                edit = self.simple_fields.get((end.pin, key))
                if edit is None or self._typed.get((ch.name, end.pin, key)) is not None:
                    continue
                held = (getattr(end.simple, key) if end.simple is not None else None) if role == "driver" \
                    else end.c_in_f
                if role == "driver" and key in ("v_low_v", "c_comp_f") and held == 0.0:
                    held = None                      # the defaults are not written: empty
                _show(edit, held)
            if role == "driver":
                for corner, tick in self.corner_ticks.items():
                    tick.setChecked(corner in end.corners)
            else:
                for key in ("vinl_v", "vinh_v"):
                    edit = self.threshold_values.get((end.pin, key))
                    if edit is not None and self._typed.get((ch.name, end.pin, key)) is None:
                        _show(edit, getattr(end.thresholds, key) if end.thresholds is not None else None)

    def _stimulus_kind_shown(self, ch: SiChannel) -> Optional[str]:
        typed = self._kinds.get((ch.name, "stimulus"))
        return typed if typed is not None else (ch.stimulus.kind if ch.stimulus is not None else None)

    def _sig_stimulus(self):
        ch = self._project_channel()
        if ch is None:
            return (self._draft is not None,)
        return (self._draft is not None, ch.name, self._stimulus_kind_shown(ch))

    def _sync_stimulus(self) -> None:
        ch = self._project_channel()
        if ch is None:
            return
        kind = self._stimulus_kind_shown(ch)
        held = _stimulus_mapping(ch.stimulus) if ch.stimulus is not None and ch.stimulus.kind == kind else {}
        for key, edit in self.stimulus_fields.items():
            if isinstance(edit, QComboBox):
                edit.setCurrentIndex(max(0, edit.findData(held.get(key))) if key in held else 0)
                continue
            if self._typed.get((ch.name, "stimulus", kind, key)) is not None:
                continue
            _label, how = STIMULUS_FIELDS[key]
            value = held.get(key)
            if isinstance(edit, UnitEdit):
                _show(edit, value)
            else:
                text = ("" if value is None else _list_text(value, SECOND) if how == "times"
                        else _list_text(value, PLAIN) if how == "fractions" else str(value))
                if edit.text() != text:
                    edit.setText(text)

    def _sig_sweep(self):
        ch = self._project_channel()
        variants = _si_out(self._win.project.si).get("stackup_variants", [])
        return (self._draft is not None, ch.name if ch else None,
                tuple(ch.series_parts) if ch else (), repr(variants))

    def _sync_sweep(self) -> None:
        ch = self._project_channel()
        if ch is None:
            return
        sw = ch.sweep
        for corner, tick in self.sweep_corners.items():
            tick.setChecked(sw.corners is not None and corner in sw.corners)
        for ref, edit in self.sweep_series.items():
            _set_text(edit, _list_text(sw.series_r_ohm.get(ref, []), OHM))
        _set_text(self.sweep_buffers, f"{LIST_SEPARATOR} ".join(sw.buffers))
        _set_text(self.sweep_c_load, _list_text(sw.c_load_f, FARAD))

    def _sig_limits(self):
        ch = self._project_channel()
        return (self._draft is not None, ch.name if ch else None)

    def _sync_limits(self) -> None:
        ch = self._project_channel()
        if ch is not None:
            for key, edit in self.limit_fields.items():
                _show(edit, getattr(ch.limits, key))
        options, default = self._win.project.si.options, SiOptions()
        for key, edit in self.option_fields.items():
            value = getattr(options, key)
            _show(edit, None if value == getattr(default, key) else value)

    # ------------------------------------------------------------------ Channel tab
    def _fill_channel(self) -> None:
        layout = self._tab_layouts["Channel"]
        row = QHBoxLayout()
        row.addWidget(QLabel("Channel"))
        self.channel_box = QComboBox()
        for name in self.channel_names():
            self.channel_box.addItem(name, name)
        self.channel_box.setCurrentIndex(-1 if self._draft is not None else
                                         self.channel_box.findData(self.current_channel()))
        self.channel_box.currentIndexChanged.connect(
            lambda i: not self._building and self.choose_channel(self.channel_box.itemData(i)))
        row.addWidget(self.channel_box, 1)
        self.remove_button = QPushButton("Remove")
        self.remove_button.setToolTip("Remove this channel from the project")
        self.remove_button.setEnabled(self._draft is None and bool(self.current_channel()))
        self.remove_button.clicked.connect(self.remove_channel)
        row.addWidget(self.remove_button)
        layout.addLayout(row)
        head = QHBoxLayout()
        self.new_label = _muted("")
        head.addWidget(self.new_label, 1)
        self.new_button = QPushButton("New channel")
        self.new_button.clicked.connect(lambda: self.new_channel())
        head.addWidget(self.new_button)
        layout.addLayout(head)
        self._fill_channel_head()
        ch = self._shown()
        if ch is None:
            layout.addWidget(_muted("No channel yet: choose a signal net in the Nets list, then New "
                                    "channel."))
            return
        doc = self._proposal if self._draft is not None else None
        layout.addWidget(_muted(("New channel, not in the project yet: Add to project writes it, confirmed "
                                 "only where ticked." if not self._replaces else
                                 f"Proposed again for {self._replaces}: Add to project replaces it.")
                                if self._draft is not None else EDITS_GO_TO_PROJECT))
        grid = QGridLayout()
        grid.setColumnStretch(1, 1)
        r = 0
        grid.addWidget(QLabel("Name"), r, 0)
        self.name_edit = QLineEdit(ch.name)
        self.name_edit.editingFinished.connect(self._name_edited)
        grid.addWidget(self.name_edit, r, 1, 1, 3)
        r += 1
        # the driver: chosen from the net's pins
        grid.addWidget(QLabel("Driver"), r, 0)
        self.driver_box = _combo([(f"{pin} (driver candidate)" if cand else pin, pin)
                                  for pin, cand in driver_choices(doc, ch)],
                                 ch.driver.pin if ch.driver else None)
        self.driver_box.setToolTip("The driver pin, from the pins of the channel's nets (the proposal's "
                                   "candidates marked); another pin proposes the channel again from it")
        self.driver_box.currentIndexChanged.connect(self._driver_chosen)
        grid.addWidget(self.driver_box, r, 1, 1, 2)
        self.driver_tick = QCheckBox("confirmed")
        self.driver_tick.setChecked(bool(ch.driver and ch.driver.confirmed))
        self.driver_tick.setEnabled(ch.driver is not None)
        self.driver_tick.toggled.connect(self._driver_ticked)
        grid.addWidget(self.driver_tick, r, 3)
        r += 1
        for rec in ch.receivers:
            grid.addWidget(QLabel("Receiver"), r, 0)
            grid.addWidget(QLabel(rec.pin), r, 1, 1, 2)
            box = QCheckBox("confirmed")
            box.setChecked(rec.confirmed)
            box.toggled.connect(lambda on, pin=rec.pin: self._receiver_ticked(pin, on))
            self.receiver_ticks[rec.pin] = box
            grid.addWidget(box, r, 3)
            r += 1
        doc_parts = (doc or {}).get("series_parts", []) + (doc or {}).get("shunt_parts", [])
        parts = {p["ref"]: p for p in doc_parts}
        for role, items in (("series", ch.series_parts), ("shunt", ch.shunt_parts)):
            for ref, part in items.items():
                r = self._part_row(grid, r, role, ref, part, parts.get(ref, {}))
        overlaps = {(ref["layer"], n["net"]): n for ref in (doc or {}).get("references", [])
                    for n in ref["nets"]}
        for layer, refs in _refs_by_layer(ch.reference_nets).items():
            for ref in refs:
                info = overlaps.get((layer, ref.net))
                where = f" on {layer}" if layer else " (every layer)"
                text = f"{ref.net}{where}"
                if info is not None:
                    text += f": {info['kind']}, {info['overlap_length_mm']:.4g} mm under the line"
                grid.addWidget(QLabel("Reference"), r, 0)
                label = QLabel(text)
                label.setWordWrap(True)
                grid.addWidget(label, r, 1, 1, 2)
                box = QCheckBox("confirmed")
                box.setChecked(ref.confirmed)
                box.toggled.connect(lambda on, key=(layer, ref.net): self._reference_ticked(key, on))
                self.ref_ticks[(layer, ref.net)] = box
                grid.addWidget(box, r, 3)
                r += 1
        layout.addLayout(grid)
        issues = sorted((doc or {}).get("issues", []), key=lambda i: SEVERITY_ORDER.get(i["severity"], 9))
        if issues:
            layout.addWidget(QLabel("Issues"))
        for issue in issues:
            label = QLabel(f"{issue['severity']}: {issue['message']}")
            label.setWordWrap(True)
            if issue["severity"] == "error":
                label.setProperty("role", "fail")
            elif issue["severity"] in ("ambiguity", "warning"):
                label.setProperty("role", "warning")
            self.issue_labels.append(label)
            layout.addWidget(label)
        if self._draft is not None:
            buttons = QHBoxLayout()
            self.add_button = QPushButton("Add to project")
            self.add_button.clicked.connect(self.add_to_project)
            discard = QPushButton("Discard")
            discard.clicked.connect(self.discard_draft)
            buttons.addWidget(self.add_button)
            buttons.addWidget(discard)
            buttons.addStretch(1)
            layout.addLayout(buttons)

    def _fill_channel_head(self) -> None:
        net = self._net
        if not hasattr(self, "new_label"):
            return
        try:
            self.new_label.setText(f"New channel from the net chosen in the Nets list: {net}" if net else
                                   "New channel: choose its signal net in the Nets list first")
            self.new_button.setEnabled(bool(net) and getattr(self._win, "board", None) is not None)
        except RuntimeError:                         # the label was rebuilt
            pass

    def _part_row(self, grid: QGridLayout, r: int, role: str, ref: str, part: SiPartValue,
                  info: Dict[str, Any]) -> int:
        kind = info.get("kind", "")
        grid.addWidget(QLabel(f"{role.capitalize()} part"), r, 0)
        source = QLabel(f"{ref}" + (f" ({kind.replace('_', ' ')})" if kind else "")
                        + f", Value {part.from_value or '-'}")
        source.setWordWrap(True)
        self.part_from[ref] = source
        grid.addWidget(source, r, 1, 1, 3)
        r += 1
        key = self._part_key_choice.get((self._shown().name, ref), _part_key(part, kind))
        keys = _combo([(VALUE_UNITS[k].symbol, k) for k in VALUE_KEYS], key)
        keys.setToolTip("What the value is: a resistance (Ω), a capacitance (F) or an inductance (H)")
        keys.currentIndexChanged.connect(lambda _i, ref=ref, box=keys:
                                         self._part_key_chosen(ref, box.currentData()))
        self.part_keys[ref] = keys
        grid.addWidget(keys, r, 0)
        edit = UnitEdit(VALUE_UNITS[key] if key else PLAIN, lo=0.0,
                        placeholderText="the value the channel uses")
        edit.set_value(_part_value(part))
        edit.setEnabled(key is not None)
        edit.editingFinished.connect(lambda ref=ref, e=edit: self._part_value_edited(ref, e))
        self.part_values[ref] = edit
        grid.addWidget(edit, r, 1)
        if role == "shunt":
            rail = UnitEdit(VOLT, placeholderText="rail V (not a reference net)")
            rail.set_value(part.rail_v)
            rail.editingFinished.connect(lambda ref=ref, e=rail: self._rail_edited(ref, e))
            self.rail_values[ref] = rail
            grid.addWidget(rail, r, 2)
        box = QCheckBox("confirmed")
        box.setChecked(part.confirmed)
        box.setEnabled(_part_value(part) is not None)
        box.toggled.connect(lambda on, ref=ref: self._part_ticked(ref, on))
        self.part_ticks[ref] = box
        grid.addWidget(box, r, 3)
        return r + 1

    @staticmethod
    def _parts_of(ch: SiChannel, ref: str) -> str:
        return "series_parts" if ref in ch.series_parts else "shunt_parts"

    def _with_part(self, ch: SiChannel, ref: str, part: SiPartValue) -> SiChannel:
        attr = self._parts_of(ch, ref)
        parts = dict(getattr(ch, attr))
        parts[ref] = part
        return dataclasses.replace(ch, **{attr: parts})

    def _part_value_edited(self, ref: str, edit: UnitEdit) -> None:
        if self._building:
            return
        ch = self._shown()
        part = getattr(ch, self._parts_of(ch, ref)).get(ref) if ch else None
        key = self.part_keys[ref].currentData()
        if part is None or key is None:
            return
        value = edit.value()
        if value == getattr(part, key) and all(getattr(part, k) is None for k in VALUE_KEYS if k != key):
            return                                   # unchanged: the tick stays
        values = {k: (value if k == key else None) for k in VALUE_KEYS}
        new = dataclasses.replace(part, confirmed=False, **values)
        self._edit_channel(lambda c: self._with_part(c, ref, new), f"{ref}: value edited, not confirmed")

    def _part_key_chosen(self, ref: str, key: Optional[str]) -> None:
        if self._building:
            return
        ch = self._shown()
        part = getattr(ch, self._parts_of(ch, ref)).get(ref) if ch else None
        if part is None:
            return
        self._part_key_choice[(ch.name, ref)] = key
        if _part_value(part) is None or _part_key(part, "") == key:
            self.refresh()                           # the field in the unit chosen
            return
        new = dataclasses.replace(part, confirmed=False, **{k: None for k in VALUE_KEYS})
        self._edit_channel(lambda c: self._with_part(c, ref, new), f"{ref}: enter its value")

    def _rail_edited(self, ref: str, edit: UnitEdit) -> None:
        if self._building:
            return
        ch = self._shown()
        part = ch.shunt_parts.get(ref) if ch else None
        if part is None or edit.value() == part.rail_v:
            return
        new = dataclasses.replace(part, rail_v=edit.value(), confirmed=False)
        self._edit_channel(lambda c: self._with_part(c, ref, new),
                           f"{ref}: rail voltage edited, not confirmed")

    def _part_ticked(self, ref: str, on: bool) -> None:
        if self._building:
            return
        ch = self._shown()
        part = getattr(ch, self._parts_of(ch, ref)).get(ref) if ch else None
        if part is not None and part.confirmed != on:
            self._edit_channel(lambda c: self._with_part(c, ref, dataclasses.replace(part, confirmed=on)))

    def _reference_ticked(self, key: Tuple[str, str], on: bool) -> None:
        if self._building:
            return
        layer, net = key
        def change(c: SiChannel) -> SiChannel:
            def one(items):
                return [SiReferenceNet(r.net, on) if r.net == net else r for r in items]
            refs = c.reference_nets
            if isinstance(refs, dict):
                refs = {k: (one(v) if k == layer else list(v)) for k, v in refs.items()}
            else:
                refs = one(refs)
            return dataclasses.replace(c, reference_nets=refs)
        self._edit_channel(change)

    def _driver_ticked(self, on: bool) -> None:
        if self._building:
            return
        ch = self._shown()
        if ch is not None and ch.driver is not None and ch.driver.confirmed != on:
            self._edit_channel(lambda c: dataclasses.replace(
                c, driver=dataclasses.replace(c.driver, confirmed=on)))

    def _receiver_ticked(self, pin: str, on: bool) -> None:
        if self._building:
            return
        self._edit_channel(lambda c: dataclasses.replace(c, receivers=[
            dataclasses.replace(r, confirmed=on) if r.pin == pin else r for r in c.receivers]))

    def _driver_chosen(self, _index: int) -> None:
        if self._building:
            return
        pin = self.driver_box.currentData()
        if pin:
            self.set_driver(pin)

    def _name_edited(self) -> None:
        if self._building:
            return
        ch = self._shown()
        name = self.name_edit.text().strip()
        if ch is None or name == ch.name:
            return
        self._edit_channel(lambda c: dataclasses.replace(c, name=name), f"Renamed {name}")

    # ------------------------------------------------------------------ Models tab
    def _library_files(self) -> List[Dict[str, Any]]:
        if self._library is None:
            try:
                from coppernicus.service import ibis as IB
                self._library = IB.list_ibis()
            except ServiceError as e:
                self._library = {"files": [], "warnings": [e.message], "error": e}
        return self._library["files"]

    def _inspect(self, row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        sha = row["sha256"]
        if sha not in self._inspected:
            from coppernicus.service import ibis as IB
            try:
                self._inspected[sha] = IB.ibis_inspect(row["name"], sha256=sha, library_only=True)
            except ServiceError as e:
                self._say(f"{row['name']}: {e.message}")
                return None
        return self._inspected[sha]

    def _library_problem(self, model: SiModel) -> Optional[str]:
        """Why a model's files cannot be used from the library ("not in your IBIS library" with the
        service's hint, or changed since it was imported); None when they are there, intact."""
        from coppernicus.service import errors as E
        from coppernicus.service.si import HINTS
        rows = {(f["name"], f["sha256"]): f for f in self._library_files()}
        refs = [model.ibis] + ([model.package_pkg] if model.package_pkg is not None else [])
        absent = [r for r in refs if (r.library, r.sha256) not in rows]
        if absent:
            return (f"{absent[0].library} {NOT_IN_LIBRARY} (or only another version of it): "
                    f"{HINTS[E.SI_IBIS_NOT_IN_LIBRARY]}")
        changed = [r for r in refs if rows[(r.library, r.sha256)].get("intact") is False]
        if changed:
            return next((w for w in self._library.get("warnings", []) if changed[0].library in w),
                        f"{changed[0].library} has changed since it was imported")
        return None

    @staticmethod
    def _file_keys(files: List[Dict[str, Any]]) -> Dict[str, Tuple[str, str]]:
        """Each library .ibs file as the file box names it (its name; with the start of its sha256 when the
        library holds the name more than once) -> (name, sha256)."""
        out: Dict[str, Tuple[str, str]] = {}
        for f in files:
            twice = sum(g["name"] == f["name"] for g in files) > 1
            out[f"{f['name']} ({f['sha256'][:12]})" if twice else f["name"]] = (f["name"], f["sha256"])
        return out

    def _fill_models(self) -> None:
        layout = self._tab_layouts["Models"]
        lib = QHBoxLayout()
        self.library_button = QPushButton("IBIS library…")
        self.library_button.clicked.connect(self.open_library)
        lib.addWidget(self.library_button)
        lib.addStretch(1)
        layout.addLayout(lib)
        ch = self._no_channel(layout)
        if ch is None:
            return
        ends: List[Tuple[str, Any]] = ([("driver", ch.driver)] if ch.driver is not None else [])
        ends += [("receiver", r) for r in ch.receivers]
        if not ends:
            layout.addWidget(_muted("The channel has no driver or receiver yet (Channel tab)."))
        for role, end in ends:
            layout.addWidget(self._end_group(ch, role, end))

    def _end_kind(self, ch: SiChannel, role: str, end) -> Optional[str]:
        if (ch.name, end.pin) in self._kinds:         # the user's latest choice, held or not yet
            return self._kinds[(ch.name, end.pin)]
        if end.model:
            return "ibis"
        if (end.simple is not None) if role == "driver" else (end.c_in_f is not None):
            return "simple"
        return None

    def _end_group(self, ch: SiChannel, role: str, end) -> QGroupBox:
        box = QGroupBox(f"{role.capitalize()} {end.pin}")
        form = QFormLayout(box)
        kind = self._end_kind(ch, role, end)
        kind_box = _combo((("Simple model", "simple"), ("IBIS model", "ibis")), kind)
        kind_box.currentIndexChanged.connect(lambda _i, pin=end.pin, b=kind_box, r=role:
                                             self._end_kind_chosen(r, pin, b.currentData()))
        self.end_kind[end.pin] = kind_box
        form.addRow("Model", kind_box)
        if kind == "simple":
            for key, label, unit, required in (SIMPLE_DRIVER if role == "driver" else SIMPLE_RECEIVER):
                edit = UnitEdit(unit, placeholderText="required" if required else "optional")
                typed = self._typed.get((ch.name, end.pin, key))
                held = (getattr(end.simple, key) if end.simple is not None else None) if role == "driver" \
                    else end.c_in_f
                if role == "driver" and key in ("v_low_v", "c_comp_f") and held == 0.0:
                    held = None                          # the defaults are not written: empty
                if typed is not None:
                    edit.setText(typed)
                else:
                    edit.set_value(held)
                edit.editingFinished.connect(lambda pin=end.pin, r=role: self._simple_edited(r, pin))
                self.simple_fields[(end.pin, key)] = edit
                form.addRow(f"{label} ({unit.shown or unit.symbol})", edit)
        elif kind == "ibis":
            self._ibis_rows(form, ch, role, end)
        if role == "receiver":
            self._threshold_rows(form, ch, end, kind)
        return box

    def _ibis_rows(self, form: QFormLayout, ch: SiChannel, role: str, end) -> None:
        si = self._win.project.si
        model = si.model(end.model) if end.model else None
        files = [f for f in self._library_files() if f.get("kind") == "ibs"]
        choice = self._ibis_choice.get((ch.name, end.pin), {})
        held_ref = (model.ibis.library, model.ibis.sha256) if model is not None else None
        current = choice.get("file") or held_ref
        keys = self._file_keys(files)
        items = [(key, key) for key in keys]
        if held_ref is not None and held_ref not in keys.values():
            keys[f"{model.ibis.library} ({NOT_IN_LIBRARY})"] = held_ref
            missing = f"{model.ibis.library} ({NOT_IN_LIBRARY})"
            items.append((missing, missing))
        current_key = next((k for k, ref in keys.items() if ref == current), None)
        file_box = _combo(items, current_key)
        file_box.currentIndexChanged.connect(lambda _i, pin=end.pin, b=file_box, r=role, k=keys:
                                             self._ibis_file_chosen(r, pin, k.get(b.currentData())))
        self.ibis_file[end.pin] = file_box
        form.addRow("IBIS file", file_box)
        if current is not None and current != held_ref:
            form.addRow(_muted("Not held yet: choose the buffer; the end keeps its current model until "
                               "then."))
        problem = self._library_problem(model) if model is not None and current == held_ref else None
        note = _muted(problem or "")
        note.setVisible(bool(problem))
        self.library_notes[end.pin] = note
        imp = QPushButton("Import…")
        imp.setVisible(bool(problem))
        imp.clicked.connect(self._import_dialog)
        self.import_buttons[end.pin] = imp
        form.addRow(note)
        form.addRow("", imp)
        row = next((f for f in files if (f["name"], f["sha256"]) == current), None)
        report = self._inspect(row) if row is not None else None
        components = [c["name"] for c in report["components"]] if report else []
        component = choice.get("component") or (model.component if model is not None and current == held_ref
                                                else None)
        if len(components) > 1:
            comp_box = _combo([(c, c) for c in components], component)
            comp_box.currentIndexChanged.connect(lambda _i, pin=end.pin, b=comp_box, r=role:
                                                 self._ibis_component_chosen(r, pin, b.currentData()))
            self.ibis_component[end.pin] = comp_box
            form.addRow("Component", comp_box)
        buffers = ([(m["name"], m["name"]) for m in report["models"]]
                   + [(f"{s['name']} (model selector)", s["name"]) for s in report["model_selectors"]]) \
            if report else ([(end.buffer, end.buffer)] if end.buffer else [])
        buffer_box = _combo(buffers, end.buffer if current == held_ref and end.buffer else None)
        buffer_box.currentIndexChanged.connect(lambda _i, pin=end.pin, b=buffer_box, r=role:
                                               self._ibis_buffer_chosen(r, pin, b.currentData()))
        self.ibis_buffer[end.pin] = buffer_box
        form.addRow("Buffer", buffer_box)
        if role == "driver":
            corners = QHBoxLayout()
            for corner in SI_CORNERS:
                tick = QCheckBox(corner)
                tick.setChecked(corner in end.corners)
                tick.setEnabled(bool(end.model))
                tick.toggled.connect(lambda _on: self._corners_ticked())
                self.corner_ticks[corner] = tick
                corners.addWidget(tick)
            corners.addStretch(1)
            form.addRow("Corners", corners)

    def _threshold_rows(self, form: QFormLayout, ch: SiChannel, end: SiReceiver, kind: Optional[str]) -> None:
        th = end.thresholds
        source = self._threshold_source(ch, end)
        box = _combo([(text, key) for key, text in THRESHOLD_SOURCES], source)
        box.model().item(box.findData("ibis")).setEnabled(bool(end.model))
        box.currentIndexChanged.connect(lambda _i, pin=end.pin, b=box:
                                        self._threshold_source_chosen(pin, b.currentData()))
        self.threshold_source[end.pin] = box
        form.addRow("Thresholds", box)
        if source is None:
            form.addRow(_muted("Not set: not judged (an IBIS receiver is judged against its model's Vinl and "
                               "Vinh once that is chosen)."))
        elif source == "preset":
            preset = _combo([(p, p) for p in SI_THRESHOLD_PRESETS], th.preset if th is not None else None)
            preset.currentIndexChanged.connect(lambda _i, pin=end.pin, b=preset:
                                               self._preset_chosen(pin, b.currentData()))
            self.threshold_preset[end.pin] = preset
            form.addRow("Preset", preset)
        elif source == "own":
            for key, label in (("vinl_v", "Vinl"), ("vinh_v", "Vinh")):
                edit = UnitEdit(VOLT, placeholderText="required")
                typed = self._typed.get((ch.name, end.pin, key))
                if typed is not None:
                    edit.setText(typed)
                else:
                    edit.set_value(getattr(th, key) if th is not None else None)
                edit.editingFinished.connect(lambda pin=end.pin: self._own_thresholds_edited(pin))
                self.threshold_values[(end.pin, key)] = edit
                form.addRow(f"{label} (V)", edit)

    def _with_end(self, ch: SiChannel, pin: str, change: Callable[[Any], Any]) -> SiChannel:
        if ch.driver is not None and ch.driver.pin == pin:
            return dataclasses.replace(ch, driver=change(ch.driver))
        return dataclasses.replace(ch, receivers=[change(r) if r.pin == pin else r for r in ch.receivers])

    def _end_kind_chosen(self, role: str, pin: str, kind: Optional[str]) -> None:
        if self._building:
            return
        ch = self._project_channel()
        if ch is None:
            return
        self._kinds[(ch.name, pin)] = kind
        if kind is None:                             # no model: the end's model cleared
            def clear(end):
                if role == "driver":
                    return dataclasses.replace(end, model="", buffer="", simple=None, corners=SI_CORNERS)
                return dataclasses.replace(end, model="", buffer="", c_in_f=None)
            self._edit_project_channel(lambda c: self._with_end(c, pin, clear), f"{pin}: no model")
            return
        self.refresh()                               # the fields of the kind chosen; held once complete

    def _simple_edited(self, role: str, pin: str) -> None:
        if self._building:
            return
        ch = self._project_channel()
        if ch is None:
            return
        spec = SIMPLE_DRIVER if role == "driver" else SIMPLE_RECEIVER
        values: Dict[str, Optional[float]] = {}
        for key, _label, _unit, _required in spec:
            edit = self.simple_fields[(pin, key)]
            self._typed[(ch.name, pin, key)] = edit.text()
            values[key] = edit.value()
        missing = [label for key, label, _u, required in spec if required and values[key] is None]
        if missing:
            verb = "is" if len(missing) == 1 else "are"
            self._say(f"{pin}: the simple model is held once {', '.join(missing)} {verb} entered")
            return
        if role == "driver":
            simple = SiSimpleDriver(values["r_out_ohm"], values["v_high_v"], values["edge_10_90_s"],
                                    values["v_low_v"] or 0.0, values["c_comp_f"] or 0.0)
            change = lambda end: dataclasses.replace(end, model="", buffer="", simple=simple,  # noqa: E731
                                                     corners=SI_CORNERS)
        else:
            change = lambda end: dataclasses.replace(end, model="", buffer="", c_in_f=values["c_in_f"])  # noqa: E731
        if self._edit_project_channel(lambda c: self._with_end(c, pin, change), f"{pin}: simple model"):
            for key, *_ in spec:
                self._typed.pop((ch.name, pin, key), None)
            self.refresh()

    def _ibis_file_chosen(self, role: str, pin: str, file) -> None:
        if self._building:
            return
        self._ibis_choice[(self.current_channel(), pin)] = {"file": file}
        self._kinds[(self.current_channel(), pin)] = "ibis"
        self.refresh()

    def _ibis_component_chosen(self, role: str, pin: str, component) -> None:
        if self._building:
            return
        key = (self.current_channel(), pin)
        self._ibis_choice.setdefault(key, {})["component"] = component
        self.refresh()

    def _model_for(self, file: Tuple[str, str], component: Optional[str]) -> Tuple[SiModel, bool]:
        """The si.models entry of the library file ``file`` (name, sha256) and ``component``: the
        project's when it has one, else a new one (its package model and .pkg as inspect finds them,
        named like the component). (entry, new)."""
        si = self._win.project.si
        ref = IbisFileRef(*file)
        row = next(f for f in self._library_files() if (f["name"], f["sha256"]) == file)
        report = self._inspect(row)
        if report is None:
            raise ValueError(f"{file[0]} cannot be read from the IBIS library")
        comps = report["components"]
        comp = next((c for c in comps if c["name"] == component), comps[0] if len(comps) == 1 else None)
        if comp is None:
            raise ValueError(f"{file[0]}: choose its component")
        for m in si.models:
            if m.ibis == ref and m.component in (comp["name"], ""):
                return m, False
        package_model, pkg = "", None
        if comp.get("package_model"):
            pf = next((p for p in report["package_files"] if p["name"] == comp.get("package_model_file")),
                      None)
            if pf is not None:
                package_model, pkg = comp["package_model"], IbisFileRef(pf["name"], pf["sha256"])
            elif comp["package_model"] in [p["name"] for p in report["package_models"]]:
                package_model = comp["package_model"]
        names = {m.name for m in si.models}
        name, k = comp["name"], 2
        while name in names:
            name, k = f"{comp['name']}_{k}", k + 1
        return SiModel(name, ref, comp["name"], package_model, pkg), True

    def _ibis_buffer_chosen(self, role: str, pin: str, buffer: Optional[str]) -> None:
        if self._building or not buffer:
            return
        ch = self._project_channel()
        if ch is None:
            return
        end = ch.driver if role == "driver" else next(r for r in ch.receivers if r.pin == pin)
        choice = self._ibis_choice.get((ch.name, pin), {})
        si = self._win.project.si
        held = si.model(end.model) if end.model else None
        file = choice.get("file") or ((held.ibis.library, held.ibis.sha256) if held is not None else None)
        if file is None:
            return
        try:
            same = held is not None and (held.ibis.library, held.ibis.sha256) == file
            if same and not choice.get("component"):
                model, new = held, False
            else:
                model, new = self._model_for(file, choice.get("component"))
        except (ValueError, StopIteration) as e:
            self._say(f"Not applied: {e}")
            return
        if role == "driver":
            change = lambda e: dataclasses.replace(e, model=model.name, buffer=buffer, simple=None)  # noqa: E731
        else:
            change = lambda e: dataclasses.replace(e, model=model.name, buffer=buffer, c_in_f=None)  # noqa: E731
        index = next(i for i, c in enumerate(si.channels) if c.name == ch.name)
        channels = list(si.channels)
        channels[index] = self._with_end(ch, pin, change)
        models = list(si.models) + ([model] if new else [])
        if self._commit(dataclasses.replace(si, models=models, channels=channels),
                        f"{pin}: {model.name} {buffer}"):
            self._ibis_choice.pop((ch.name, pin), None)
            self.refresh()

    def _corners_ticked(self) -> None:
        if self._building:
            return
        corners = tuple(c for c in SI_CORNERS if self.corner_ticks[c].isChecked())
        self._edit_project_channel(lambda c: dataclasses.replace(
            c, driver=dataclasses.replace(c.driver, corners=corners)), f"Corners: {', '.join(corners)}")

    def _threshold_source_chosen(self, pin: str, source: Optional[str]) -> None:
        if self._building:
            return
        ch = self._project_channel()
        if ch is None:
            return
        self._kinds[(ch.name, pin, "thresholds")] = source
        rec = next(r for r in ch.receivers if r.pin == pin)
        if rec.thresholds is not None and not (source == "preset" and rec.thresholds.preset) \
                and not (source == "own" and not rec.thresholds.preset):
            self._edit_project_channel(lambda c: self._with_end(
                c, pin, lambda e: dataclasses.replace(e, thresholds=None)), f"{pin}: thresholds cleared")
            return
        self.refresh()

    def _preset_chosen(self, pin: str, preset: Optional[str]) -> None:
        if self._building:
            return
        th = SiThresholds(preset=preset) if preset else None
        self._edit_project_channel(lambda c: self._with_end(
            c, pin, lambda e: dataclasses.replace(e, thresholds=th)),
            f"{pin}: thresholds {preset or 'cleared'}")

    def _own_thresholds_edited(self, pin: str) -> None:
        if self._building:
            return
        ch = self._project_channel()
        if ch is None:
            return
        values = {}
        for key in ("vinl_v", "vinh_v"):
            edit = self.threshold_values[(pin, key)]
            self._typed[(ch.name, pin, key)] = edit.text()
            values[key] = edit.value()
        if None in values.values():
            self._say(f"{pin}: the thresholds are held once Vinl and Vinh are both entered")
            return
        th = SiThresholds(vinl_v=values["vinl_v"], vinh_v=values["vinh_v"])
        if self._edit_project_channel(lambda c: self._with_end(
                c, pin, lambda e: dataclasses.replace(e, thresholds=th)), f"{pin}: your own thresholds"):
            for key in ("vinl_v", "vinh_v"):
                self._typed.pop((ch.name, pin, key), None)
            self.refresh()

    def open_library(self):
        """The IBIS library window (one per panel)."""
        from coppernicus.app.ibis_window import IbisWindow
        if self.ibis_window is None:
            self.ibis_window = IbisWindow(self._win)
            self.ibis_window.library_changed.connect(self.library_changed)
        else:
            self.ibis_window.refresh()
        self.ibis_window.show()
        self.ibis_window.raise_()
        return self.ibis_window

    def library_changed(self) -> None:
        """The library changed (an import, another folder): read it again; a result that said a model file
        was not in it is stale (the controller)."""
        self._library = None
        self._inspected.clear()
        self._win.si.library_changed()
        self.refresh()
        if self.missing_dialog is not None:
            self.missing_dialog.library_changed()

    def _file_missing(self, job: str, channels) -> None:
        """A run stopped by a model file not in the library: ask for it (``ibis_missing``); "" ends the
        question."""
        from coppernicus.app import ibis_missing as IM
        if self.missing_dialog is not None:
            self.missing_dialog.reject()                  # _question_over drops it
        project = self._win.project
        refs = IM.absent(project, IM.files_of(project, job, channels)) if job else []
        if refs:
            self.missing_dialog = IM.MissingIbisDialog(self, self._win, refs)
            self.missing_dialog.finished.connect(self._question_over)
            self.missing_dialog.show()
            self.missing_dialog.raise_()

    def _question_over(self) -> None:
        if self.missing_dialog is not None:
            self.missing_dialog.deleteLater()
            self.missing_dialog = None

    def import_ibis_file(self, path: str) -> Optional[Dict[str, Any]]:
        """Import ``path`` into the IBIS library (the Import button's, after its file dialog)."""
        from coppernicus.app.ibis_window import error_text
        from coppernicus.service import ibis as IB
        try:
            doc = IB.import_ibis(path)
        except ServiceError as e:
            self._say(f"Not imported: {error_text(e)}")
            return None
        self.library_changed()
        self._say("; ".join(f"{f['name']}: {f['status']}" for f in doc["files"]))
        self.setup_changed.emit()                # a channel's model may be usable now
        return doc

    def _import_dialog(self) -> None:
        from coppernicus.app.ibis_window import IBIS_FILTER
        path, _ = QFileDialog.getOpenFileName(self._win, "Import an IBIS file", "", IBIS_FILTER)
        if path:
            self.import_ibis_file(path)

    # ------------------------------------------------------------------ Stimulus tab
    def _fill_stimulus(self) -> None:
        layout = self._tab_layouts["Stimulus"]
        ch = self._no_channel(layout)
        if ch is None:
            self.stimulus_kind = _combo([])
            return
        st = ch.stimulus
        typed_kind = self._kinds.get((ch.name, "stimulus"))
        kind = typed_kind if typed_kind is not None else (st.kind if st is not None else None)
        form = QFormLayout()
        self.stimulus_kind = _combo([(k, k) for k in SI_STIMULUS_KINDS], kind)
        self.stimulus_kind.currentIndexChanged.connect(lambda _i: self._stimulus_kind_chosen())
        form.addRow("Kind", self.stimulus_kind)
        if kind is not None:
            held = _stimulus_mapping(st) if st is not None and st.kind == kind else {}
            for key in SI_STIMULUS_KINDS[kind]:
                label, how = STIMULUS_FIELDS[key]
                if how == "order":
                    edit = _combo([(str(o), o) for o in SI_PRBS_ORDERS], held.get(key))
                    edit.currentIndexChanged.connect(lambda _i: self._stimulus_edited())
                    self.stimulus_fields[key] = edit
                    form.addRow(label, edit)
                    continue
                edit = UnitEdit(how) if isinstance(how, Unit) else QLineEdit()
                typed = self._typed.get((ch.name, "stimulus", kind, key))
                if typed is not None:
                    edit.setText(typed)
                elif key in held:
                    value = held[key]
                    if isinstance(edit, UnitEdit):
                        edit.set_value(value)
                    elif how == "times":
                        edit.setText(_list_text(value, SECOND))
                    elif how == "fractions":
                        edit.setText(_list_text(value, PLAIN))
                    else:
                        edit.setText(str(value))
                placeholder = STIMULUS_DEFAULTS.get(key)
                examples = {"bits": "e.g. 127 (the length)" if kind == "prbs" else "e.g. 0110",
                            "times": "e.g. 0; 1n; 2n", "fractions": "e.g. 0; 1; 1"}
                edit.setPlaceholderText(f"{placeholder} (default)" if placeholder else examples.get(how, ""))
                edit.editingFinished.connect(self._stimulus_edited)
                self.stimulus_fields[key] = edit
                unit = f" ({how.shown or how.symbol})" if isinstance(how, Unit) and how.symbol else \
                    (" (s)" if how == "times" else "")
                form.addRow(f"{label}{unit}", edit)
        layout.addLayout(form)
        if kind is not None and (st is None or st.kind != kind):
            held_text = f"the {st.kind} stimulus" if st is not None else "no stimulus"
            layout.addWidget(_muted(f"Not held yet: the channel keeps {held_text} until this one is "
                                    "complete."))
        layout.addWidget(_muted("Checked as the project file is: a stimulus is held once it is complete."))

    def _stimulus_kind_chosen(self) -> None:
        if self._building:
            return
        ch = self._project_channel()
        if ch is None:
            return
        kind = self.stimulus_kind.currentData()
        self._kinds[(ch.name, "stimulus")] = kind
        if kind is None:
            self._edit_project_channel(lambda c: dataclasses.replace(c, stimulus=None), "No stimulus")
            return
        self.refresh()
        self._stimulus_edited()

    def _stimulus_edited(self) -> None:
        if self._building:
            return
        ch = self._project_channel()
        kind = self.stimulus_kind.currentData()
        if ch is None or kind is None:
            return
        mapping: Dict[str, Any] = {"kind": kind}
        try:
            for key, edit in self.stimulus_fields.items():
                _label, how = STIMULUS_FIELDS[key]
                if isinstance(edit, QComboBox):
                    if edit.currentData() is not None:
                        mapping[key] = edit.currentData()
                    continue
                self._typed[(ch.name, "stimulus", kind, key)] = edit.text()
                text = edit.text().strip()
                if not text:
                    continue
                if isinstance(how, Unit):
                    mapping[key] = edit.value() if isinstance(edit, UnitEdit) and edit.hasAcceptableInput() \
                        else how.parse(text)
                elif how == "int":
                    mapping[key] = int(text) if text.lstrip("+-").isdigit() else text
                elif how == "bits":
                    mapping[key] = text
                elif how == "times":
                    mapping[key] = _list_values(text, SECOND)
                elif how == "fractions":
                    mapping[key] = _list_values(text, PLAIN)
            if kind == "prbs" and "bits" in mapping:
                mapping["bits"] = int(mapping["bits"]) if str(mapping["bits"]).isdigit() else mapping["bits"]
            stimulus = check_si_stimulus(mapping, f"si channel {ch.name}")
        except ValueError as e:
            self._say(f"Stimulus not held yet: {e}")
            return
        if ch.stimulus == stimulus:
            return
        if self._edit_project_channel(lambda c: dataclasses.replace(c, stimulus=stimulus),
                                      f"Stimulus: {kind}"):
            for key in list(self._typed):
                if key[:3] == (ch.name, "stimulus", kind):
                    self._typed.pop(key)
            self._kinds.pop((ch.name, "stimulus"), None)
            self.refresh()

    # ------------------------------------------------------------------ Sweep tab
    def _fill_sweep(self) -> None:
        layout = self._tab_layouts["Sweep"]
        ch = self._no_channel(layout)
        if ch is not None:
            sw = ch.sweep
            form = QFormLayout()
            corners = QHBoxLayout()
            for corner in SI_CORNERS:
                tick = QCheckBox(corner)
                tick.setChecked(sw.corners is not None and corner in sw.corners)
                tick.toggled.connect(lambda _on: self._sweep_corners_ticked())
                self.sweep_corners[corner] = tick
                corners.addWidget(tick)
            corners.addStretch(1)
            form.addRow("IBIS corners", corners)
            for ref in ch.series_parts:
                edit = QLineEdit(_list_text(sw.series_r_ohm.get(ref, []), OHM))
                edit.setPlaceholderText("e.g. 0; 22; 33")
                edit.editingFinished.connect(lambda ref=ref, e=edit: self._sweep_list_edited(
                    "series_r_ohm", e, OHM, ref))
                self.sweep_series[ref] = edit
                form.addRow(f"{ref} values (Ω)", edit)
            self.sweep_buffers = QLineEdit(f"{LIST_SEPARATOR} ".join(sw.buffers))
            self.sweep_buffers.setPlaceholderText("IBIS buffer names, ; between them")
            self.sweep_buffers.editingFinished.connect(self._sweep_buffers_edited)
            form.addRow("Driver buffers", self.sweep_buffers)
            self.sweep_c_load = QLineEdit(_list_text(sw.c_load_f, FARAD))
            self.sweep_c_load.setPlaceholderText("e.g. 1p; 2p; 5p")
            self.sweep_c_load.editingFinished.connect(lambda: self._sweep_list_edited(
                "c_load_f", self.sweep_c_load, FARAD))
            form.addRow("Receiver load (F)", self.sweep_c_load)
            layout.addLayout(form)
            layout.addWidget(_muted("Each kind runs around the nominal channel, one value at a time; "
                                    "values separated by ;"))
        layout.addWidget(QLabel("Stackup variants (the project's, every channel)"))
        variants = _si_out(self._win.project.si).get("stackup_variants", [])
        self.variants_text = QPlainTextEdit(yaml.safe_dump(variants, sort_keys=False, allow_unicode=True)
                                            if variants else "")
        self.variants_text.setPlaceholderText("- name: thin_core\n  dielectrics:\n"
                                              "  - between: [F.Cu, In1.Cu]\n    thickness_mm: 0.1")
        self.variants_text.setMinimumHeight(120)
        layout.addWidget(self.variants_text)
        apply = QPushButton("Apply variants")
        apply.clicked.connect(self.apply_variants)
        layout.addWidget(apply)

    def _sweep_corners_ticked(self) -> None:
        if self._building:
            return
        corners = tuple(c for c in SI_CORNERS if self.sweep_corners[c].isChecked()) or None
        self._edit_project_channel(lambda c: dataclasses.replace(
            c, sweep=dataclasses.replace(c.sweep, corners=corners)), "Sweep corners")

    def _sweep_list_edited(self, key: str, edit: QLineEdit, unit: Unit, ref: Optional[str] = None) -> None:
        if self._building:
            return
        try:
            values = _list_values(edit.text(), unit)
        except ValueError as e:
            self._say(f"Not applied: {e}")
            self.refresh()
            return
        def change(c: SiChannel) -> SiChannel:
            sw = c.sweep
            if key == "series_r_ohm":
                series = dict(sw.series_r_ohm)
                if values:
                    series[ref] = values
                else:
                    series.pop(ref, None)
                return dataclasses.replace(c, sweep=dataclasses.replace(sw, series_r_ohm=series))
            return dataclasses.replace(c, sweep=dataclasses.replace(sw, c_load_f=values))
        ch = self._project_channel()
        if ch is not None and change(ch).sweep == ch.sweep:
            return
        self._edit_project_channel(change, f"Sweep {key}")

    def _sweep_buffers_edited(self) -> None:
        if self._building:
            return
        names = [b.strip() for b in self.sweep_buffers.text().split(LIST_SEPARATOR) if b.strip()]
        ch = self._project_channel()
        if ch is None or ch.sweep.buffers == names:
            return
        self._edit_project_channel(lambda c: dataclasses.replace(
            c, sweep=dataclasses.replace(c.sweep, buffers=names)), "Sweep buffers")

    def apply_variants(self) -> None:
        """Hold the stackup variants as written in their box (a YAML list, the project file's form)."""
        try:
            data = yaml.safe_load(self.variants_text.toPlainText()) or []
            variants = Project.from_dict({"si": {"stackup_variants": data}}).si.stackup_variants
        except (yaml.YAMLError, ProjectError) as e:
            self._say(f"Not applied: {reason(e) if isinstance(e, ProjectError) else e}")
            return
        if variants == self._win.project.si.stackup_variants:
            self._say("Stackup variants unchanged")
            return
        self._commit(dataclasses.replace(self._win.project.si, stackup_variants=variants),
                     f"{len(variants)} stackup variant{'s' if len(variants) != 1 else ''}")

    # ------------------------------------------------------------------ Limits tab
    def _fill_limits(self) -> None:
        layout = self._tab_layouts["Limits"]
        ch = self._no_channel(layout)
        if ch is not None:
            layout.addWidget(_muted("Each limit judges the channel only when you give it (none is assumed)."))
            form = QFormLayout()
            for key in SI_LIMIT_KEYS + SI_Z0_LIMIT_KEYS:
                unit = next(u for suffix, u in LIMIT_UNITS.items() if key.endswith(suffix))
                edit = UnitEdit(unit, placeholderText="no limit")
                edit.set_value(getattr(ch.limits, key))
                edit.editingFinished.connect(lambda key=key, e=edit: self._limit_edited(key, e))
                self.limit_fields[key] = edit
                form.addRow(f"{key} ({unit.symbol})", edit)
            layout.addLayout(form)
        layout.addWidget(QLabel("Options (the project's, every channel)"))
        options = self._win.project.si.options
        default = SiOptions()
        form = QFormLayout()
        for key, label, unit, _ in OPTION_FIELDS:
            base = getattr(default, key)
            if base is None:
                from coppernicus.engine.si.stackup import DEFAULT_WINDOW_H_FACTOR
                shown = (f"default: {DEFAULT_WINDOW_H_FACTOR} × the smallest gap to an adjacent copper "
                         "layer, per layer")
            else:
                shown = f"default: {unit.text(base)}" if unit.symbol else f"default: {base:g}"
            edit = UnitEdit(unit, placeholderText=shown)
            value = getattr(options, key)
            edit.set_value(None if value == base else value)
            edit.editingFinished.connect(lambda key=key, e=edit: self._option_edited(key, e))
            self.option_fields[key] = edit
            form.addRow(f"{label} ({unit.symbol})" if unit.symbol else label, edit)
        layout.addLayout(form)

    def _limit_edited(self, key: str, edit: UnitEdit) -> None:
        if self._building:
            return
        ch = self._project_channel()
        if ch is None or edit.value() == getattr(ch.limits, key):
            return
        value = edit.value()
        self._edit_project_channel(lambda c: dataclasses.replace(
            c, limits=dataclasses.replace(c.limits, **{key: value})),
            f"{key} {edit.text() or 'cleared'}")

    def _option_edited(self, key: str, edit: UnitEdit) -> None:
        if self._building:
            return
        si = self._win.project.si
        value = edit.value()
        if value is None:
            value = getattr(SiOptions(), key)
        if value == getattr(si.options, key):
            return
        self._commit(dataclasses.replace(si, options=dataclasses.replace(si.options, **{key: value})),
                     f"{key} {edit.text() or 'back to its default'}")


def _stimulus_mapping(st: SiStimulus) -> Dict[str, Any]:
    """A held stimulus as its fields show it: its kind's keys, the defaults (delay 0, duty 0.5, seed 1) left
    empty as the file leaves them."""
    from coppernicus.project import _si_stimulus_out
    out = dict(_si_stimulus_out(st))
    out.pop("kind", None)
    return out


