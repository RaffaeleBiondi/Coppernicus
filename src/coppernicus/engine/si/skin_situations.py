"""The skin factors of an accuracy target's cells: every cut on the coarsest mesh, a few per layer
situation on the full one (0.6.2).

A target's line has hundreds of cells, and a cut's skin factor S
(:class:`~coppernicus.engine.si.loss.SkinFactor`) takes several solves on the full level's meshes. S depends
on the line's layer and planes, and as much on the copper beside the line: GND at a 0.05 mm gap raises a
microstrip's by 70 %. So no cut takes another's S:

- **S on the 4h mesh, at every cell's own cuts** (``extract.quick_skin_factors``): one vacuum solve on a
  mesh with 1/16 of the nodes, which already has the copper beside the line. It is off by a few percent.
- **The ratio S / S(4h), at a few cuts per layer situation** (:func:`skin_situation`: the line's layer,
  height, width and thickness, and the planes over and under it), solved in full (``extract.skin_factors``).
  A cut that is not solved takes S(4h) times the ratio, as a cell's Z0 takes the quick level's ratio to its
  8h profile.

Measured on a 0.3 mm microstrip with GND copper or a neighbour on one or both sides, 0.05 to 0.6 mm away (29
cuts): S goes from 2900 to 4960 1/m, the ratio from 0.93 to 1.04.

**The cuts solved first** (:meth:`SkinPlan.first`), at most :data:`FIRST_CUTS` per situation; with that many
cuts or fewer, all of them:

- the cut of the weakest reference: the largest inductance per metre. There the box's effect on S decays the
  slowest, so if S is reliable there, it is in the others;
- the cut of the narrowest window, when it is another one: there the box cuts off the most;
- the cut with the largest S(4h): the copper closest to the line, where the mesh errs the most;
- a long one: the lightest to solve of those that stand for at least half the length of the longest.

Among cuts within :data:`SAME` of an extreme the lightest to solve is taken: a wide cut among dense copper
can take 10 times the time of its neighbours.

**The error of a cut that is not solved** reaches S(4h) times the largest (S + error) / S(4h) of its
situation's solved cuts, plus how far apart their ratios are (the solved ones need not be the extremes).
When a solved cut of the situation is not reliable, neither is it. **A cell** takes S of its median piece's
cut, with an error that reaches the largest S + error of its own cuts (:func:`cell_factor`).

**More cuts.** The loss is only compared with a threshold. :meth:`SkinPlan.factors` gives the cuts' factors
at both ends: with the largest error above, and with the smallest (S + error) / S(4h) of the situation. When
the channel's estimate is on the same side of the threshold at both, more cuts change nothing. When it is
not, the cuts that stand for the most length are solved too (:meth:`SkinPlan.more`), up to :data:`MAX_CUTS`
per situation; after that the largest error counts, so the warning is given.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from coppernicus.engine.si.loss import SkinFactor
from coppernicus.engine.si.sections import Cut

#: Cuts solved in full per situation: at first, and at most.
FIRST_CUTS = 4
MAX_CUTS = 12
#: Values this close (relative) are one, when a cut is chosen for the largest.
SAME = 1e-3

#: A cut's factor, or None and why it is missing (``extract.skin_factors``).
Factor = Tuple[Optional[SkinFactor], Optional[str]]
#: A cut's (S on the 4h mesh in 1/m, its line's inductance in H/m), or None and why it is missing
#: (``extract.quick_skin_factors``).
Quick = Tuple[Optional[Tuple[float, float]], Optional[str]]


def vacuum_cut(cut: Cut) -> Cut:
    """``cut`` with one band of vacuum between the board's faces and no solder mask. S is a property of the
    copper's field in vacuum, so the cuts of a sweep over the dielectrics' values share one skin factor. The
    faces stay: they tell an outer layer's etched side."""
    if not cut.dielectrics:
        return cut
    band = replace(cut.dielectrics[0], z0_mm=min(b.z0_mm for b in cut.dielectrics),
                   z1_mm=max(b.z1_mm for b in cut.dielectrics), epsilon_r=1.0, loss_tangent=0.0)
    return replace(cut, dielectrics=(band,), masks=())


