"""Crosstalk campaign: the noise that a verdict adds up, against the exact noise of all lines together.

Truth (:func:`exact_responses`). A row of uniform coupled lossless sections, every line of the board in it,
each line with a resistance at both ends (or open): the chain matrix of dV/dx = -s L I, dI/dx = -s C V by the
modes of L C, solved on s = sigma + j w and brought back to time by an FFT (the damping keeps the periods
apart). The response of the victim's two ends to each line's ramp alone; the lines together are their sum. No
weak coupling, no step in time, no code of Coppernicus.

Judgement (:func:`judged`). What Coppernicus adds up: ``rank_aggressors`` on the board; the exact solve of the
members, all other copper at 0 V; then the parts of a verdict as ``coppernicus.crosstalk_results`` adds them
(its own functions are called). The members are the victim, the channels it chose, and every line between the
victim and one of these, held by its own ends (at most 8 members). A line in between that has no channel
cannot be one: it hides the aggressors behind it, and each of them counts with its whole ``peak_v +
error_v`` on top (``hidden_v``).

``charged_v`` is the judgement with one rule more, not in the tool: a net that can pick up noise where the
victim does not see it (``elsewhere_mm`` > 0), quiet or not, counts once more with its whole open-end estimate
and error, as if that noise were a full swing.

The members' solve may couple them over a part of the length only (``Case.covered``): the rest is
``outside_sections``'s, twice NEXT + |FEXT| with the errors, times the ends' factor, which then compares the
simulated peak with the covered part's own estimate (``inside_v``).

Two truths. ``together``: every line switches at once, one direction. ``any``: the chosen lines so, and every
other line in the direction and at the moment that is worst for the victim (peak on peak), as a verdict says
it covers. A ratio truth / judgement above 1 is a possible wrong pass.

The matrices of both sides are the 4h mesh's, so that only the method is compared, not the mesh. Run the whole
campaign (some minutes, one process):

    uv run python tests/si_refs/crosstalk_campaign.py
"""

from __future__ import annotations

import itertools
import math
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np
from scipy.constants import epsilon_0, mu_0
from shapely.geometry import box

from coppernicus import crosstalk_results as R
from coppernicus.engine import synthetic as syn
from coppernicus.engine.si import crosstalk as K
from coppernicus.engine.si import extract as X
from coppernicus.engine.si.sections import PathCutter
from coppernicus.engine.si.topology import net_graph
from coppernicus.engine.si.xsection import resolved, solve
from coppernicus.engine.synthetic import IN1, IN2, B, F, SyntheticBoard

VICTIM = "SIG"
MATCHED = "matched"


# ---- the truth ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Row:
    """A uniform section: its length (m) and the matrices L (H/m) and C (F/m) of the lines."""
    length_m: float
    l_h_per_m: np.ndarray
    c_f_per_m: np.ndarray


def _chain(rows: Sequence[Row], s: np.ndarray) -> np.ndarray:
    """The chain matrix [V, I](end) = M [V, I](start) of the rows at each s: (len(s), 2 n, 2 n)."""
    n = len(rows[0].c_f_per_m)
    out = np.broadcast_to(np.eye(2 * n, dtype=complex), (len(s), 2 * n, 2 * n))
    for r in rows:
        root = np.linalg.cholesky(r.l_h_per_m)
        squared, turn = np.linalg.eigh(root.T @ r.c_f_per_m @ root)
        slow, tv = np.sqrt(squared), root @ turn                    # L C = tv diag(slow^2) tv^-1
        back = np.linalg.inv(tv)
        ti = np.linalg.solve(r.l_h_per_m, tv * slow)                # the modes' currents, going forward
        ti_back = np.linalg.inv(ti)
        x = s[:, None] * slow * r.length_m
        cosh, sinh = np.cosh(x), np.sinh(x)
        m = np.empty((len(s), 2 * n, 2 * n), dtype=complex)
        m[:, :n, :n] = (tv * cosh[:, None, :]) @ back
        m[:, :n, n:] = -(tv * sinh[:, None, :]) @ ti_back
        m[:, n:, :n] = -(ti * sinh[:, None, :]) @ back
        m[:, n:, n:] = (ti * cosh[:, None, :]) @ ti_back
        out = m @ out
    return out


