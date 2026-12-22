"""The skin factors of an accuracy target's cells, from a few cuts per layer situation (0.6.2).

A target's line has hundreds of cells, and a cut's skin factor S
(:class:`~coppernicus.engine.si.loss.SkinFactor`) takes several solves on the full level's mesh. Within one
layer situation (:func:`skin_situation`: the line's layer, height, width and thickness, and the planes over
and under it) S changes by a few percent only, with the copper beside the line. So a few cuts per situation
are solved, and the other cells take a value that covers them.

**The cuts solved first** (:meth:`SkinPlan.first`), at most :data:`FIRST_CUTS` per situation; with that many
cuts or fewer, all of them:

- the cut of the weakest reference: the largest inductance per metre. There the box's effect on S decays the
  slowest, so if S is reliable there, it is in the others;
- the cut of the narrowest window, when it is another one: there the box cuts off the most;
- the cut with the most copper close to the line: the smallest inductance per metre;
- a long one: the lightest to solve of those that stand for at least half the length of the longest.

The inductance is each cell's own, already extracted: nothing is solved to choose. Among cuts as good for a
place the lightest to solve is taken (within :data:`TIE` of the range for the smallest inductance, within
:data:`SAME` for the largest): a wide cut among dense copper can take 10 times the time of its neighbours.

**A cell whose cut is not solved** takes S of the long cut. Its error reaches the largest S + error of its
situation's solved cuts, plus how far apart their S are (the solved ones need not be the extremes). When a
solved cut of the situation is not reliable, neither is the cell.

**More cuts.** The loss is only compared with a threshold. :meth:`SkinPlan.factors` gives the cells' factors
at both ends: with the largest error above, and with the smallest S + error of the situation. When the
channel's estimate is on the same side of the threshold at both, more cuts change nothing. When it is not,
the cuts that stand for the most length are solved too (:meth:`SkinPlan.more`), up to :data:`MAX_CUTS` per
situation; after that the largest error counts, so the warning is given.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from coppernicus.engine.si.loss import SkinFactor
from coppernicus.engine.si.sections import Cut

#: Cuts solved per situation: at first, and at most.
FIRST_CUTS = 4
MAX_CUTS = 12
#: How close to the end of the inductances' range a cut stands for that end (a share of the range).
TIE = 0.1
#: Inductances this close (relative) are one: the weakest reference is taken no wider than that.
SAME = 1e-3

#: A cut's factor, or None and why it is missing (``extract.skin_factors``).
Solved = Mapping[str, Tuple[Optional[SkinFactor], Optional[str]]]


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
    """The layer situation of a cut for S: :func:`~coppernicus.engine.si.extract.situation_key` without the
    dielectrics and the solder masks."""
    from coppernicus.engine.si.extract import situation_key
    return situation_key(vacuum_cut(cut))[:-2]


def expected_solves(cuts: Sequence[Cut], stored: Callable[[Cut], bool],
                    seen: Set[tuple], settings: tuple = ()) -> Tuple[int, int, List[Cut]]:
    """What a channel's loss estimate would solve, before its cells are known: (its situations, the solves of
    their first cuts, those cuts' candidates), from the cuts of its sections. A situation with as many
    ``stored`` factors as it asks for first has nothing to solve; one in ``seen`` (a run counted before, whose
    factors this one reads) neither. ``seen`` gets the others, each with ``settings`` (what else S depends
    on)."""
    groups: Dict[tuple, Dict[str, Cut]] = {}
    for c in cuts:
        groups.setdefault(skin_situation(c), {})[c.key] = c
    n, candidates = 0, []
    for s, mine in groups.items():
        if (settings, s) in seen:
            continue
        seen.add((settings, s))
        todo = min(len(mine), FIRST_CUTS) - sum(1 for c in mine.values() if stored(c))
        if todo > 0:
            n += todo
            candidates += list(mine.values())
    return len(groups), n, candidates


@dataclass
class _Entry:
    cut: Cut
    inductance: float                   # H/m, the line's own
    weight: float                       # what its solve takes (any unit, for the order only)
    length_mm: float = 0.0


@dataclass
class SkinPlan:
    """Which cuts of a channel's cells are solved for S, and what the other cells take (module docstring)."""
    situations: Dict[tuple, Dict[str, _Entry]] = field(default_factory=dict)
    where: Dict[str, tuple] = field(default_factory=dict)       # a cut's key -> its situation

    def add(self, cut: Cut, inductance_h_per_m: float, length_mm: float, weight: float) -> None:
        """One cell: its cut, its line's inductance, its length."""
        s = self.where.get(cut.key)
        if s is None:
            s = self.where[cut.key] = skin_situation(cut)
        e = self.situations.setdefault(s, {}).setdefault(
            cut.key, _Entry(cut, float(inductance_h_per_m), float(weight)))
        e.length_mm += length_mm

    @property
    def cuts(self) -> int:
        return len(self.where)

    def first(self) -> List[Cut]:
        """The cuts solved first, of every situation."""
        out: List[Cut] = []
        for entries in self.situations.values():
            out += [e.cut for e in _first(list(entries.values()))]
        return out

    def more(self, solved: Solved) -> List[Cut]:
        """The next cuts to solve: per situation with cuts left and fewer than :data:`MAX_CUTS` solved,
        the ones that stand for the most length, at most :data:`FIRST_CUTS`. Empty: nothing more to solve."""
        out: List[Cut] = []
        for entries in self.situations.values():
            done = sum(1 for k in entries if k in solved)
            left = sorted((e for k, e in entries.items() if k not in solved),
                          key=lambda e: (-e.length_mm, e.weight, e.cut.key))
            out += [e.cut for e in left[:max(0, min(FIRST_CUTS, MAX_CUTS - done))]]
        return out

    def factors(self, solved: Solved, *, largest: bool = True) -> Dict[str, Tuple[Optional[SkinFactor],
                                                                                 Optional[str]]]:
        """Every cut's factor (or None and why): its own where it was solved, else its situation's, with the
        ``largest`` error or the smallest (module docstring)."""
        out: Dict[str, Tuple[Optional[SkinFactor], Optional[str]]] = {}
        for entries in self.situations.values():
            mine = [(e, *solved[k]) for k, e in entries.items() if k in solved]
            good = [(e, s) for e, s, _ in mine if s is not None]
            shared: Tuple[Optional[SkinFactor], Optional[str]] = (
                (_shared(good, largest), None) if good else
                (None, next((why for _, s, why in mine if s is None), "no cut of its situation was solved")))
            for k in entries:
                out[k] = solved[k] if k in solved else shared
        return out


