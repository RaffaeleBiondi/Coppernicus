"""The crosstalk service (0.7.0) with a fake engine: members and their confirmation, the run list, the
estimate and the budget, cancel, errors per group, files. The board and the channels are real (a synthetic
board of parallel lines); the ranking, circuits, transients and measurements are written numbers."""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pytest

from coppernicus import crosstalk_results as X
from coppernicus.engine import Cancelled
from coppernicus.engine import synthetic as SY
from coppernicus.engine.si.crosstalk import AggressorEstimate, AggressorRanking, AggressorSection, Drive
from coppernicus.project import Project, SiAggressor, SiCrosstalk, SiCrosstalkLimits, SiPair
from coppernicus.service import ServiceError
from coppernicus.service import si as S
from coppernicus.service import si_crosstalk as XT
from coppernicus.service import si_group as G
from coppernicus.si_verdicts import user_thresholds
from coppernicus.signal_integrity import SUPER_QUICK_DISCLAIMER

NETS = ("VIC", "AGG1", "AGG2", "AGG3")
HUGE = 10 ** 15


@pytest.fixture(scope="module")
def board_file(tmp_path_factory):
    return _parallel(tmp_path_factory.mktemp("board") / "parallel.kipi.json")


def _parallel(path):
    """The parallel F.Cu tracks NETS of 20 mm over a GND plane: U1.n -> U2.n, one net each."""
    b = SY.SyntheticBoard("si_parallel", SY.si_stackup())
    for k, net in enumerate(NETS):
        b.square_pad("U1", str(k + 1), net, 0.0, float(k), 0.4, value="DRIVER")
        b.square_pad("U2", str(k + 1), net, 20.0, float(k), 0.4, value="RECEIVER")
        b.track(net, SY.F, 0.2, (0.0, float(k)), (20.0, float(k)))
    SY._si_plane(b, SY.IN1, (-5.0, -5.0, 25.0, 9.0))
    SY.save_snapshot(b.snapshot(), path)
    return path


@pytest.fixture(autouse=True)
def _cache_in_tmp(tmp_path, monkeypatch):
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path / "cache"))


def _channel(k, net, **over):
    ch = {"name": net, "reference_nets": {"In1.Cu": [{"net": "GND", "confirmed": True}]},
          "driver": {"pin": f"U1.{k + 1}", "confirmed": True,
                     "simple": {"r_out_ohm": 20.0, "v_high_v": 3.3, "edge_10_90_s": 1e-10}},
          "receivers": [{"pin": f"U2.{k + 1}", "confirmed": True, "simple": {"c_in_f": 0.0},
                         "thresholds": {"vinl_v": 0.8, "vinh_v": 2.0}}]}
    ch.update(over)
    return ch


def _config(name="G", **kw):
    return SiCrosstalk(name, kw.pop("victim", "VIC"), **kw)


@pytest.fixture
def project(board_file, tmp_path):
    def make(*groups, channels=None, options=None):
        si = {"channels": channels or [_channel(k, n) for k, n in enumerate(NETS)]}
        if options:
            si["options"] = options
        p = Project.from_dict({"board": str(board_file), "si": si}, tmp_path / "p.coppernicus.yml")
        p.si.crosstalk = list(groups) or [_config()]
        return p
    return make


class Fake:
    """The engine's side on written numbers: the peak of every run, and what was called."""

    def __init__(self):
        self.peak_v, self.runs, self.prepared, self.exceeds = 0.2, [], [], False
        self.states = {}                               # net -> its state, else simulated
        self.lines = {}                                # aggressor -> the nets between it and the victim
        self.more = {}                                 # further fields of the prepared group
        self.fail = None                               # group -> the exception its transients raise

    def estimate(self, ctx, plan):
        return {"text": "3 cuts", "total_to_solve_count": 3, "time_s": 1.0}

    def rank(self, ctx, plan):
        by_net = {n: c for c, p in plan.usable.items() for n in p.nets}
        items = []
        own = {n for line in plan.lines for n in line.nets}
        for k, net in enumerate(n for n in NETS if n not in own):
            channel, peak = by_net.get(net), 0.1 / (k + 1)
            state = self.states.get(net) or ("simulated" if channel else "no_channel")
            if plan.fixed is not None and channel not in [m.channel for m in plan.fixed]:
                state = "left_out" if channel else "no_channel"
            drive = Drive(3.3, 1.25e-10, f"channel {channel}" if channel else "assumed", channel is None)
            items.append(AggressorEstimate(net, channel, drive, peak, -peak / 2, peak, 20.0,
                                           (AggressorSection(0.0, 20.0, "F.Cu", 0.8, 0.03, -1e-10, peak,
                                                             -peak / 2),), state, 0.001, True,
                                           elsewhere_mm=0.0))
        left = sum(i.peak_v + i.error_v for i in items if i.state in ("left_out", "no_channel"))
        return [AggressorRanking(tuple(items), left, 0.001) for _ in plan.lines]

    def between(self, ctx, plan, names):
        return {a: tuple(n for n in nets if n not in names) for a, nets in self.lines.items() if a in names}

    def prepare(self, ctx, plan, chosen, held, specs, drives):
        self.prepared.append((plan.name, tuple(chosen), tuple(specs)))
        self.held = tuple(held)
        th = user_thresholds(vinl_v=0.8, vinh_v=2.0)
        pins = plan.victim.receivers
        self.config = plan.config
        steps = HUGE if self.exceeds else 100
        return XT.PreparedGroup({s.corner: dict.fromkeys(pins, th) for s in specs},
                                {"steps": steps, "exceeds_steps": self.exceeds, "exceeds_memory": False,
                                 "text": f"transients: {steps} grid steps"}, (0.0, 3.3),
                                **{"pads_vias_v": 0.0, **self.more})

    def solve(self, ctx, plan, prepared, spec, first, confirm_large):
        if isinstance(self.fail, BaseException):
            raise self.fail
        self.runs.append((spec, first))
        t = np.linspace(0.0, 1e-9, 11)
        volts, levels = {}, {}
        for k, line in enumerate(plan.lines):
            level = 0.0 if (spec.victim_state == "low") == (k == 0) else 3.3
            v = np.full(11, level)
            v[5] += self.noise(spec, k)
            for pin in (line.driver, *line.receivers):
                volts[pin], levels[pin] = v.copy(), level
        return XT.RunResult(1e-10, 0.001, t, volts, levels, merge_error_v=0.0)

    def noise(self, spec, line):
        return self.peak_v if spec.victim_state == "low" else -self.peak_v

    @staticmethod
    def measure(times_s, v, level_v):
        d = np.asarray(v) - level_v
        return NS(peak_above_v=max(float(d.max()), 0.0), t_above_s=float(times_s[int(d.argmax())]),
                  peak_below_v=max(float(-d.min()), 0.0), t_below_s=float(times_s[int(d.argmin())]),
                  end_offset_v=float(d[-1]), ended=True)