def exact_responses(rows: Sequence[Row], near_ohm: Sequence[float], far_ohm: Sequence[float], rise_s: float,
                    trips: float = 10.0) -> Tuple[np.ndarray, np.ndarray]:
    """(near, far): the voltage of line 0's two ends over time (time, line), for a source of 1 V with a linear
    ramp of ``rise_s`` behind the near resistance of each line alone. ``far_ohm`` inf: open. ``trips``: how
    many line delays are followed."""
    n = len(near_ohm)
    slow = [r.length_m * np.sqrt(np.linalg.eigvals(r.l_h_per_m @ r.c_f_per_m).real) for r in rows]
    delay, spread = sum(x.max() for x in slow), sum(x.max() - x.min() for x in slow)
    span = 2.0 * rise_s + trips * delay
    # A far end's spikes are as wide as the modes' delays are apart.
    count = 2 ** math.ceil(math.log2(span / min(rise_s / 40, max(spread / 15, rise_s / 300))))
    step = span / count
    sigma = 10.0 / span
    s = sigma + 2j * math.pi * np.fft.rfftfreq(count, step)
    m = _chain(rows, s)
    zs, yl = np.diag(near_ohm), np.diag([0.0 if math.isinf(z) else 1.0 / z for z in far_ohm])
    a, b, c, d = m[:, :n, :n], m[:, :n, n:], m[:, n:, :n], m[:, n:, n:]
    # I(end) = yl V(end), V(start) = E - zs I(start)
    of_v, of_i = c - yl @ a, d - yl @ b
    i0 = np.linalg.solve(of_i - of_v @ zs, -of_v)                   # by the source's line
    v0 = np.eye(n) - zs @ i0
    far = a[:, :1, :] @ v0 + b[:, :1, :] @ i0
    t = step * np.arange(count)
    # The ramp's transform, from 8 steps on, smoothed over 1.2 steps (a Gaussian): nothing is left at the
    # band's end.
    smooth = np.exp(0.5 * (1.2 * step * s) ** 2 - 8 * step * s)
    ramp = (1.0 - np.exp(-s * rise_s)) / (rise_s * s * s) * smooth / step
    grow = np.exp(sigma * t)[:, None]
    return tuple(np.fft.irfft(ramp[:, None] * x[:, 0, :], count, axis=0) * grow for x in (v0, far))


# ---- the boards -----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Case:
    """A bus along x with the victim at y = 0. ``lines``: by net, the width (mm) and the y of its centre in
    each part of the length; ``parts_mm``: the parts' lengths. ``ends``: :data:`MATCHED` (each line's own
    impedance at both ends) or the driver's resistance (ohm), receivers open. ``quiet``: nets that do not
    switch and are declared so; ``no_channel``: nets without a channel, driven as ``other_nets``. ``gap``:
    which way of coupling the case aims at."""
    name: str
    lines: Mapping[str, Tuple[float, Tuple[float, ...]]]
    parts_mm: Tuple[float, ...]
    rise_s: float
    ends: object = MATCHED
    layer: str = "microstrip"
    victim_w: float = 0.2
    window_mm: Optional[float] = None
    quiet: Tuple[str, ...] = ()
    no_channel: Tuple[str, ...] = ()
    gap: str = ""
    #: The share of the length, from and to, in which the members' solve has them coupled; the rest of it has
    #: each line alone, and :func:`~coppernicus.engine.si.crosstalk.outside_sections` stands for it.
    covered: Tuple[float, float] = (0.0, 1.0)
    #: A microstrip's plane: the copper layer under it, the layers in between empty.
    plane: int = IN1


def board_of(case: Case):
    layer, length = (F if case.layer == "microstrip" else IN2), sum(case.parts_mm)
    b = SyntheticBoard("campaign", syn.si_stackup())
    b.square_pad("U1", "1", VICTIM, 0.0, 0.0, 0.1, layers=(layer,))
    b.square_pad("U2", "1", VICTIM, length, 0.0, 0.1, layers=(layer,))
    b.track(VICTIM, layer, case.victim_w, (0.0, 0.0), (length, 0.0))
    for net, (w, ys) in case.lines.items():
        x, before = -1.0, None
        for k, y in enumerate(ys):
            end = sum(case.parts_mm[:k + 1]) + (1.0 if k == len(ys) - 1 else 0.0)
            if before is not None and before != y:
                b.track(net, layer, w, (x, before), (x, y))
            b.track(net, layer, w, (x, y), (end, y))
            x, before = end, y
    half = max([abs(y) for _, ys in case.lines.values() for y in ys]) + 10.0
    for plane in ((case.plane,) if case.layer == "microstrip" else (IN1, B)):
        b.zone("GND", plane, box(-5.0, -half, length + 5.0, half))
    return b.snapshot()


