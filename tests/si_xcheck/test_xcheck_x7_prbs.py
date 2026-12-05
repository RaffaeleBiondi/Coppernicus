"""X7 (SI Task 6.7): the PRBS generators of ``engine/si/stimulus.py`` against the text of ITU-T Recommendation
O.150 (05/96) and against SciPy's ``max_len_seq`` (plan Task 6.7, X7; spec D17, Q6).

The standard's text (O.150 (05/96), freely available from itu.int, read for this check):

* 5.1, 511-bit sequence: "a nine-stage shift register whose 5th and 9th stage outputs are added in a
  modulo-two addition stage, and the result is fed back to the input of the first stage. The sequence begins
  with the first ONE of 9 consecutive ONEs." Longest sequence of zeros: 8 (non-inverted signal).
* 5.3, 32 767-bit sequence: "a fifteen-stage shift register whose 14th and 15th stage outputs are added in a
  modulo-two addition stage, and the result is fed back to the input of the first stage." Longest sequence of
  zeros: 15 (inverted signal).
* No 127-bit sequence is defined (sections 5.1 to 5.8: 2^9 - 1 to 2^31 - 1): PRBS7 has no O.150 clause and
  its citation stays UNVERIFIED (a static row); its sequence is checked against SciPy only.

The register of each clause is written here from the text alone (:func:`clause_register`: stages 1..n, stage
1 takes the modulo-two sum of the two named stages, every other stage takes its predecessor, the output is
stage n; the text names no output stage, and any stage gives the same sequence shifted). The clause gives
stages, not a polynomial, so the check is the register itself, not a run-length or balance property (those
cannot tell a register from its time reverse).

SciPy's ``max_len_seq(nbits, taps=[k])`` (a second implementation, BSD-3, already a dependency) computes
a_{i+n} = a_i XOR a_{i+k} (its documented Fibonacci recurrence). The clause register with stages m and n
gives c_{j+n} = c_j XOR c_{j+n-m} (stage j at time t holds stage 1 at time t - j + 1), so ``taps=[n - m]``
is the same sequence and ``taps=[m]`` its time reverse (for n != 2m).

Acceptance (fixed before the first run): EXACT. Our ``prbs_bits`` equals the clause register, and SciPy with
taps [n - m], over one whole period up to a cyclic shift, for several seeds; the time reverse with taps [m]
also matches reversed (it pins the tap convention); the polarity defaults give the clause's longest zero run
(8 for PRBS9 non-inverted, 15 for PRBS15 inverted) and the clause's ones count.
"""

from __future__ import annotations

from typing import List, Sequence

import numpy as np
import pytest
from scipy.signal import max_len_seq
from xcheck_rows import PASS, record

from coppernicus.engine.si.stimulus import PRBS_DEFAULT_INVERTED, PRBS_POLYNOMIALS, prbs_bits

#: O.150 (05/96): order -> (section, the two fed-back stages, inverted signal, longest zero run).
CLAUSES = {9: ("5.1", (5, 9), False, 8), 15: ("5.3", (14, 15), True, 15)}
REFERENCE = "ITU-T O.150 (05/96) section {sec} (read at the source)"


def clause_register(n: int, taps: Sequence[int], count: int, inverted: bool) -> List[int]:
    """``count`` output bits of the clause's register: stages 1..n all ONE at the start (the 9-ONE start of
    5.1), stage 1 <- XOR of the named stages, stage k <- stage k-1, output stage n (complemented when the
    clause says inverted signal)."""
    stages = [1] * (n + 1)                      # stages[1..n]; stages[0] unused
    out = []
    for _ in range(count):
        out.append(stages[n] ^ int(inverted))
        fb = 0
        for s in taps:
            fb ^= stages[s]
        for k in range(n, 1, -1):
            stages[k] = stages[k - 1]
        stages[1] = fb
    return out


def rotation(ref: Sequence[int], seq: Sequence[int]) -> int:
    """The cyclic shift r with seq[i] == ref[(i + r) % P] for one period P, or -1 when there is none."""
    p = len(ref)
    doubled = list(ref) * 2
    seq = list(seq[:p])
    for r in range(p):
        if doubled[r:r + p] == seq:
            return r
    return -1


def longest_cyclic_run(bits: Sequence[int], value: int) -> int:
    b = list(bits) * 2
    best = cur = 0
    for x in b:
        cur = cur + 1 if x == value else 0
        best = max(best, cur)
    return min(best, len(bits))


def scipy_sequence(n: int, tap: int) -> List[int]:
    seq, _ = max_len_seq(n, state=np.ones(n, dtype=np.int8), taps=[tap])
    return [int(x) for x in seq]