@pytest.fixture
def engine(monkeypatch):
    f = Fake()
    for name, fn in (("_extraction_estimate", f.estimate), ("_rank", f.rank), ("_between", f.between),
                     ("_prepare", f.prepare),
                     ("_solve_run", f.solve), ("_measure", f.measure)):
        monkeypatch.setattr(XT, name, fn)
    return f


def _solve(p, tmp_path, *args, **kw):
    return XT.solve_crosstalk(p, *args, out_dir=tmp_path / "out", workers=1, **kw)


def _files(tmp_path):
    return sorted(f.name for f in (tmp_path / "out").glob("*"))


# ---------------------------------------------------------------------- a whole run

def test_a_group_is_solved_judged_and_written(project, engine, tmp_path):
    said, held = [], S.SiHeld()
    doc = _solve(project(), tmp_path, quick=True, held=held, said=lambda n, e: said.append((n, e["stage"])))
    (g,) = doc["groups"]
    assert (doc["kind"], doc["verdict"], g["verdict"]) == ("si_crosstalk", "pass", "pass")
    assert [r["label"] for r in g["runs"]] == [
        f"nominal, victim {s}, aggressors {e}" for s in ("low", "high") for e in ("rising", "falling")]
    assert g["verdicts"][0]["probe"] == "U2.1" and g["worst"]["peak_v"] == pytest.approx(0.2)
    assert [e["end"] for e in g["runs"][0]["ends"]] == ["near", "far"]
    assert doc["extraction_mode"]["mode"] == "quick" and doc["mesher"]
    assert said == [("G", "extraction"), ("G", "transient")]
    assert _files(tmp_path) == ["p.coppernicus_G_si_crosstalk_waves.csv",
                                "p.coppernicus_G_si_crosstalk_waves.png", "p.coppernicus_si_crosstalk.json"]
    assert json.loads(Path(doc["summary_file"]).read_text(encoding="utf-8")) == doc
    rows = list(csv.DictReader(open(g["waveform_csv"], encoding="utf-8")))
    assert len(rows) == 4 * 11 and set(rows[0]) >= {"U1.1_v", "U2.1_v", "victim_state"}
    assert len(held.waves["G"]) == 4 and held.thresholds["G"] == {"U2.1": {"VIL": 0.8, "VIH": 2.0}}
    assert held.levels["G"] == (0.0, 3.3)


def test_the_accepted_step_is_offered_to_the_later_runs(project, engine, tmp_path):
    _solve(project(), tmp_path)
    firsts = [first for _, first in engine.runs]
    assert firsts[0] is None and firsts[1] is not None and all(f is firsts[1] for f in firsts[1:])


def test_a_large_noise_fails_and_a_users_limit_is_used(project, engine, tmp_path):
    engine.peak_v = 1.5
    doc = _solve(project(), tmp_path)
    assert doc["verdict"] == "fail" and {v["group"] for v in doc["failed"]} == {"G"}
    engine.peak_v = 0.2
    doc = _solve(project(_config(limits=SiCrosstalkLimits(0.15))), tmp_path)
    assert {v["item"] for v in doc["failed"]} == {"noise_peak_v"}


def test_super_quick_judges_nothing(project, engine, tmp_path):
    engine.peak_v = 3.0
    doc = _solve(project(), tmp_path, super_quick=True)
    assert doc["verdict"] == "not_judged" and doc["failed"] == [] and doc["super_quick"] is True
    assert doc["disclaimer"] == SUPER_QUICK_DISCLAIMER == doc["warnings"][0]


# ---------------------------------------------------------------------- runs

def test_the_run_list():
    specs = XT.run_list(["typ", "min"], ["low"], ["A", "B"])
    assert [(s.corner, s.aggressor_edge) for s in specs] == [
        ("typ", "rising"), ("typ", "falling"), ("min", "rising"), ("min", "falling")]
    assert {(m.channel, m.direction, m.delay_s) for m in specs[1].moves} == {("A", "fall", 0.0),
                                                                          ("B", "fall", 0.0)}
    fixed = [XT.Move("A", "rise", 1e-10), XT.Move("B", "fall")]
    assert [(s.aggressor_edge, s.moves) for s in XT.run_list(["typ"], ["high"], ["A", "B"], fixed)] == [
        ("fixed", tuple(fixed))]
    assert XT.run_list(["typ"], ["low"], []) == []


def test_every_member_runs_at_the_same_corners():
    ibis = NS(driver=NS(model="m", corners=("max", "typ")), receivers=[])
    simple = NS(driver=NS(model="", corners=("typ", "min", "max")), receivers=[])
    by_name = {"i": ibis, "s": simple}
    p = NS(si=NS(channel=by_name.get))
    assert XT.group_corners(p, ["s"]) == ["nominal"]
    assert XT.group_corners(p, ["s", "i"]) == ["typ", "max"]
    by_name["j"] = NS(driver=NS(model="m", corners=("min", "max")), receivers=[])
    assert XT.group_corners(p, ["i", "s", "j"]) == XT.group_corners(p, ["j", "i"]) == ["max"]
    by_name["k"] = NS(driver=NS(model="m", corners=("min",)), receivers=[])
    assert XT.group_corners(p, ["i", "k"]) == []