def cutter_of(board) -> PathCutter:
    g = net_graph(board, VICTIM)
    na, nb = (g.pad_nodes(u, "1")[0].id for u in ("U1", "U2"))
    return PathCutter(board, g, g.path(na, nb), ("GND",), syn.si_materials())


def matrices_of(case: Case, cutter: PathCutter) -> Tuple[List[str], List[Tuple[np.ndarray, np.ndarray]]]:
    """The nets, the victim first, and C and C0 (F/m) of every line of the board in the middle of each
    part."""
    names, out = [VICTIM, *case.lines], []
    settings, seen = X.ExtractorSettings(), {}
    for k, part in enumerate(case.parts_mm):
        ys = tuple(line[1][k] for line in case.lines.values())
        if ys not in seen:
            wide = 2.0 * max(abs(y) for y in ys) + (5.0 if case.plane == IN1 else 25.0)
            cut = cutter.cuts([(sum(case.parts_mm[:k]) + part / 2, wide, None)])[0]
            built = X.cut_cross_section(cut, settings)
            r = solve(built.section, resolved(built.section, settings.mesh).refined(X.COARSE_LEVELS["4h"]))
            assert sorted(map(str, r.nets)) == sorted(names), (case.name, r.nets, built.held)
            at = np.ix_(*2 * ([list(map(str, r.nets)).index(n) for n in names],))
            seen[ys] = tuple(0.5 * (m[at] + m[at].T) for m in (r.c_f_per_m, r.c0_f_per_m))
        out.append(seen[ys])
    return names, out


# ---- the judgement --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Outcome:
    """A case's noise at the receiver, in V for a 1 V rail: both truths and the judgement's parts."""
    case: Case
    together_v: float
    any_v: float
    parts: R.NoiseParts
    ends_factor: float
    ranking: K.AggressorRanking
    hidden: Tuple[str, ...] = ()
    outside_v: float = 0.0

    @property
    def hidden_v(self) -> float:
        return math.fsum(a.peak_v + a.error_v for a in self.ranking.items if a.net in self.hidden)

    @property
    def judged_v(self) -> float:
        return self.parts.total_v() + self.hidden_v + self.outside_v

    @property
    def charged_v(self) -> float:
        return self.judged_v + self.ends_factor * math.fsum(
            2.0 * (a.next_v + abs(a.fext_v) + a.next_error_v + a.fext_error_v)
            for a in self.ranking.items if a.elsewhere_mm)

    @property
    def truth_v(self) -> float:
        return max(self.together_v, self.any_v)

    @property
    def ratio(self) -> float:
        """Truth over judgement; a truth under 0.01 mV counts as none."""
        return _over(self.truth_v, self.judged_v)

    @property
    def charged_ratio(self) -> float:
        return _over(self.truth_v, self.charged_v)


def _over(truth_v: float, judged_v: float) -> float:
    if truth_v < 1e-5:
        return 0.0
    return truth_v / judged_v if judged_v > 1e-9 else math.inf


def _rows(case: Case, cs, keep) -> List[Row]:
    at = np.ix_(keep, keep)
    return [Row(1e-3 * mm, mu_0 * epsilon_0 * np.linalg.inv(c0[at]), c[at])
            for mm, (c, c0) in zip(case.parts_mm, cs)]


def _covered_rows(case: Case, cs, keep) -> List[Row]:
    """:func:`_rows`, each line alone outside ``case.covered``."""
    length, out, at = sum(case.parts_mm), [], 0.0
    held = [x * length for x in case.covered]
    for r, mm in zip(_rows(case, cs, keep), case.parts_mm):
        marks = [at, *(x for x in held if at < x < at + mm), at + mm]
        for a, b in zip(marks, marks[1:]):
            alone = not held[0] <= 0.5 * (a + b) <= held[1]
            z2 = np.diag(np.diag(r.l_h_per_m)), np.diag(np.diag(r.c_f_per_m))
            out.append(Row(1e-3 * (b - a), *(z2 if alone else (r.l_h_per_m, r.c_f_per_m))))
        at += mm
    return out