def skin_situation(cut: Cut) -> tuple:
    """The layer situation of a cut for S / S(4h): :func:`~coppernicus.engine.si.extract.situation_key`
    without the dielectrics and the solder masks."""
    from coppernicus.engine.si.extract import situation_key
    return situation_key(vacuum_cut(cut))[:-2]


def expected_solves(cuts: Sequence[Cut], stored: Callable[[Cut], Tuple[bool, bool]],
                    seen: Set[tuple], settings: tuple = ()) -> Tuple[int, List[Cut], int, List[Cut]]:
    """What a channel's loss estimate would solve, before its cells are known, from the cuts of its sections:
    (its situations, the cuts to solve on the 4h mesh, the full solves of the situations' first cuts, those
    cuts' candidates). ``stored(cut)``: whether its 4h value and its full factor are there. What is in
    ``seen`` (a run counted before, whose results this one reads) is not counted again; ``seen`` gets the
    rest, each with ``settings`` (what else S depends on)."""
    groups: Dict[tuple, Dict[str, Cut]] = {}
    for c in cuts:
        groups.setdefault(skin_situation(c), {})[vacuum_cut(c).key] = c
    quick, n, candidates = [], 0, []
    for s, mine in groups.items():
        have = {k: stored(c) for k, c in mine.items()}
        for k, c in mine.items():
            if not have[k][0] and (settings, k) not in seen:
                quick.append(c)
            seen.add((settings, k))
        if (settings, s) in seen:
            continue
        seen.add((settings, s))
        todo = min(len(mine), FIRST_CUTS) - sum(1 for _, full in have.values() if full)
        if todo > 0:
            n += todo
            candidates += list(mine.values())
    return len(groups), quick, n, candidates


@dataclass
class _Entry:
    cut: Cut
    weight: float                       # what its full solve takes (any unit, for the order only)
    length_mm: float = 0.0
    quick: float = 0.0                  # S on the 4h mesh, 1/m
    inductance: float = 0.0             # H/m, the line's own


@dataclass
class SkinPlan:
    """Which cuts of a channel's cells are solved in full for S, and what the others take (module
    docstring): :meth:`add` every cell's cuts, :meth:`read` their 4h values, then solve :meth:`first`."""
    entries: Dict[str, _Entry] = field(default_factory=dict)                    # by cut key
    failed: Dict[str, str] = field(default_factory=dict)                        # no 4h value: why
    situations: Dict[tuple, Dict[str, _Entry]] = field(default_factory=dict)    # the others

    def add(self, cut: Cut, length_mm: float, weight: float) -> None:
        """One cut of a cell and the length it stands for."""
        self.entries.setdefault(cut.key, _Entry(cut, float(weight))).length_mm += length_mm

    @property
    def cuts(self) -> List[Cut]:
        return [e.cut for e in self.entries.values()]

    def read(self, quick: Mapping[str, Quick]) -> None:
        """The cuts' 4h values (``extract.quick_skin_factors``)."""
        for k, e in self.entries.items():
            value, why = quick[k]
            if value is None:
                self.failed[k] = str(why)
                continue
            e.quick, e.inductance = value
            self.situations.setdefault(skin_situation(e.cut), {})[k] = e

    def first(self) -> List[Cut]:
        """The cuts solved first, of every situation."""
        out: List[Cut] = []
        for entries in self.situations.values():
            out += [e.cut for e in _first(list(entries.values()))]
        return out

    def more(self, solved: Mapping[str, Factor]) -> List[Cut]:
        """The next cuts to solve: per situation with cuts left and fewer than :data:`MAX_CUTS` solved,
        the ones that stand for the most length, at most :data:`FIRST_CUTS`. Empty: nothing more to solve."""
        out: List[Cut] = []
        for entries in self.situations.values():
            done = sum(1 for k in entries if k in solved)
            left = sorted((e for k, e in entries.items() if k not in solved),
                          key=lambda e: (-e.length_mm, e.weight, e.cut.key))
            out += [e.cut for e in left[:max(0, min(FIRST_CUTS, MAX_CUTS - done))]]
        return out

    def factors(self, solved: Mapping[str, Factor], *, largest: bool = True) -> Dict[str, Factor]:
        """Every cut's factor (or None and why): its own where it was solved, else its 4h value with its
        situation's ratio, with the ``largest`` error or the smallest (module docstring)."""
        out: Dict[str, Factor] = {k: (None, why) for k, why in self.failed.items()}
        for entries in self.situations.values():
            mine = [(e, *solved[k]) for k, e in entries.items() if k in solved]
            good = [(e, s) for e, s, _ in mine if s is not None]
            why = next((w for _, s, w in mine if s is None), "no cut of its situation was solved")
            for k, e in entries.items():
                out[k] = (solved[k] if k in solved else
                          (_scaled(e, good, largest), None) if good else (None, why))
        return out