def test_a_corner_not_run_or_not_estimated_is_a_doubt():
    def ibis(*corners):
        return NS(driver=NS(model="m", corners=corners), receivers=[])
    by_name = {"all": ibis("typ", "min", "max"), "all2": ibis("typ", "min", "max"), "min": ibis("min"),
               "typ": ibis("typ"), "s": NS(driver=NS(model="", corners=()), receivers=[])}
    p = NS(si=NS(channel=by_name.get))
    assert XT._corner_doubts(p, ["all", "all2", "s"], ["s"]) == []
    (one,) = XT._corner_doubts(p, ["all", "min"], [])
    assert one.startswith("min has only the corner min, another member also typ, max: ")
    (est,) = XT._corner_doubts(p, ["all", "all2"], ["min"])
    assert est.startswith("min is estimated only at the corner min, while the group also ran at typ, max")
    assert XT._corner_doubts(p, ["typ", "s"], ["all"]) == []       # estimated at its strongest corner


def test_a_channel_is_never_read_at_a_corner_it_was_not_prepared_at():
    r = NS(plan=NS(name="A"), views={"min": "at min"})
    assert G.view(r, "min") == "at min"
    with pytest.raises(ValueError, match="A was not prepared at the max corner"):
        G.view(r, "max")
    simple = NS(plan=NS(name="B"), views={})
    assert G.view(simple, "max") is simple


def _twin(net="AGG1", name="TWIN", swing_v=5.0, **over):
    """A second channel on ``net``, driven from its other end."""
    k = NETS.index(net)
    ch = _channel(k, net, name=name, nets=[net], **over)
    ch["driver"].update(pin=f"U2.{k + 1}", simple=dict(ch["driver"]["simple"], v_high_v=swing_v))
    ch["receivers"][0]["pin"] = f"U1.{k + 1}"
    return ch


def _both_orders(extra):
    own = [_channel(k, n) for k, n in enumerate(NETS)]
    return [[*own, extra], [extra, *own]]


@pytest.mark.parametrize("last", [0, 1])
@pytest.mark.parametrize("swing_v, kept", [(5.0, "TWIN"), (1.0, "AGG1")])
def test_a_net_of_two_channels_cannot_pass(project, engine, tmp_path, last, swing_v, kept):
    engine.peak_v = 0.01
    g = _solve(project(channels=_both_orders(_twin(swing_v=swing_v))[last]), tmp_path)["groups"][0]
    assert {a["net"]: a["channel"] for a in g["aggressors"]}["AGG1"] == kept
    assert g["verdict"] == "not_judged"
    assert any("AGG1 and TWIN" in d and "aggressors" in d for d in g["doubts"])


@pytest.mark.parametrize("last", [0, 1])
def test_an_unconfirmed_second_channel_holds_a_pass_back_too(project, engine, tmp_path, last):
    engine.peak_v = 0.01
    twin = _twin()
    twin["driver"]["confirmed"] = False
    g = _solve(project(channels=_both_orders(twin)[last]), tmp_path)["groups"][0]
    assert {a["net"]: a["channel"] for a in g["aggressors"]}["AGG1"] == "AGG1"
    assert g["verdict"] == "not_judged" and any("AGG1 and TWIN" in d for d in g["doubts"])


@pytest.mark.parametrize("last", [0, 1])
def test_a_quiet_net_of_two_channels_is_no_doubt(project, engine, tmp_path, last):
    engine.peak_v, engine.states = 0.01, {"AGG1": "quiet"}
    g = _solve(project(_config(quiet_nets=["AGG1"]), channels=_both_orders(_twin())[last]),
               tmp_path)["groups"][0]
    assert g["doubts"] == [] and g["verdict"] == "pass"


@pytest.mark.parametrize("last", [0, 1])
def test_the_victim_named_is_the_choice_between_its_nets_channels(project, engine, tmp_path, last):
    engine.peak_v = 0.01
    g = _solve(project(channels=_both_orders(_twin("VIC"))[last]), tmp_path)["groups"][0]
    assert g["doubts"] == [] and g["verdict"] == "pass"
    assert any("VIC" in a and "TWIN" in a and "left out" in a for a in g["assumptions"])


@pytest.mark.parametrize("last", [0, 1])
def test_a_listed_pairs_lines_are_the_choice_between_channels(project, engine, tmp_path, last):
    engine.peak_v = 0.01
    p = project(_config(aggressors=[SiAggressor("PAIR", "rise")]), channels=_both_orders(_twin())[last])
    p.si.pairs = [SiPair("PAIR", "AGG1", "AGG2", confirmed=True)]
    g = _solve(p, tmp_path)["groups"][0]
    assert not any("TWIN" in d for d in g["doubts"])
    assert any("AGG1" in a and "TWIN" in a and "left out" in a for a in g["assumptions"])


def test_two_listed_channels_of_one_net_are_refused(project, engine, tmp_path):
    p = project(_config(aggressors=[SiAggressor("AGG1", "rise"), SiAggressor("TWIN", "rise")]),
                channels=_both_orders(_twin())[0])
    with pytest.raises(ServiceError, match="AGG1 and TWIN both hold net AGG1"):
        _solve(p, tmp_path)


def test_a_listed_aggressor_moves_as_the_project_says(project, engine, tmp_path):
    cfg = _config(aggressors=[SiAggressor("AGG2", "fall", 2e-10)], victim_states=("high",))
    doc = _solve(project(cfg), tmp_path)
    (run,) = doc["groups"][0]["runs"]
    assert run["aggressor_edge"] == "fixed"
    assert run["moves"] == [{"channel": "AGG2", "direction": "fall", "delay_s": 2e-10}]
    states = {a["net"]: a["state"] for a in doc["groups"][0]["aggressors"]}
    assert states == {"AGG1": "left_out", "AGG2": "simulated", "AGG3": "left_out"}