MAX_MEMBERS = 8


def members_of(case: Case, chosen: Sequence[str]) -> Tuple[List[str], List[str]]:
    """(the members but the victim, the chosen nets that a line which is no member hides)."""
    between: Dict[str, List[str]] = {}
    for a in chosen:
        ya = case.lines[a][1]
        between[a] = [b for b, (_, yb) in case.lines.items() if b != a
                      and any(0 < y / z < 1 for y, z in zip(yb, ya))]
    members, hidden = list(chosen), []
    for a in chosen:                                                # the strongest first
        more = [b for b in between[a] if b not in members]
        if any(b in case.no_channel for b in more) or 1 + len(members) + len(more) > MAX_MEMBERS:
            hidden.append(a)
        else:
            members += more
    return members, hidden


def judged(case: Case, cache: X.ExtractionCache, max_aggressors: int = 4) -> Outcome:
    """The case's two truths and what a verdict adds up."""
    board = board_of(case)
    cutter = cutter_of(board)
    names, cs = matrices_of(case, cutter)
    n = len(names)
    z = np.sqrt(np.diag(mu_0 * epsilon_0 * np.linalg.inv(cs[0][1])) / np.diag(cs[0][0]))
    near = z if case.ends == MATCHED else np.full(n, float(case.ends))      # type: ignore[arg-type]
    far = z if case.ends == MATCHED else np.full(n, math.inf)
    # The rail is 1 V; what a matched driver launches is half of it.
    drives = {m: K.Drive(float(z[k] / (z[k] + near[k])), case.rise_s, "campaign", False)
              for k, m in enumerate(names) if k}
    r = K.rank_aggressors([cutter], K.Drive(0.5, case.rise_s, "campaign", False),
                          channels={m: m for m in drives if m not in case.no_channel}, drives=drives,
                          other_nets=max(drives.values()), quiet_nets=case.quiet,
                          max_aggressors=max_aggressors, window_mm=case.window_mm, cache=cache)
    chosen = [a.net for a in r.items if a.state == "simulated"]

    all_near, all_far = exact_responses(_rows(case, cs, range(n)), near, far, case.rise_s)
    on = [k for k, m in enumerate(names) if k and m not in case.quiet]
    rest = [k for k in on if names[k] not in chosen]
    picked = [k for k in on if names[k] in chosen]
    together = float(np.abs(all_far[:, on].sum(1)).max())
    worst = float(np.abs(all_far[:, picked].sum(1)).max() + np.abs(all_far[:, rest]).max(0).sum())

    members, hidden = members_of(case, chosen)
    keep = [0, *(names.index(m) for m in members)]
    if picked:
        moving = [k for k, i in enumerate(keep) if i in picked]
        of_members = exact_responses(_covered_rows(case, cs, keep), near[keep], far[keep], case.rise_s)
        v_near, v_far = (x[:, moving].sum(1) for x in of_members)
    else:
        v_near = v_far = np.zeros(1)
    ends = [{"probe": p, "peak_above_v": float(max(v.max(), 0.0)), "peak_below_v": float(max(-v.min(), 0.0))}
            for p, v in (("driver", v_near), ("receiver", v_far))]
    run = {"ends": ends, "victim_state": R.LOW, "step_error_v": 0.0}
    group = {"aggressors": [
        {"net": a.net, "state": a.state, "next_v": a.next_v, "fext_v": a.fext_v, "peak_v": a.peak_v,
         "error_v": a.error_v, "next_error_v": a.next_error_v, "fext_error_v": a.fext_error_v}
        for a in r.items], "left_out_total_v": r.left_out_total_v, "unseen_bound_v": r.unseen_bound_v}
    length, factor, outside_v = sum(case.parts_mm), 1.0, 0.0
    if case.covered != (0.0, 1.0):
        # The simulation holds only the covered part: the ends' factor compares it with that part's estimate.
        a, b = (x * length for x in case.covered)
        outside = K.outside_sections(r, {m: [(0, a, b)] if b > a else [] for m in chosen})
        peak = max(e[k] for e in ends for k in ("peak_above_v", "peak_below_v"))
        factor = max(1.0, peak / outside.inside_v) if outside.inside_v > 0 else 1.0
        outside_v = factor * outside.open_end_v
    elif picked:
        factor = R.ends_factor(group["aggressors"], [run])
    end = {**ends[1], "peak_above_v": max(ends[1]["peak_above_v"], ends[1]["peak_below_v"])}    # rise or fall
    return Outcome(case, together, worst, R._noise_parts(group, factor, run, end), factor, r,
                   tuple(hidden), outside_v)