def _first(entries: Sequence[_Entry]) -> List[_Entry]:
    if len(entries) <= FIRST_CUTS:
        return list(entries)
    low, high = min(e.inductance for e in entries), max(e.inductance for e in entries)
    longest = max(e.length_mm for e in entries)

    def light(e: _Entry) -> tuple:
        return e.weight, e.inductance, e.cut.key
    weak = min((e for e in entries if e.inductance >= (1.0 - SAME) * high), key=light)
    narrow = min(entries, key=lambda e: (e.cut.window_mm[1] - e.cut.window_mm[0], -e.inductance, e.cut.key))
    wide = weak.cut.window_mm[1] - weak.cut.window_mm[0]
    picks = [weak]
    if narrow.cut.window_mm[1] - narrow.cut.window_mm[0] < 0.999 * wide:
        picks.append(narrow)
    picks.append(min((e for e in entries if e.inductance <= low + TIE * (high - low)), key=light))
    picks.append(min((e for e in entries if e.length_mm >= 0.5 * longest), key=light))
    out: List[_Entry] = []
    for e in picks:
        if all(e is not o for o in out):
            out.append(e)
    return out


def _shared(good: Sequence[Tuple[_Entry, SkinFactor]], largest: bool) -> SkinFactor:
    """The factor of a situation's cuts that were not solved, from the solved ones."""
    base = max(good, key=lambda x: (x[0].length_mm, x[0].cut.key))[1]
    values = [s.factor_per_m for _, s in good]
    ends = [s.factor_per_m * (1.0 + s.error_pct / 100.0) for _, s in good]
    end = max(ends) + max(values) - min(values) if largest else min(ends)
    bad = next((s for _, s in good if not s.reliable), None)
    return replace(
        base, situation_error_pct=100.0 * (end / base.factor_per_m - 1.0) - base.error_pct,
        situation_cuts=len(good), reliable=bad is None, reasons=() if bad is None else bad.reasons,
        warnings=() if bad is None else tuple(f"on a cut of its layer situation: {w}" for w in bad.warnings))