def test_find_only_runs_no_transient(project, engine, tmp_path):
    doc = _solve(project(), tmp_path, find_only=True)
    assert engine.prepared == [] and engine.runs == []
    (g,) = doc["groups"]
    assert (doc["verdict"], doc["find_only"], g["runs"], g["verdicts"]) == ("not_judged", True, [], [])
    assert [a["net"] for a in g["aggressors"]] == ["AGG1", "AGG2", "AGG3"]
    assert _files(tmp_path) == ["p.coppernicus_si_crosstalk.json"]


# ---------------------------------------------------------------------- nothing unconfirmed is simulated

def _with_open_driver(*names):
    out = []
    for k, n in enumerate(NETS):
        ch = _channel(k, n)
        ch["driver"]["confirmed"] = n not in names
        out.append(ch)
    return out


def test_an_unconfirmed_listed_aggressor_is_refused_by_name(project, engine, tmp_path):
    p = project(_config(aggressors=[SiAggressor("AGG2", "rise")]),
                channels=_with_open_driver("AGG2"))
    with pytest.raises(ServiceError, match=r"aggressor AGG2: not confirmed: driver U1\.3") as e:
        _solve(p, tmp_path)
    assert e.value.code == "si_not_confirmed" and engine.runs == []


def test_an_unconfirmed_victim_is_refused_by_name(project, engine, tmp_path):
    with pytest.raises(ServiceError, match=r"victim VIC: not confirmed: driver U1\.1"):
        _solve(project(channels=_with_open_driver("VIC")), tmp_path)


def test_auto_ranks_an_unconfirmed_channel_and_never_simulates_it(project, engine, tmp_path):
    doc = _solve(project(channels=_with_open_driver("AGG1")), tmp_path)
    (g,) = doc["groups"]
    a = g["aggressors"][0]
    assert (a["net"], a["state"]) == ("AGG1", "no_channel") and "driver U1.2" in a["reason"]
    assert engine.prepared[0][1] == ("AGG2", "AGG3")
    assert g["verdict"] == "not_judged" and "AGG1: its drive is assumed" in g["not_judged"][0]["reason"]


def test_a_ranking_that_chooses_an_unconfirmed_channel_is_stopped(project, engine, tmp_path):
    engine.states["AGG1"] = "simulated"
    with pytest.raises(ServiceError, match="may not be simulated"):
        _solve(project(channels=_with_open_driver("AGG1")), tmp_path)
    assert engine.prepared == []


def test_no_usable_neighbour_is_not_a_pass(project, engine, tmp_path):
    doc = _solve(project(channels=_with_open_driver("AGG1", "AGG2", "AGG3")), tmp_path)
    assert doc["verdict"] == "not_judged" and engine.prepared == []
    assert doc["not_judged"][0]["reason"].startswith("no aggressor was simulated")


def test_a_listed_aggressor_on_a_quiet_net_is_refused(project, engine, tmp_path):
    """By the project file when it can tell; by the service when only the board's walk finds the net."""
    cfg = _config(aggressors=[SiAggressor("AGG2", "rise")], quiet_nets=["AGG2"])
    with pytest.raises(ServiceError, match="a net is quiet or an aggressor, not both"):
        _solve(project(cfg), tmp_path)
    cfg = _config(aggressors=[SiAggressor("LINE", "rise")], quiet_nets=["AGG2"])
    p = project(cfg, channels=[_channel(0, "VIC"), _channel(2, "LINE")])
    with pytest.raises(ServiceError, match="aggressor LINE: its net AGG2 is in quiet_nets"):
        _solve(p, tmp_path)
    assert engine.runs == []


def test_a_listed_aggressor_on_the_victims_own_net_is_refused(project, engine, tmp_path):
    p = project(_config(aggressors=[SiAggressor("AGAIN", "rise")]),
                channels=[_channel(0, "VIC"), _channel(0, "AGAIN")])
    with pytest.raises(ServiceError, match="aggressor AGAIN: its net VIC is the victim's own"):
        _solve(p, tmp_path)


# ---------------------------------------------------------------------- a pair as the victim

def _pair_project(project, *names, confirmed=True, **kw):
    """The pair PAIR of VIC (P) and AGG1 (N); PAIR2 of AGG2 and AGG3 when named in ``names``."""
    p = project(_config(victim="PAIR", **kw))
    p.si.pairs = [SiPair("PAIR", "VIC", "AGG1", confirmed=confirmed)]
    p.si.pairs += [SiPair("PAIR2", "AGG2", "AGG3", confirmed=True)] if "PAIR2" in names else []
    return p


def _apart(spec, line):
    """AGG2 disturbs P and AGG3 disturbs N: the difference has its peak when they move apart."""
    way = {m.channel: 1.0 if m.direction == "rise" else -1.0 for m in spec.moves}
    return 0.1 * way["AGG2" if line == 0 else "AGG3"]