def _first(entries: Sequence[_Entry]) -> List[_Entry]:
    if len(entries) <= FIRST_CUTS:
        return list(entries)
    longest = max(e.length_mm for e in entries)

    def largest(value: Callable[[_Entry], float]) -> _Entry:
        top = max(value(e) for e in entries)
        return min((e for e in entries if value(e) >= (1.0 - SAME) * top), key=light)

    def light(e: _Entry) -> tuple:
        return e.weight, -e.length_mm, e.cut.key

    def width(e: _Entry) -> float:
        return e.cut.window_mm[1] - e.cut.window_mm[0]
    weak = largest(lambda e: e.inductance)
    picks = [weak]
    narrow = min(entries, key=lambda e: (width(e), -e.inductance, e.cut.key))
    if width(narrow) < (1.0 - SAME) * width(weak):
        picks.append(narrow)
    picks.append(largest(lambda e: e.quick))
    picks.append(min((e for e in entries if e.length_mm >= 0.5 * longest), key=light))
    out: List[_Entry] = []
    for e in picks:
        if all(e is not o for o in out):
            out.append(e)
    return out


def _upper(s: SkinFactor) -> float:
    return s.factor_per_m * (1.0 + s.error_pct / 100.0)


def _scaled(e: _Entry, good: Sequence[Tuple[_Entry, SkinFactor]], largest: bool) -> SkinFactor:
    """The factor of a cut that was not solved: its 4h value with the ratio of its situation's solved cuts
    (the one of the most length; its levels, boxes and parts scaled with it)."""
    of, base = max(good, key=lambda x: (x[0].length_mm, x[0].cut.key))
    ratios = [s.factor_per_m / o.quick for o, s in good]
    ends = [_upper(s) / o.quick for o, s in good]
    end = e.quick * (max(ends) + max(ratios) - min(ratios) if largest else min(ends))
    k = e.quick / of.quick
    value = k * base.factor_per_m
    bad = next((s for _, s in good if not s.reliable), None)
    return replace(
        base, factor_per_m=value, levels_per_m=tuple(k * x for x in base.levels_per_m),
        box_base_per_m=k * base.box_base_per_m, box_per_m=k * base.box_per_m,
        box_2_per_m=None if base.box_2_per_m is None else k * base.box_2_per_m,
        parts=tuple(replace(p, factor_per_m=k * p.factor_per_m) for p in base.parts),
        situation_error_pct=100.0 * (end / value - 1.0) - base.error_pct, situation_cuts=len(good),
        reliable=bad is None, reasons=() if bad is None else bad.reasons,
        warnings=() if bad is None else tuple(f"on a cut of its layer situation: {w}" for w in bad.warnings))


def cell_factor(own: Sequence[str], value: str, factors: Mapping[str, Factor]) -> Factor:
    """A cell's factor from those of its ``own`` cuts (keys): the ``value`` one's, with an error that reaches
    the largest S + error among them; missing or not reliable when one of them is."""
    got = [factors[k] for k in own]
    for s, why in got:
        if s is None:
            return None, why
    s = factors[value][0]
    assert s is not None
    end = max(_upper(o) for o, _ in got)                                              # type: ignore[arg-type]
    if end > _upper(s):
        s = replace(s, situation_error_pct=s.situation_error_pct + 100.0 * (end - _upper(s)) / s.factor_per_m,
                    situation_cuts=max(s.situation_cuts, 1))
    bad = next((o for o, _ in got if not o.reliable), None)                           # type: ignore[union-attr]
    if bad is not None and s.reliable:
        s = replace(s, reliable=False, reasons=bad.reasons, warnings=bad.warnings)
    return s, None