# ---- the cases ------------------------------------------------------------------------------------------

ENDS = (MATCHED, 25.0, 10.0)
EDGES = ((20.0, 0.2e-9), (50.0, 1e-9), (100.0, 0.3e-9), (150.0, 0.2e-9), (150.0, 0.5e-9), (150.0, 2e-9))


def _bus(count: int, gap: float, widths: Sequence[float], parts: int = 1) -> Dict[str, Tuple[float, tuple]]:
    """``count`` - 1 lines on both sides of the victim, ``gap`` between edges, widths taken in turn."""
    out = {}
    for side, m in ((1, (count - 1 + 1) // 2), (-1, (count - 1) // 2)):
        edge = 0.1
        for k in range(m):
            w = widths[k % len(widths)]
            out[f"{'P' if side > 0 else 'M'}{k}"] = (w, (side * (edge + gap + w / 2),) * parts)
            edge += gap + w
    return out


def buses() -> List[Case]:
    out = []
    for layer in ("microstrip", "stripline"):
        for count, gap, widths in ((6, 0.2, (0.2,)), (12, 0.15, (0.2,)), (12, 0.2, (0.35, 0.12)),
                                   (24, 0.2, (0.2,)), (24, 0.15, (0.1, 0.3, 0.2))):
            for mm, rise in EDGES:
                for ends in ENDS:
                    out.append(Case(f"{layer} {count} lines, gap {gap:g}, w {'/'.join(map(str, widths))}, "
                                    f"{mm:g} mm, {1e9 * rise:g} ns, {ends}", _bus(count, gap, widths), (mm,),
                                    rise, ends, layer))
    return out


def gaps() -> List[Case]:
    """The ways of coupling that no bound of the ranking holds. In each, the lines beside the victim are also
    taken as quiet, so that nothing but the noise they pass on is left."""
    out, w = [], 0.2
    for layer, gap, (mm, rise), ends in itertools.product(("microstrip", "stripline"), (0.1, 0.2), EDGES[2:5],
                                                          ENDS):
        tail = f"{layer}, gap {gap:g}, {mm:g} mm, {1e9 * rise:g} ns, {ends}"
        d = w + gap                                                 # from line to line
        # B runs in the middle of a bus 12 mm away, then beside the victim.
        far = {"B": (w, (12.0, d))}
        far.update({f"J{k}": (w, (12.0 + k * d,) * 2) for k in (-2, -1, 1, 2)})
        # J beside C, then C beside B, then B beside the victim.
        chain = {"B": (w, (d + 1.2, d + 1.2, d)), "C": (w, (2 * d + 1.6, 2 * d + 1.2, 2 * d + 1.6)),
                 "J": (w, (3 * d + 1.6,) * 3)}
        for quiet in (False, True):
            q = ", passed on by quiet lines" if quiet else ""
            for share in (0.5, 0.8):
                out.append(Case(f"picked up elsewhere over {share:g} of the length{q}, {tail}", far,
                                (mm * share, mm * (1 - share)), rise, ends, layer,
                                quiet=("B",) if quiet else (), gap="elsewhere"))
            out.append(Case(f"chain over three parts{q}, {tail}", chain, (mm / 3,) * 3, rise, ends, layer,
                            quiet=("B", "C") if quiet else (), gap="chain"))
        for quiet in ((), ("P0", "M0"), ("P0", "M0", "P1", "M1")):
            q = f", quiet {'+'.join(quiet)}" if quiet else ""
            out.append(Case(f"outside a 2 mm window{q}, {tail}", _bus(16, gap, (w,)), (mm,), rise, ends,
                            layer, window_mm=2.0, quiet=quiet, gap="outside"))
    return out


def between() -> List[Case]:
    """The lines next to the victim are not aggressors to simulate: quiet with a channel (members, at rest),
    without a channel (the aggressors behind them are hidden), without one and quiet."""
    out = []
    for layer in ("microstrip", "stripline"):
        for count, gap in ((6, 0.1), (12, 0.2), (24, 0.15)):
            for (mm, rise), ends in ((e, x) for e in (EDGES[0], *EDGES[2:]) for x in ENDS):
                for what, kw in (("quiet member", dict(quiet=("P0", "M0"))),
                                 ("no channel", dict(no_channel=("P0", "M0"))),
                                 ("no channel, quiet", dict(quiet=("P0", "M0"), no_channel=("P0", "M0")))):
                    out.append(Case(f"middle {what}, {layer} {count} lines, gap {gap:g}, {mm:g} mm, "
                                    f"{1e9 * rise:g} ns, {ends}", _bus(count, gap, (0.2,)), (mm,), rise, ends,
                                    layer, gap=f"middle {what}", **kw))
    return out


def partly_covered() -> List[Case]:
    """The members' solve has them coupled over a part of the length only: an aggressor that is beside the
    victim as pads, vias or at a steep angle for the rest, or everywhere (nothing is coupled)."""
    out = []
    for layer, count in (("microstrip", 3), ("microstrip", 6), ("stripline", 6)):
        for (mm, rise), ends in ((e, x) for e in EDGES for x in ENDS):
            for a, b in ((0.1, 0.9), (0.0, 0.5), (0.45, 0.55), (0.0, 0.0)):
                out.append(Case(f"coupled from {a:g} to {b:g}, {layer} {count} lines, {mm:g} mm, "
                                f"{1e9 * rise:g} ns, {ends}", _bus(count, 0.2, (0.2,)), (mm,), rise, ends,
                                layer, gap=f"coupled {a:g} to {b:g}", covered=(a, b)))
    return out


def far_planes() -> List[Case]:
    """A microstrip whose next copper layers are empty: the plane is on In2.Cu or B.Cu."""
    return [Case(f"plane on {name}, {count} lines, gap {gap:g}, {mm:g} mm, {1e9 * rise:g} ns, {ends}",
                 _bus(count, gap, (0.2,)), (mm,), rise, ends, gap=f"plane on {name}", plane=plane)
            for name, plane in (("In2.Cu", IN2), ("B.Cu", B))
            for count, gap in ((6, 0.2), (12, 0.5), (24, 0.3))
            for (mm, rise), ends in ((e, x) for e in EDGES[1:5] for x in ENDS)]


def table(outcomes: Sequence[Outcome]) -> str:
    lines = ["ratio  (charged)  together  any     judged  = simulated + coupling + left out + unseen + "
             "hidden + outside the sections  (ends factor)  case"]
    for o in outcomes:
        p = o.parts
        parts = " + ".join(f"{x:.4f}" for x in (p.simulated_v, p.coupling_error_v, p.left_out_v, p.unseen_v,
                                                o.hidden_v, o.outside_v))
        lines.append(f"{o.ratio:5.2f}  ({o.charged_ratio:4.2f})  {o.together_v:7.4f}  {o.any_v:7.4f} "
                     f"{o.judged_v:7.4f} = {parts}  ({o.ends_factor:.2f})  {o.case.name}")
    return "\n".join(lines)


def summary(outcomes: Sequence[Outcome]) -> str:
    """By kind: how many cases, how many above 1, the worst ratio, the worst one charged, and judgement /
    truth (the larger truth), median and largest."""
    kinds: Dict[str, List[Outcome]] = {}
    for o in outcomes:
        ends = "matched" if o.case.ends == MATCHED else "open receiver"
        kinds.setdefault(f"{o.case.gap or 'bus'}, {o.case.layer}, {ends}", []).append(o)
    lines = ["kind: cases; above 1; worst ratio; worst charged; judged / truth median, largest"]
    for kind, mine in kinds.items():
        x = sorted(o.judged_v / max(o.truth_v, 1e-5) for o in mine)
        lines.append(f"{kind}: {len(mine)}; {sum(o.ratio > 1 for o in mine)}; "
                     f"{max(o.ratio for o in mine):.2f}; {max(o.charged_ratio for o in mine):.2f}; "
                     f"{x[len(x) // 2]:.1f}, {x[-1]:.1f}")
    return "\n".join(lines)


def main() -> None:
    with tempfile.TemporaryDirectory() as folder:
        cache = X.ExtractionCache(Path(folder))
        done = [judged(c, cache) for c in [*gaps(), *between(), *partly_covered(), *far_planes(), *buses()]]
    print(table(sorted(done, key=lambda o: -o.ratio)))
    print(summary(done))


if __name__ == "__main__":
    sys.exit(main())