def test_a_pair_is_judged_on_each_line_and_on_the_difference(project, engine, tmp_path):
    engine.noise = _apart
    held = S.SiHeld()
    p = _pair_project(project, limits=SiCrosstalkLimits(2.0))
    (g,) = _solve(p, tmp_path, held=held)["groups"]
    v = g["victim"]
    assert (v["kind"], v["name"], v["p"], v["n"]) == ("pair", "PAIR", "VIC", "AGG1")
    assert v["nets"] == ["VIC", "AGG1"]
    assert v["receivers"] == ["U2.1", "U2.2", "U2.1 - U2.2"] and v["driver"] == "U1.1 - U1.2"
    assert {x["probe"] for x in g["verdicts"]} == set(v["receivers"]) and g["verdict"] == "pass"
    assert [r["aggressor_edge"] for r in g["runs"][:4]] == [
        "rising", "falling", "AGG2 rising, AGG3 falling", "AGG2 falling, AGG3 rising"]
    assert len(g["runs"]) == 8
    ends = {e["probe"]: e for e in g["runs"][2]["ends"]}
    assert [(e["held"], e["level_v"]) for e in (ends["U2.1"], ends["U2.2"], ends["U2.1 - U2.2"])] == [
        ("low", 0.0), ("high", 3.3), ("low", -3.3)]
    assert ends["U2.1 - U2.2"]["peak_above_v"] == pytest.approx(0.2)
    assert (g["worst"]["probe"], g["worst"]["peak_v"]) == ("U2.1 - U2.2", pytest.approx(0.2))
    assert g["runs"][g["worst"]["run"]]["aggressor_edge"] == "AGG2 rising, AGG3 falling"
    rows = list(csv.DictReader(open(g["waveform_csv"], encoding="utf-8")))
    assert set(rows[0]) >= {"U2.1_v", "U2.2_v", "U2.1 - U2.2_v"}
    assert set(held.walks["G"]) == {0, v["first_path_of_n"]} == {0, 1}


def test_the_common_sign_alone_would_pass_what_the_opposite_signs_fail(project, engine, tmp_path):
    """0.2 V on the difference against a limit of 0.15 V, only when the two aggressors move apart."""
    engine.noise = _apart
    doc = _solve(_pair_project(project, limits=SiCrosstalkLimits(0.15)), tmp_path)
    assert {(v["probe"], "," in v["aggressor_edge"]) for v in doc["failed"]} == {("U2.1 - U2.2", True)}


def test_a_neighbour_of_a_pair_counts_with_both_lines_noise(project, engine, tmp_path):
    (g,) = _solve(_pair_project(project), tmp_path)["groups"]
    a = g["aggressors"][0]
    assert (a["net"], a["peak_v"], a["error_v"]) == ("AGG2", pytest.approx(0.2), pytest.approx(0.002))
    assert a["next_v"] == pytest.approx(0.2) and a["fext_v"] == pytest.approx(0.1)
    assert [s["path"] for s in a["sections"]] == [None, None] and g["unseen_bound_v"] == pytest.approx(0.002)
    difference = next(v for v in g["verdicts"] if v["probe"] == "U2.1 - U2.2")
    assert "differential thresholds are not read" in difference["reason"] and g["verdict"] == "not_judged"


def test_at_most_four_aggressors_take_every_sign():
    specs = XT.run_list(["typ"], ["low"], ["A", "B", "C"], every_sign=True)
    assert len({s.moves for s in specs}) == len({s.label for s in specs}) == 8
    assert [s.aggressor_edge for s in specs[:2]] == ["rising", "falling"]
    fixed = [XT.Move("A", "rise")]
    assert len(XT.run_list(["typ"], ["low"], ["A"], fixed, every_sign=True)) == 1
    pair = NS(p=None, n=None)
    assert XT._most(XT.GroupPlan(_config(max_aggressors=7), None, {}, pair=pair)) == XT.MAX_SIGNED == 4
    assert XT._most(XT.GroupPlan(_config(max_aggressors=8), None, {})) == 7


def test_a_line_between_beside_a_pair_is_held_when_enough_switch(project, engine, tmp_path, monkeypatch):
    monkeypatch.setattr(XT, "MAX_SIGNED", 1)
    engine.states["AGG3"] = "left_out"
    engine.lines = {"AGG2": ("AGG3",)}
    (g,) = _solve(_pair_project(project), tmp_path)["groups"]
    assert engine.prepared[0][1] == ("AGG2",) and engine.held == ("AGG3",) and len(g["runs"]) == 4


@pytest.mark.parametrize("kw, words", [
    ({"confirmed": False}, "VIC and AGG1 are not confirmed as a pair"),
    ({"quiet_nets": ["AGG1"]}, "victim AGG1: its net AGG1 is in quiet_nets")])
def test_a_pair_that_cannot_be_the_victim_is_refused(project, engine, tmp_path, kw, words):
    with pytest.raises(ServiceError, match=words):
        _solve(_pair_project(project, **kw), tmp_path)
    assert engine.runs == []


def test_a_pair_with_an_unconfirmed_line_is_refused_by_name(project, engine, tmp_path):
    p = project(_config(victim="PAIR"), channels=_with_open_driver("AGG1"))
    p.si.pairs = [SiPair("PAIR", "VIC", "AGG1", confirmed=True)]
    with pytest.raises(ServiceError, match=r"victim PAIR: channel AGG1: not confirmed: driver U1\.2") as e:
        _solve(p, tmp_path)
    assert e.value.code == "si_not_confirmed" and engine.runs == []


def test_a_listed_pair_moves_as_one(project, engine, tmp_path):
    cfg = _config(victim="AGG1", aggressors=[SiAggressor("PAIR2", "rise", 1e-10)], victim_states=("low",))
    p = project(cfg)
    p.si.pairs = [SiPair("PAIR2", "AGG2", "AGG3", confirmed=True)]
    engine.states.update(AGG3="left_out")                      # one line found is enough
    (g,) = _solve(p, tmp_path)["groups"]
    assert g["runs"][0]["moves"] == [{"channel": "AGG2", "direction": "rise", "delay_s": 1e-10},
                                     {"channel": "AGG3", "direction": "fall", "delay_s": 1e-10}]


def test_auto_says_that_it_takes_a_pairs_lines_one_by_one(project, engine, tmp_path):
    p = project()
    p.si.pairs = [SiPair("PAIR2", "AGG2", "AGG3", confirmed=True)]
    (g,) = _solve(p, tmp_path)["groups"]
    assert any("AGG2 and AGG3 are the pair PAIR2" in w for w in g["warnings"])


def test_a_quiet_net_of_the_victim_is_refused(project, engine, tmp_path):
    with pytest.raises(ServiceError, match="victim VIC: its net VIC is in quiet_nets"):
        _solve(project(_config(quiet_nets=["VIC"])), tmp_path)