@pytest.mark.parametrize("order", sorted(CLAUSES))
def test_xcheck_x7_prbs_matches_the_o150_clause(order):
    """X7: our PRBS of ``order`` (default polarity) is the O.150 clause's register up to a cyclic shift,
    for several seeds; the clause's polarity, longest zero run and ones count; SciPy agrees (module
    docstring). Exact."""
    sec, taps, inverted, longest_zeros = CLAUSES[order]
    n, m = PRBS_POLYNOMIALS[order]
    assert (n, sorted(taps)) == (order, sorted((m, n))), "our register taps are not the clause's stages"
    assert PRBS_DEFAULT_INVERTED[order] is inverted, "our default polarity is not the clause's"
    period = 2 ** order - 1
    ref = clause_register(order, taps, period, inverted)
    assert clause_register(order, taps, 2 * period, inverted)[period:] == ref        # its period
    shifts = {}
    for seed in (1, 2, 0x55 & period, period):
        ours = prbs_bits(order, seed, period)                 # default polarity
        shifts[seed] = rotation(ref, ours)
    plain = [x ^ int(inverted) for x in ref]
    sp_same = rotation(plain, scipy_sequence(order, order - m))
    sp_rev = rotation(plain[::-1], scipy_sequence(order, m))
    zeros = longest_cyclic_run(ref, 0)
    ones = sum(ref)
    ones_expected = 2 ** (order - 1) - (1 if inverted else 0)
    ok = (all(r >= 0 for r in shifts.values()) and sp_same >= 0 and sp_rev >= 0 and zeros == longest_zeros
          and ones == ones_expected and ref[:order] == [1 ^ int(inverted)] * order)
    record({"id": f"X7 PRBS{order} vs O.150 section {sec}",
            "reference": REFERENCE.format(sec=sec) + "; scipy.signal.max_len_seq as a second implementation",
            "result": (f"equal up to a cyclic shift for seeds {sorted(shifts)} "
                       f"(shifts {list(shifts.values())}); "
                       f"scipy taps [{order - m}] equal (shift {sp_same}), taps [{m}] = time reverse "
                       f"(shift {sp_rev}); longest zero run {zeros}, ones {ones}/{period}, "
                       f"{'inverted' if inverted else 'non-inverted'}"),
            "acceptance": "exact (fixed before the run)",
            "status": PASS if ok else "fail", "tool": "ITU-T O.150 text; SciPy",
            "measured": {"shifts": shifts, "scipy_same": sp_same, "scipy_reverse": sp_rev,
                         "longest_zero_run": zeros, "ones": ones}})
    print(f"\nX7 PRBS{order}: shifts {shifts}, scipy {sp_same}/{sp_rev}, zeros {zeros}, ones {ones}")
    assert all(r >= 0 for r in shifts.values()), shifts
    assert sp_same >= 0 and sp_rev >= 0
    assert zeros == longest_zeros and ones == ones_expected
    assert ref[:order] == [1 ^ int(inverted)] * order          # 5.1's start: the n-ONE run (before inverting)


def test_xcheck_x7_prbs7_matches_scipy():
    """PRBS7 (no O.150 clause; citation UNVERIFIED): our register x^7 + x^6 + 1 equals SciPy's sequence with
    taps [1] up to a cyclic shift (and its time reverse with taps [6]), period 127, 64 ones. Exact."""
    n, m = PRBS_POLYNOMIALS[7]
    ours = prbs_bits(7, 1, 127, inverted=False)
    same = rotation(scipy_sequence(7, n - m), ours)
    rev = rotation(scipy_sequence(7, m)[::-1], ours)
    ok = same >= 0 and rev >= 0 and sum(ours) == 64
    record({"id": "X7 PRBS7 sequence vs scipy",
            "reference": "scipy.signal.max_len_seq (second implementation); no standard text (O.150 has no "
                         "127-bit clause: citation UNVERIFIED)",
            "result": f"equal up to a cyclic shift (taps [1]: shift {same}; taps [6] reversed: shift {rev}), "
                      f"ones {sum(ours)}/127",
            "acceptance": "exact (fixed before the run)", "status": PASS if ok else "fail", "tool": "SciPy"})
    assert ok


def test_xcheck_x7_the_helpers_can_fail():
    """The checks can fail: a time-reversed register is not a cyclic shift of the clause's, and the other
    polarity has the other longest zero run."""
    ref = clause_register(9, (5, 9), 511, False)
    assert rotation(ref, ref[::-1]) == -1
    assert rotation(ref, ref[3:] + ref[:3]) == 3
    assert longest_cyclic_run([x ^ 1 for x in ref], 0) == 9