def test_a_quiet_net_of_a_line_auto_would_simulate_is_refused(project, engine, tmp_path):
    """The nets are the walk's: the channel lists none. A line that is quiet as a whole is only listed."""
    p = project(_config(quiet_nets=["AGG1"]))
    assert p.si.channel("AGG1").nets == []
    engine.states["AGG1"] = "quiet"
    assert _solve(p, tmp_path)["groups"][0]["aggressors"][0]["state"] == "quiet"
    engine.states["AGG1"] = "simulated"
    engine.runs.clear()
    with pytest.raises(ServiceError, match="aggressor AGG1: its net AGG1 is in quiet_nets"):
        _solve(p, tmp_path)
    assert engine.runs == []


# ---------------------------------------------------------------------- lines between

def _strongest_only(engine):
    engine.states.update(AGG2="left_out", AGG3="left_out")


def test_a_line_between_joins_the_circuit_and_switches(project, engine, tmp_path):
    _strongest_only(engine)
    engine.lines = {"AGG1": ("AGG2",)}
    (g,) = _solve(project(_config(max_aggressors=1)), tmp_path)["groups"]
    assert engine.prepared[0][1] == ("AGG1", "AGG2") and engine.held == ()
    assert g["added_lines"] == [{"channel": "AGG2", "nets": ["AGG2"], "switches": True, "beside": ["AGG1"]}]
    a = g["aggressors"][1]
    assert a["state"] == "simulated" and a["reason"].startswith("added: it runs between the victim and AGG1")
    third = g["aggressors"][2]
    assert g["left_out_total_v"] == pytest.approx(third["peak_v"] + third["error_v"])      # AGG2 no longer
    assert {m["channel"] for m in g["runs"][0]["moves"]} == {"AGG1", "AGG2"}


@pytest.mark.parametrize("kw, state", [
    ({"quiet_nets": ["AGG2"]}, "quiet"), ({"aggressors": [SiAggressor("AGG1", "rise")]}, "left_out")])
def test_a_line_between_that_must_not_switch_is_held(project, engine, tmp_path, kw, state):
    _strongest_only(engine)
    engine.states["AGG2"] = state
    engine.lines = {"AGG1": ("AGG2",)}
    (g,) = _solve(project(_config(**kw)), tmp_path)["groups"]
    assert engine.prepared[0][1] == ("AGG1",) and engine.held == ("AGG2",)
    assert g["added_lines"][0]["switches"] is False
    a = g["aggressors"][1]
    assert a["state"] == state and a["reason"].startswith("held in the simulation")


def test_the_circuit_holds_at_most_eight_lines(project, engine, tmp_path, monkeypatch):
    monkeypatch.setattr(XT, "MAX_MEMBERS", 2)
    _strongest_only(engine)
    engine.lines = {"AGG1": ("AGG2",)}
    (g,) = _solve(project(_config(max_aggressors=1)), tmp_path)["groups"]
    assert engine.prepared[0][1] == ("AGG1",) and g["added_lines"] == []
    cfg = _config(aggressors=[SiAggressor("AGG1", "rise"), SiAggressor("AGG2", "rise")])
    with pytest.raises(ServiceError, match="2 aggressors: at most 1"):
        _solve(project(cfg), tmp_path)


def test_an_aggressor_behind_a_line_not_simulated_never_passes_on_the_simulation(project, engine, tmp_path):
    engine.peak_v = 0.01
    assert _solve(project(), tmp_path)["verdict"] == "pass"
    engine.more = {"hidden": {"AGG1": ("X",)}}
    (g,) = _solve(project(_config(limits=SiCrosstalkLimits(0.3))), tmp_path)["groups"]
    a = g["aggressors"][0]
    assert a["hidden_by"] == ["X"] and "behind X, which is not coupled there" in a["reason"]
    assert g["hidden_aggressors"][0]["noise_v"] == pytest.approx(2 * (0.1 + 0.05) + 4 * 0.001)
    assert g["verdict"] == "not_judged" and "straddles" in g["not_judged"][0]["reason"]


@pytest.mark.parametrize("more, words", [
    ({"doubts": ["coupling that may be missing: x"]}, "coupling that may be missing"),
    ({"coupling_errors": {}}, "coupling errors are not reliable"),
    ({"coupling_errors": {n: (0.001, 0.001, True) for n in (*NETS[1:], "Y")}}, "Y: in the simulation, but"),
    ({"coupling_errors": {n: (0.001, 0.001, n != "AGG2") for n in NETS[1:]}}, "AGG2: its coupling error")])
def test_what_the_circuit_may_miss_holds_a_pass_back(project, engine, tmp_path, more, words):
    engine.peak_v, engine.more = 0.01, more
    doc = _solve(project(), tmp_path)
    assert doc["verdict"] == "not_judged" and words in doc["not_judged"][0]["reason"]


# ---------------------------------------------------------------------- options, budget, cancel, errors

@pytest.mark.parametrize("kw, options", [({"target_pct": 5}, None), ({}, {"target_pct": 5})])
def test_the_accuracy_target_is_refused(project, engine, tmp_path, kw, options):
    with pytest.raises(ServiceError, match="5 % accuracy target") as e:
        _solve(project(options=options), tmp_path, **kw)
    assert e.value.code == "invalid_input" and engine.runs == []


def test_the_projects_target_gives_way_to_a_level(project, engine, tmp_path):
    p = project(options={"target_pct": 5})
    assert _solve(p, tmp_path, quick=True)["extraction_mode"]["mode"] == "quick"
    assert _solve(p, tmp_path, target_pct=0)["extraction_mode"]["mode"] == "full"


def test_over_the_budget_is_refused_before_any_transient(project, engine, tmp_path):
    engine.exceeds = True
    with pytest.raises(ServiceError, match="grid steps") as e:
        _solve(project(), tmp_path)
    assert e.value.code == "solve_too_large" and engine.runs == [] and _files(tmp_path) == []
    assert _solve(project(), tmp_path, confirm_large=True)["verdict"] == "pass"


@pytest.mark.parametrize("after", [0, 2, 5])
def test_a_cancelled_run_leaves_no_files(project, engine, tmp_path, after):
    asked = []

    def cancelled():
        asked.append(1)
        return len(asked) > after
    with pytest.raises(ServiceError) as e:
        _solve(project(), tmp_path, cancelled=cancelled)
    assert e.value.code == "cancelled" and _files(tmp_path) == []


def test_a_cancel_inside_the_engine_is_the_calls(project, engine, tmp_path):
    engine.fail = Cancelled()
    with pytest.raises(ServiceError) as e:
        _solve(project(_config("G"), _config("H")), tmp_path)
    assert e.value.code == "cancelled" and _files(tmp_path) == []


def test_one_failed_group_keeps_the_others(project, engine, tmp_path):
    p = project(_config("BAD", victim="AGG3"), _config("G"), channels=_with_open_driver("AGG3"))
    doc = _solve(p, tmp_path)
    assert doc["verdict"] == "error" and [g["name"] for g in doc["groups"]] == ["BAD", "G"]
    assert "victim AGG3: not confirmed" in doc["groups"][0]["error"]["message"]
    assert len(doc["groups"][1]["runs"]) == 4


def test_a_failing_transient_is_the_groups_error(project, engine, tmp_path):
    engine.fail = RuntimeError("no convergence")
    with pytest.raises(ServiceError, match="no convergence") as e:
        _solve(project(), tmp_path)
    assert e.value.code == "solve_failed" and _files(tmp_path) == []


def test_a_model_not_in_the_library_is_not_judged(project, engine, tmp_path, monkeypatch):
    def absent(*a):
        raise S.ChannelBlocked("si_ibis_not_in_library", "x.ibs is not in the library")
    monkeypatch.setattr(XT, "_prepare", absent)
    doc = _solve(project(), tmp_path)
    assert doc["verdict"] == "not_judged" and doc["groups"][0]["error"]["code"] == "si_ibis_not_in_library"


def test_a_group_must_exist(project, engine, tmp_path):
    with pytest.raises(ServiceError, match="no crosstalk group named X"):
        _solve(project(), tmp_path, "X")
    p = project()
    p.si.crosstalk = []
    with pytest.raises(ServiceError, match="no crosstalk group in the project"):
        _solve(p, tmp_path)


def test_the_estimate_solves_nothing(project, engine):
    p = project(_config("BAD", victim="AGG3"), _config("G"), channels=_with_open_driver("AGG3"))
    doc = XT.crosstalk_estimate(p, workers=1)
    assert [g["group"] for g in doc["groups"]] == ["BAD", "G"] and "error" in doc["groups"][0]
    assert doc["groups"][1]["extraction"]["total_to_solve_count"] == 3 and engine.runs == []


def test_the_walks_measure_as_the_sections(project, engine, tmp_path):
    held = S.SiHeld()
    _solve(project(), tmp_path, held=held)
    assert set(held.walks) == {"G", "AGG1", "AGG2", "AGG3"}
    ((path, steps),) = held.walks["G"].items()
    tracks = [st for st in steps if st["kind"] == "track"]
    assert path == 0 and {st["path"] for st in steps} == {0}
    assert (tracks[0]["from_mm"], tracks[-1]["to_mm"]) == (0.0, pytest.approx(20.0))
    assert XT.report_walk(held.walks["G"]) == steps


def test_the_page_draws_one_route_of_a_branched_victim():
    walks = {0: [{"from_mm": 0.0, "to_mm": 5.0}], 1: [{"from_mm": 5.0, "to_mm": 9.0}],
             2: [{"from_mm": 5.0, "to_mm": 7.0}]}
    assert XT.report_walk(walks) == walks[0] + walks[1]


def test_groups_with_the_same_file_name_keep_their_files_apart(project, engine, tmp_path):
    doc = _solve(project(_config("A/B"), _config("A B")), tmp_path)
    assert len({g["waveform_csv"] for g in doc["groups"]}) == 2
    assert any("group A B" in w for w in doc["warnings"])


def test_the_service_uses_only_the_public_names_of_its_neighbours():
    import ast
    tree = ast.parse(Path(XT.__file__).read_text(encoding="utf-8"))
    assert [n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
            and n.value.id in ("S", "SI", "X", "session") and n.attr.startswith("_")] == []


# ------------------------------------------------ what a row judges; auto beside the user's own pair

def test_a_pairs_rows_name_what_they_judge(project, engine, tmp_path):
    engine.noise = _apart
    p = _pair_project(project, limits=SiCrosstalkLimits(0.15))
    doc = _solve(p, tmp_path)
    (g,) = doc["groups"]
    assert {(v["probe"], v["signal"]) for v in g["verdicts"]} == {
        ("U2.1", "p"), ("U2.2", "n"), ("U2.1 - U2.2", "difference")}
    assert {v["signal"] for v in g["failed"]} == {"difference"}               # 0.2 V, each line has 0.1 V
    text = "\n".join(X.crosstalk_text(doc))
    assert "U2.1 noise_peak_v, noise on P (" in text
    assert "U2.1 - U2.2 noise_peak_v, noise on the difference P - N (" in text
    with open(X.write_crosstalk_csv(doc, tmp_path / "v.csv"), encoding="utf-8") as f:
        assert {(r["probe"], r["signal"]) for r in csv.DictReader(f) if r["row"] == "verdict"} == {
            ("U2.1", "p"), ("U2.2", "n"), ("U2.1 - U2.2", "difference")}
    assert any("a limit meant for the difference alone is applied to each line too" in a
               for a in g["assumptions"])


def _beside_its_pair(project, *, victim="VIC", confirmed=True, limit=0.15):
    p = project(_config(victim=victim, limits=SiCrosstalkLimits(limit)))
    p.si.pairs = [SiPair("PAIR", "VIC", "AGG1", confirmed=True),
                  SiPair("PAIR2", "AGG2", "AGG3", confirmed=confirmed)]
    return p


def _by(shares):
    """The noise as the sum of each moving aggressor's share (V), a rise up and a fall down."""
    def noise(spec, line):
        return sum(shares.get(m.channel, 0.0) * {"rise": 1.0, "fall": -1.0}.get(m.direction, 0.0)
                   for m in spec.moves) if line == 0 else 0.0
    return noise


ONLY_THE_PAIR = {"AGG1": 0.02, "AGG2": 0.2, "AGG3": 0.2}
ANOTHER_ALONE = {"AGG1": 0.4, "AGG2": 0.02, "AGG3": 0.02}


def test_a_fail_only_with_a_pairs_lines_moving_together_is_not_judged(project, engine, tmp_path):
    """A single victim, where auto moves AGG2 and AGG3 only the same way: without them AGG1 gives 0.02 V."""
    engine.noise = _by(ONLY_THE_PAIR)
    (g,) = _solve(_beside_its_pair(project), tmp_path)["groups"]
    assert g["pairs_apart"] == [{"name": "PAIR2", "p": "AGG2", "n": "AGG3"}]
    assert (g["verdict"], g["failed"]) == ("not_judged", [])
    peaks = [v for v in g["not_judged"] if v["item"] == "noise_peak_v" and v["value"] > 0.15]
    assert len(peaks) == 2 and all(               # low with a rise, high with a fall
        "even less its stated errors" in v["reason"]
        and "list PAIR2 in the group's aggressors to judge it as a pair" in v["reason"] for v in peaks)
    assert all("held still, 0.02 V: not a sure fail" in v["reason"] for v in peaks)
    assert len(g["runs"]) == 4 and [r["repeats"] for r in g["runs_pair_still"]] == [[0], [3]]
    assert g["runs_pair_still"][0]["aggressor_edge"] == "AGG1 rising, PAIR2 held still"
    assert {m["channel"]: m["direction"] for m in g["runs_pair_still"][0]["moves"]} == {
        "AGG1": "rise", "AGG2": "low", "AGG3": "high"}


def test_a_fail_of_another_aggressor_does_not_hide_behind_the_pair(project, engine, tmp_path):
    engine.noise = _by(ANOTHER_ALONE)
    (g,) = _solve(_beside_its_pair(project), tmp_path)["groups"]
    assert g["verdict"] == "fail" and len(g["failed"]) == len(g["runs_pair_still"]) == 2
    assert all("it fails without the pair PAIR2 too: 0.4 V with both lines of PAIR2 held still" in v["reason"]
               for v in g["failed"])


def test_nothing_is_run_again_without_a_fail_by_the_pair(project, engine, tmp_path):
    engine.noise = _by({"AGG1": 0.02})
    (g,) = _solve(_beside_its_pair(project), tmp_path)["groups"]
    assert g["verdict"] == "pass" and len(engine.runs) == 4 and g["runs_pair_still"] == []


def _bent(spec, line):
    """No sum of shares: 0.4 V unless the pair's lines move apart."""
    way = {m.channel: m.direction for m in spec.moves}
    return 0.4 if line == 0 and {way["AGG2"], way["AGG3"]} != {"rise", "fall"} else 0.0


@pytest.mark.parametrize("noise, verdict, again", [
    (_by({"AGG2": 0.2, "AGG3": 0.2, "AGG4": 0.02}), "not_judged", [1] * 4),
    (_by({"AGG2": 0.06, "AGG3": 0.06, "AGG4": 0.4}), "fail", []),
    (_bent, "fail", [2, 2])])
def test_a_pair_victims_fail_is_tried_without_the_other_pair(project, engine, tmp_path, monkeypatch, noise,
                                                             verdict, again):
    """The victim is a pair, its aggressors AGG2 and AGG3 (a pair) and AGG4, in every direction. A fail of
    AGG4 alone is there with the pair moving apart too, so nothing is run again. ``again``: how many
    runs each new one repeats (without the pair, both rising and both falling are one)."""
    monkeypatch.setattr(sys.modules[__name__], "NETS", (*NETS, "AGG4"))
    engine.noise = noise
    p = _beside_its_pair(project, victim="PAIR")
    p.board = str(_parallel(tmp_path / "five.kipi.json"))
    (g,) = _solve(p, tmp_path)["groups"]
    assert len(g["runs"]) == 16 and g["verdict"] == verdict
    assert [len(r["repeats"]) for r in g["runs_pair_still"]] == again


def test_a_fail_beside_an_unconfirmed_pair_stays_one(project, engine, tmp_path):
    engine.peak_v = 0.4
    (g,) = _solve(_beside_its_pair(project, confirmed=False), tmp_path)["groups"]
    assert g["verdict"] == "fail" and g["pairs_apart"] == []


@pytest.mark.parametrize("apart_v, verdict", [(0.0, "not_judged"), (0.4, "fail")])
def test_a_fail_with_the_pairs_lines_moving_apart_stays_one(project, engine, tmp_path, apart_v, verdict):
    """A pair as the victim has the runs with every direction: one that fails with AGG2 and AGG3 apart is
    real, and then every fail is shown as one."""
    def noise(spec, line):
        way = {m.channel: m.direction for m in spec.moves}
        return (0.4 if way["AGG2"] == way["AGG3"] else apart_v) if line == 0 else 0.0
    engine.noise = noise
    (g,) = _solve(_beside_its_pair(project, victim="PAIR"), tmp_path)["groups"]
    assert g["verdict"] == verdict
    held = [v for v in g["not_judged"] if "move the same way in this run" in v["reason"]]
    assert bool(held) == (verdict == "not_judged")
    if verdict == "fail":
        assert {v["aggressor_edge"] for v in g["failed"]} >= {"rising", "AGG2 rising, AGG3 falling"}
