"""Tests of the coupled group's circuit (0.7.0, ``engine/si/build_group.py``) and of the acceptance against a
victim's peak (``solve.accept_transient(peak_probes=...)``).

Most cases use hand-made channel inputs (:func:`channel`): segments of a chosen Z and delay, pads with a
chosen length of track over them, so the circuit is known exactly and nothing is extracted. References: the
exact even/odd solution of a symmetric pair (``si_refs/crosstalk.py``), each channel built alone
(``build_channel``), reciprocity, and the totals of the matrices x length. One case runs on a synthetic board
through ``channel_inputs``. The ngspice cases are in ``test_si_ngspice_oracle.py``."""

from __future__ import annotations

import dataclasses
import math
from types import SimpleNamespace

import numpy as np
import pytest
from si_refs import crosstalk, lattice

from coppernicus.engine import synthetic as syn
from coppernicus.engine.si import build as B
from coppernicus.engine.si import build_group as G
from coppernicus.engine.si import solve as S
from coppernicus.engine.si.circuit import (
    GROUND,
    MTL,
    Capacitor,
    Circuit,
    CoupledInductors,
    Dc,
    Inductor,
    Pwl,
    Resistor,
    Step,
    Subcircuit,
    TLine,
    VoltageSource,
)
from coppernicus.engine.si.coupled import CoupledGeometry, CoupledSection, GroupMatrices, MemberSpan
from coppernicus.engine.si.discontinuities import (
    KIND_PAD,
    KIND_SLOT,
    ChannelDiscontinuities,
    Discontinuity,
    PadCapacitance,
    SlotInductance,
)
from coppernicus.engine.si.extract import ChannelExtraction, ExtractorSettings, LineSegment
from coppernicus.engine.si.sections import Region
from coppernicus.engine.si.transient import simulate
from coppernicus.engine.si.xsection import Conductor, CrossSection, DomainBox, PolygonShape

C0 = 299792458.0
RISE = 100e-12
SWING = 1.0
Z0, DPM = 50.0, 6.0e-9                       # single line: 50 ohm, 6 ns/m
TINY_R = 1e-3                                # ohm/m: no visible R_dc (far smaller ones cost digits)
STACKUP = syn.si_materials()
RHO = STACKUP.copper_resistivity_at(20.0)

# ------------------------------------------------------------------------------------- matrices


def pair_matrices(kl=0.10, kc=0.07, z0=Z0, dpm=DPM):
    """(L, C) of a symmetric pair: self terms from z0 and dpm, mutual ratios kl and kc."""
    ls, cs = z0 * dpm, dpm / z0
    return np.array([[ls, kl * ls], [kl * ls, ls]]), np.array([[cs, -kc * cs], [-kc * cs, cs]])


def homogeneous(cc, er=4.0):
    ll = er / C0 ** 2 * np.linalg.inv(cc)
    return 0.5 * (ll + ll.T), cc


UNLIKE_3 = (np.array([[400e-9, 80e-9, 30e-9], [80e-9, 350e-9, 60e-9], [30e-9, 60e-9, 300e-9]]),
            np.array([[100e-12, -15e-12, -3e-12], [-15e-12, 120e-12, -12e-12], [-3e-12, -12e-12, 90e-12]]))


def matrices(names, lc):
    ll, cc = lc
    return GroupMatrices(tuple(names), ll, cc, 0 * ll, 0 * cc, True, "full")


# ------------------------------------------------------------------------------- hand-made channels


def pad(mm=0.0, pin=None, c_f=0.0):
    return ("pad", mm, pin, c_f)


def line(mm, z=Z0, dpm=DPM):
    return ("line", mm, z, dpm)


def channel(name, items, *, r_per_m=TINY_R, slot_at_mm=None, net=None):
    """The inputs of a one-path channel: ``items`` from its driver's pad to its receiver's: :func:`pad`s
    (track over them, pin, C; the path starts and ends at the centres of the first and the last) and
    :func:`line`s (length, Z, delay per metre)."""
    net = net or f"NET_{name}"
    nodes, regions, node_at, discs, segments = {}, [], [], [], []
    x = 0.0
    pads = [i for i in items if i[0] == "pad"]
    pins = [p[2] or f"{name}{k + 1}.1" for k, p in enumerate(pads)]
    rect = PolygonShape(((0, 0), (1, 0), (1, 1e6 * RHO / r_per_m), (0, 1e6 * RHO / r_per_m)))
    xs = CrossSection((Conductor("signal", "signal", (rect,)),), (), DomainBox(-9, 9, -9, 9))
    for item in items:
        if item[0] == "pad":
            k = len(regions)
            ref, pin = pins[k].split(".")
            nodes[k] = SimpleNamespace(id=k, kind="pad", ref=ref, pin=pin, layer="F.Cu", x_mm=0.0, y_mm=0.0)
            label = f"pad {pins[k]}"
            regions.append(Region(("pad",), (k,), ((label,),), (label,), x, x + item[1]))
            node_at.append(x if k == 0 else x + item[1] * (1.0 if k == len(pads) - 1 else 0.5))
            if item[3] > 0.0:
                model = PadCapacitance("rectangle", 0.2, 4.3, 4.3, 1.0, 4.0, 0.5, item[3], 0.0, item[3],
                                       (), (), (), ())
                discs.append(Discontinuity(KIND_PAD, x, x + item[1], ("F.Cu",), (label,), model, k))
            x += item[1]
        else:
            _, mm, z, dpm = item
            e = SimpleNamespace(z_line_ohm=z, delay_s_per_m=dpm)
            segments.append(LineSegment(len(segments), 0, x, x + mm, "F.Cu", 0, 0.3, True, 0, 1.0, 1.0, (),
                                        ("", "", ""), e, None, None, None))
            x += mm
    if slot_at_mm is not None:
        discs.append(Discontinuity(KIND_SLOT, slot_at_mm, slot_at_mm + 0.1, ("In1.Cu",), ("slot",),
                                   SlotInductance.__new__(SlotInductance)))
        object.__setattr__(discs[-1].model, "l_h", 1e-9)
        object.__setattr__(discs[-1].model, "slot_length_mm", 5.0)
    steps = tuple(SimpleNamespace(edge=SimpleNamespace(kind="track", length_mm=b - a, item="t"))
                  for a, b in zip(node_at, node_at[1:]))
    graph = SimpleNamespace(nodes=nodes, incident=lambda n: [])
    path = SimpleNamespace(nodes=tuple(nodes), steps=steps)
    ex = ChannelExtraction(net, SimpleNamespace(regions=tuple(regions)), tuple(segments), tuple(regions),
                           {}, (), (), (), {}, {}, ExtractorSettings())
    disc = ChannelDiscontinuities(net, tuple(discs), (), (), 5.0, None)
    P = B.PathInputs(0, net, graph, path, ex, disc, (xs,), entry_pin=pins[0])
    return B.ChannelInputs(name, pins[0], (pins[-1],), tuple(pins[1:-1]), (P,), (), (), ("GND",),
                           ("F.Cu", "B.Cu"), STACKUP)


def source(wave, r_ohm=50.0):
    def make(name, node):
        return Subcircuit(name, "test_driver", (node,), (f"{name}.src",),
                          (VoltageSource(f"{name}.v", f"{name}.src", GROUND, wave),
                           Resistor(f"{name}.r", f"{name}.src", node, r_ohm)))
    return make


def load(r_ohm=50.0):
    def make(name, node):
        return Subcircuit(name, "test_load", (node,), (), (Resistor(f"{name}.r", node, GROUND, r_ohm),))
    return make


EDGE = Step(0.0, SWING, 0.0, RISE)


def member(inputs, *, drive=None, r_ohm=50.0, r_load=50.0, rise=RISE):
    """``drive``: its waveform (None: held at 0 V)."""
    return G.GroupMember(inputs.name, inputs, B.ChannelEnds(
        B.ChannelEnd(inputs.driver_pin, source(Dc(0.0) if drive is None else drive, r_ohm)),
        (B.ChannelEnd(inputs.receiver_pins[0], load(r_load)),), rise))


def geometry(members, *sections):
    """``sections``: (length_mm, (name, start, end[, reversed]), ...)."""
    out = [CoupledSection(i, tuple(MemberSpan(s[0], 0, float(s[1]), float(s[2]), bool(s[3:] and s[3]))
                                   for s in spans), None, float(mm))
           for i, (mm, *spans) in enumerate(sections)]
    return CoupledGeometry(tuple(m.name for m in members), tuple(out))


def group(members, sections=(), lcs=(), **kw):
    g = geometry(members, *sections)
    ms = [matrices([sp.member for sp in s.spans], lc) for s, lc in zip(g.sections, lcs)]
    return G.build_group(members, g, ms, **kw)


def waves(built, h, stop):
    assert built.circuit is not None, built.issues
    res = simulate(built.circuit, h, stop)
    return res.times_s, {m: {pin: res.node_voltages_v[n] for pin, n in p.items()}
                         for m, p in built.probes.items()}


def totals(built, names):
    """Mutual and self (L x length, C x length) of every coupled element, by pair of members, read back from
    the circuit through the conductors' names; C between and to ground."""
    n = len(names)
    ll, cc = np.zeros((n, n)), np.zeros((n, n))
    for e in built.circuit.elements:
        if isinstance(e, MTL):
            who = [names.index(x.rsplit(".", 1)[1]) for x in e.near_nodes]          # "<unit>.r.<member>"
            for M, m in ((ll, e.l_h_per_m), (cc, e.c_f_per_m)):
                M[np.ix_(who, who)] += np.array(m) * e.length_m
        elif isinstance(e, CoupledInductors):
            who = [names.index(x.rsplit(".", 1)[1]) for x in e.near_nodes]
            ll[np.ix_(who, who)] += np.array(e.l_h)
        elif isinstance(e, Capacitor) and e.name.startswith("ccpl:"):
            who = [names.index(x) for x in e.name.split(".")[4:]]             # "ccpl:<unit>.<side>.<members>"
            for i in who:
                cc[i, i] += e.c_f
            if len(who) == 2:
                cc[who[0], who[1]] -= e.c_f
                cc[who[1], who[0]] -= e.c_f
    return ll, cc


def assert_totals(built, names, sections, lcs):
    ll, cc = totals(built, names)
    want_l = sum(np.array(lc[0]) * s[0] * 1e-3 for s, lc in zip(sections, lcs))
    want_c = sum(np.array(lc[1]) * s[0] * 1e-3 for s, lc in zip(sections, lcs))
    assert np.max(np.abs(ll - want_l) / np.abs(want_l)) <= 1e-12
    assert np.max(np.abs(cc - want_c) / np.abs(want_c)) <= 1e-12


# ---------------------------------------------------------------------------------------- the gates


def test_far_apart_members_equal_their_single_runs():
    """No coupled section: each member's waveforms are ``build_channel``'s of it alone, short pieces, pads and
    R_dc included."""
    a = channel("A", [pad(0.5, c_f=0.1e-12), line(20), line(0.05, 60.0), line(15, 47.0),
                      pad(0.5, c_f=0.2e-12)], r_per_m=5.0)
    b = channel("B", [pad(), line(30, 65.0, 6.4e-9), pad()], r_per_m=9.0)
    ms = [member(a, drive=EDGE, r_ohm=20.0, r_load=500.0), member(b, drive=EDGE, r_ohm=30.0, r_load=300.0)]
    t, v = waves(group(ms), 1e-12, 2e-9)
    for m in ms:
        alone = B.build_channel(m.inputs, ends=m.ends)
        res = simulate(alone.circuit, 1e-12, 2e-9)
        for pin, node in alone.probes.items():
            assert np.max(np.abs(v[m.name][pin] - res.node_voltages_v[node])) <= 1e-6 * SWING


def test_zero_coupling_equals_the_single_lines():
    """A coupled section whose matrices are the members' own single lines (no mutual term) changes nothing:
    every delay a multiple of h, so the lines read their waves exactly."""
    a = channel("A", [pad(), line(40), pad()])
    b = channel("B", [pad(), line(40), pad()])
    ms = [member(a, drive=EDGE, r_ohm=20.0, r_load=500.0), member(b, r_ohm=30.0)]
    built = group(ms, [(20, ("A", 10, 30), ("B", 10, 30))], [pair_matrices(0.0, 0.0)])
    _, v = waves(built, 1e-12, 2e-9)
    alone = B.build_channel(a, ends=ms[0].ends)
    res = simulate(alone.circuit, 1e-12, 2e-9)
    for pin, node in alone.probes.items():
        assert np.max(np.abs(v["A"][pin] - res.node_voltages_v[node])) <= 1e-6 * SWING
    assert max(np.max(np.abs(x)) for x in v["B"].values()) <= 1e-9


def exact_pair(t, lc, length_m, *, r=50.0):
    term = crosstalk.TTermination(r)
    return crosstalk.symmetric_pair_voltages(t, l_h_per_m=lc[0], c_f_per_m=lc[1], length_m=length_m,
                                             source=lattice.Ramp(0.0, SWING, 0.0, RISE), near=term, far=term)


def whole_pair(lc, *, mm=60.0, reverse=False, swap=False, **kw):
    a, b = channel("A", [pad(), line(mm), pad()]), channel("B", [pad(), line(mm), pad()])
    ms = [member(a, drive=None if swap else EDGE, **kw), member(b, drive=EDGE if swap else None, **kw)]
    return ms, group(ms, [(mm, ("A", 0, mm), ("B", 0, mm, reverse))], [lc])


@pytest.mark.parametrize("lc", [pair_matrices(), pair_matrices(0.3, 0.2)], ids=["weak", "strong"])
def test_matched_pair_matches_the_exact_solution(lc):
    _, built = whole_pair(lc)
    t, v = waves(built, RISE / 400, 1.5e-9)
    want = exact_pair(t, lc, 0.06)
    for got, exact in zip((*v["A"].values(), *v["B"].values()),
                          (want.near_1_v, want.far_1_v, want.near_2_v, want.far_2_v)):
        assert np.max(np.abs(got - exact)) <= 1e-3 * SWING
    assert np.max(np.abs(want.far_2_v)) > 0.01                       # there is far-end noise to compare


def test_stripline_far_end_noise_is_zero():
    """Homogeneous dielectric, every end in sqrt(Ze Zo)."""
    lc = homogeneous(np.array([[120e-12, -9e-12], [-9e-12, 120e-12]]))
    r = crosstalk.symmetric_pair(*lc).z0_ohm
    _, built = whole_pair(lc, r_ohm=r, r_load=r)
    _, v = waves(built, RISE / 100, 2e-9)
    near, far = v["B"].values()
    assert np.max(np.abs(far)) <= 1e-4 * SWING
    assert np.max(np.abs(near)) > 0.01 * SWING


def test_reciprocity():
    """Unlike lines, a via-less path of three segments, R_dc: the noise at B's near end from A's source equals
    the noise at A's near end from B's (all ends 50 ohm)."""
    a = channel("A", [pad(0.6), line(20, 55.0), line(30), pad()], r_per_m=8.0)
    b = channel("B", [pad(), line(45, 42.0, 6.3e-9), pad(0.4)], r_per_m=5.0)
    lc = (UNLIKE_3[0][:2, :2], UNLIKE_3[1][:2, :2])
    out = []
    for drive_a in (True, False):
        ms = [member(a, drive=EDGE if drive_a else None), member(b, drive=None if drive_a else EDGE)]
        built = group(ms, [(24.5, ("A", 10, 35), ("B", 5, 29.5))], [lc])
        _, v = waves(built, 1e-12, 2e-9)
        out.append(v["B"]["B1.1"] if drive_a else v["A"]["A1.1"])
    assert np.max(np.abs(out[0])) > 0.02 * SWING
    assert np.max(np.abs(out[0] - out[1])) <= 1e-6 * SWING


def test_reversed_aggressor_swaps_near_and_far_end():
    lc = pair_matrices()
    same = waves(whole_pair(lc)[1], RISE / 200, 1.5e-9)[1]["B"]
    turned = waves(whole_pair(lc, reverse=True)[1], RISE / 200, 1.5e-9)[1]["B"]
    assert np.max(np.abs(same["B1.1"] - turned["B2.1"])) <= 1e-6 * SWING
    assert np.max(np.abs(same["B2.1"] - turned["B1.1"])) <= 1e-6 * SWING
    assert np.max(np.abs(same["B1.1"] - same["B2.1"])) > 0.01 * SWING


@pytest.mark.parametrize("reverse", [False, True])
def test_many_short_sections_equal_one_long_section(reverse):
    """30 mm in 120 sections of 0.25 mm (1.5 ps, t_r/20 = 5 ps), the coupling alternating around its mean:
    joined, and the noise is the uniform section's within 1 % of its peak at both ends of the victim."""
    lcs = [pair_matrices(0.10 + d, 0.07 + d) for d in (0.02, -0.02)] * 60
    a, b = channel("A", [pad(), line(50), pad()]), channel("B", [pad(), line(50), pad()])
    ms = [member(a, drive=EDGE), member(b)]

    def b_span(i, mm):
        s, e = i * mm, (i + 1) * mm
        return ("B", 40 - e, 40 - s, True) if reverse else ("B", 10 + s, 10 + e)
    sections = [(0.25, ("A", 10 + 0.25 * i, 10.25 + 0.25 * i), b_span(i, 0.25)) for i in range(120)]
    many = group(ms, sections, lcs)
    one = group(ms, [(30, ("A", 10, 40), b_span(0, 30))], [pair_matrices()])
    assert_totals(many, ["A", "B"], sections, lcs)
    assert {s["how"] for s in many.sections} == {"merged"}
    assert many.shortest_line_delay_s >= RISE / 20 * (1 - 1e-9)      # the short sections do not set the step
    h = 0.5e-12
    va, vb = (waves(x, h, 1.2e-9)[1]["B"] for x in (many, one))
    for pin in vb:
        peak = np.max(np.abs(vb[pin]))
        assert peak > 5e-3 * SWING
        assert abs(np.max(np.abs(va[pin])) - peak) <= 0.01 * peak
        assert np.max(np.abs(va[pin] - vb[pin])) <= 0.01 * SWING


def test_a_part_across_the_pair_terminates_it():
    """100 ohm across the far ends of a pair of Zdiff = 100 ohm, no other load: an odd-mode edge sees no
    reflection back at the drivers."""
    lc = pair_matrices(0.1, 0.1)                                     # one speed; Zodd = Z0 sqrt(0.9/1.1)
    zo = crosstalk.symmetric_pair(*lc).z_odd_ohm
    scale = 50.0 / zo
    lc = (lc[0] * scale, lc[1] / scale)
    a, b = (channel(n, [pad(), line(60), pad()]) for n in "AB")
    ms = [member(a, drive=EDGE, r_load=1e9), member(b, drive=Step(SWING, 0.0, 0.0, RISE), r_load=1e9)]
    part = B.PartInputs("R9", "resistor", "shunt", "R", 100.0, ("A2.1", "B2.1"), ("NET_A", "NET_B"))
    sections = [(60, ("A", 0, 60), ("B", 0, 60))]
    t, v = waves(group(ms, sections, [lc], across_parts=(part,)), 1e-12, 3e-9)
    diff = v["A"]["A1.1"] - v["B"]["B1.1"]
    late = t > RISE + 1e-12
    assert np.max(np.abs(diff[late] - SWING / 2 * 1.0)) <= 1e-3 * SWING     # -1 V to +1 V, halved: 0.5 V
    open_diff = waves(group(ms, sections, [lc]), 1e-12, 3e-9)[1]
    assert np.max(np.abs((open_diff["A"]["A1.1"] - open_diff["B"]["B1.1"])[late] - 0.5)) > 0.1


# ------------------------------------------------------------------------- short pieces: nothing is lost


def two_lines(mm=50.0, **kw):
    return [member(channel("A", [pad(), line(mm), pad()]), drive=EDGE, **kw),
            member(channel("B", [pad(), line(mm), pad()]), **kw)]


def in_a_row(lengths, start=10.0):
    """Sections of the given lengths (mm) one after the other on both members, from ``start``."""
    out, x = [], start
    for mm in lengths:
        out.append((mm, ("A", x, x + mm), ("B", x, x + mm)))
        x += mm
    return out


def test_a_short_section_takes_only_a_slice_of_a_long_neighbour():
    """0.05 mm of strong coupling between two long weak sections: joined to a slice, t_r/20 long; the totals
    are kept, and the rest of the neighbour keeps its own matrices."""
    ms = two_lines()
    sections, lcs = in_a_row([10, 0.05, 10]), [pair_matrices(0.1, 0.08), pair_matrices(0.3, 0.25),
                                               pair_matrices(0.1, 0.08)]
    built = group(ms, sections, lcs)
    assert_totals(built, ["A", "B"], sections, lcs)
    lines = [e for e in built.circuit.elements if isinstance(e, MTL)]
    assert len(lines) == 3
    short = min(lines, key=lambda e: e.length_m)
    assert RISE / 20 * DPM ** -1 * 0.95 <= short.length_m <= 1.2 * RISE / 20 / DPM
    assert sum(np.allclose(e.l_h_per_m, lcs[0][0], rtol=1e-12, atol=0) for e in lines) == 2
    assert [s["how"] for s in built.sections] == ["merged", "merged", "line"]
    assert 0.0 < built.merge_bound_pct_of_swing <= 0.5


def test_a_section_that_cannot_be_joined_is_lumped_with_its_mutual_terms():
    """0.05 mm alone (0.3 ps, t_r/20 = 5 ps): C/2-L-C/2 with coupled inductors, the totals kept. With a smooth
    edge the victim's peak is the same piece's as a line within 1 %, and the whole waveform within 2 % of that
    peak; at an ideal ramp's corners the lumped piece rings for under 1 ps, inside the stated bound."""
    sections, lcs = in_a_row([0.05]), [pair_matrices(0.3, 0.2)]
    x = np.linspace(0.0, 1.0, 201)
    smooth = Pwl(tuple(x * RISE / 0.6), tuple(SWING * (0.5 - 0.5 * np.cos(np.pi * x))))
    for drive in (smooth, EDGE):
        built, as_line = (group([member(channel("A", [pad(), line(50), pad()]), drive=drive, rise=rise),
                                 member(channel("B", [pad(), line(50), pad()]), rise=rise)], sections, lcs)
                          for rise in (RISE, None))                     # no edge given: nothing is lumped
        assert built.sections[0]["how"] == "lumped" and as_line.sections[0]["how"] == "line"
        assert any(isinstance(e, CoupledInductors) for e in built.circuit.elements)
        assert_totals(built, ["A", "B"], sections, lcs)
        got, want = (waves(b, 0.1e-12, 0.6e-9)[1]["B"] for b in (built, as_line))
        for pin in want:
            peak, worst = np.max(np.abs(want[pin])), np.max(np.abs(got[pin] - want[pin]))
            assert peak > 5e-5 * SWING
            if drive is smooth:
                assert abs(np.max(np.abs(got[pin])) - peak) <= 0.01 * peak and worst <= 0.02 * peak
            assert worst <= built.merge_bound_pct_of_swing / 100 * SWING


def test_three_unlike_members_lumped_keep_every_term():
    names = ["A", "B", "C"]
    ms = [member(channel(n, [pad(), line(30), pad()]), drive=EDGE if n == "A" else None) for n in names]
    sections = [(0.04, *((n, 10, 10.04) for n in names))]
    built = group(ms, sections, [UNLIKE_3])
    assert built.sections[0]["how"] == "lumped"
    assert_totals(built, names, sections, [UNLIKE_3])


@pytest.mark.parametrize("turned", [False, True])
def test_sections_that_list_the_members_in_another_order_are_joined_right(turned):
    """Unlike lines, the second section written from the other member (``turned``: the two run against each
    other, so the flag moves to the other member): each term goes to its own conductor, and the waveforms are
    those of the sections written alike."""
    ms = two_lines()
    lc = tuple(m[:2, :2] for m in UNLIKE_3)
    other = tuple(m[::-1, ::-1] for m in lc)
    a, b = [("A", 10, 10.5), ("A", 10.5, 11)], [("B", 10, 10.5), ("B", 10.5, 11)]
    if turned:
        b = [(*s, True) for s in b[::-1]]
        second = (0.5, b[1][:3], (*a[1], True))
    else:
        second = (0.5, b[1], a[1])
    alike = group(ms, [(0.5, a[0], b[0]), (0.5, a[1], b[1])], [lc, lc])
    mixed = group(ms, [(0.5, a[0], b[0]), second], [lc, other])
    assert [s["how"] for s in alike.sections] == ["merged"] * 2
    assert [s["how"] for s in mixed.sections] == ["merged"] * 2
    assert_totals(mixed, ["A", "B"], [(1.0,)], [lc])
    va, vb = (waves(x, 1e-12, 0.8e-9)[1] for x in (alike, mixed))
    assert max(np.max(np.abs(va[m][p] - vb[m][p])) for m in va for p in va[m]) <= 1e-12


def test_a_short_section_far_from_its_neighbours_impedance_stays_a_line():
    """Neither joined (its bound is over eps/2) nor lumped (over t_r/200): the step follows it."""
    ms = two_lines()
    lcs = [pair_matrices(), pair_matrices(0.2, 0.1, z0=120.0), pair_matrices()]
    built = group(ms, in_a_row([10, 0.5, 10]), lcs)
    assert built.sections[1]["how"] == "line"
    assert built.shortest_line_delay_s < RISE / 20 and built.limiting_line.startswith("mtl:")


def test_the_window_budget_keeps_the_largest_pieces_as_lines():
    """Many lumped sections, each inside eps/2, together over it: some stay lines, and the sum is within."""
    ms = two_lines()
    sections = [(0.06, ("A", 10 + 0.4 * i, 10.06 + 0.4 * i), ("B", 10 + 0.4 * i, 10.06 + 0.4 * i))
                for i in range(8)]
    built = group(ms, sections, [pair_matrices()] * 8)
    hows = [s["how"] for s in built.sections]
    assert set(hows) == {"line", "lumped"}
    assert built.merge_bound_pct_of_swing <= 0.5 * (1 + 1e-9)
    assert_totals(built, ["A", "B"], sections, [pair_matrices()] * 8)


def test_the_window_budget_works_every_piece_out_once(monkeypatch):
    """Each piece it keeps as a line makes it go over the chain again: the same circuit as from scratch, with
    a small share of the matrix work."""
    ms, rng = two_lines(), np.random.default_rng(4)
    lcs = [pair_matrices(0.1, 0.07, z0=z) for z in rng.uniform(20.0, 150.0, 60)]
    sections = in_a_row(rng.uniform(0.02, 0.1, 60))
    modes, units, calls, passes = G._mtl.modal_decomposition, G._units, [], []
    monkeypatch.setattr(G._mtl, "modal_decomposition", lambda *a: calls.append(1) or modes(*a))
    built = group(ms, sections, lcs)
    kept, calls[:] = len(calls), []
    monkeypatch.setattr(G, "_units", lambda c, r, e, p, known: passes.append(1) or units(c, r, e, p, {}))
    scratch = group(ms, sections, lcs)
    assert repr(built.circuit.elements) == repr(scratch.circuit.elements)
    assert built.sections == scratch.sections and built.warnings == scratch.warnings
    assert built.merge_bound_pct_of_swing == scratch.merge_bound_pct_of_swing
    assert len(passes) >= 5 and kept < 0.4 * len(calls)


def conductor_delay_s(built, name):
    """A member's delay from pad to pad on the built circuit, by element: single lines, conductors of coupled
    lines (whose matrices here have no mutual term) and lumped pieces."""
    tot = 0.0
    for e in built.circuit.elements:
        if isinstance(e, TLine) and f"NET_{name}/" in e.name:
            tot += e.delay_s
        elif isinstance(e, MTL):
            k = next((i for i, x in enumerate(e.near_nodes) if x.endswith(f".{name}")), None)
            if k is not None:
                tot += e.length_m * math.sqrt(e.l_h_per_m[k][k] * e.c_f_per_m[k][k])
        elif isinstance(e, Inductor) and f"NET_{name}/" in e.name:
            c = sum(x.c_f for x in built.circuit.elements
                    if isinstance(x, Capacitor) and x.name.startswith(e.name.replace("lline", "cline")))
            tot += math.sqrt(e.l_h * c)
    return tot


@pytest.mark.parametrize("rise", [None, RISE, 1e-9])
@pytest.mark.parametrize("reverse", [False, True])
def test_every_track_is_built_once(rise, reverse):
    """Matrices without mutual terms, equal to the single lines: each member's delay and R_dc are those of its
    whole path, with pads (track over them), a pad inside the path, cuts that fall inside the segments, spans
    longer than the coupled length and sections that meet."""
    a = channel("A", [pad(0.6), line(8), line(12.3), pad(0.8), line(14), pad(0.4)], r_per_m=6.0)
    b = channel("B", [pad(0.5), line(17), line(23), pad(0.7)], r_per_m=4.0)
    ms = [member(a, drive=EDGE, rise=rise), member(b, rise=rise)]
    # A: 0.6 to 20.9 and 21.7 to 35.7 mm are line; the first section starts at the pad's edge
    spans_a = [(0.6, 10.6), (10.6, 10.9), (10.9, 20.9), (21.7, 30.0)]
    lengths = [10.0, 0.28, 9.9, 8.3]
    spans_b, x = [], 1.0
    for mm in lengths:
        spans_b.append((x, x + mm))
        x += mm
    if reverse:
        spans_b = [(40.0 - e, 40.0 - s, True) for s, e in spans_b]
    sections = [(mm, ("A", *sa), ("B", *sb)) for mm, sa, sb in zip(lengths, spans_a, spans_b)]
    built = group(ms, sections, [pair_matrices(0.0, 0.0)] * 4)
    assert built.circuit is not None, built.issues
    for name, inp in (("A", a), ("B", b)):
        track_mm = inp.paths[0].extraction.regions[-1].end_mm                    # pad centre to pad centre
        assert conductor_delay_s(built, name) == pytest.approx(track_mm * 1e-3 * DPM, rel=1e-9, abs=0.0)
        ohms = sum(e.r_ohm for e in built.circuit.elements if isinstance(e, Resistor)
                   and e.name.startswith("rdc:")
                   and (f"NET_{name}/" in e.name or e.name.endswith(f".{name}")))
        r_per_m = {"A": 6.0, "B": 4.0}[name]
        want = r_per_m * 1e-3 * sum(s.length_mm for s in inp.paths[0].extraction.segments)
        assert ohms == pytest.approx(want, rel=1e-9)


def test_a_pads_capacitance_loses_the_same_track_as_alone():
    """The track over a pad beside a coupled section is a line of its own: the pad's C gives it up once, as
    in the member's single circuit."""
    a = channel("A", [pad(0.6, c_f=0.3e-12), line(30), pad(0.6, c_f=0.3e-12)])
    b = channel("B", [pad(), line(30.6), pad()])
    ms = [member(a, drive=EDGE), member(b)]
    built = group(ms, [(30, ("A", 0.6, 30.6), ("B", 0, 30))], [pair_matrices()])
    alone = B.build_channel(a, ends=ms[0].ends)

    def pads(circuit):
        return sorted(e.c_f for e in circuit.elements
                      if isinstance(e, Capacitor) and e.name.startswith("cpad:"))
    assert len(pads(built.circuit)) == 2
    assert pads(built.circuit) == pytest.approx(pads(alone.circuit), rel=1e-12, abs=0.0)


def test_a_longer_member_keeps_its_skew():
    """B's span is 2 mm longer than the coupled length: its edge arrives 2 mm x 6 ps/mm later."""
    a, b = channel("A", [pad(), line(40), pad()]), channel("B", [pad(), line(42), pad()])
    ms = [member(a, drive=EDGE), member(b, drive=EDGE)]
    built = group(ms, [(20, ("A", 10, 30), ("B", 10, 32))], [pair_matrices(0.0, 0.0)])
    t, v = waves(built, 0.25e-12, 0.6e-9)
    at = [np.interp(0.25, v[n][f"{n}2.1"], t) for n in "AB"]
    assert at[1] - at[0] == pytest.approx(12e-12, abs=0.05e-12)


def test_a_slot_between_two_sections_stays_between_them():
    a = channel("A", [pad(), line(20), line(20), pad()], slot_at_mm=20.0)
    b = channel("B", [pad(), line(40), pad()])
    built = group([member(a, drive=EDGE), member(b)],
                  [(20, ("A", 0, 20), ("B", 0, 20)), (20, ("A", 20, 40), ("B", 20, 40))],
                  [pair_matrices()] * 2)
    slot = next(e for e in built.circuit.elements if e.name.startswith("lslot:"))
    lines = [e for e in built.circuit.elements if isinstance(e, MTL)]
    assert len(lines) == 2 and slot.a in lines[0].far_nodes
    r = next(e for e in built.circuit.elements if isinstance(e, Resistor) and e.b == lines[1].near_nodes[0])
    assert r.a == slot.b


def test_members_may_share_part_names_and_rails():
    """An array's two halves in two members, each with a pull-up to one rail."""
    ms = []
    for name, drive in (("A", EDGE), ("B", None)):
        inp = channel(name, [pad(), line(20), pad(0.0, f"RN1.{name}"), line(20), pad()])
        inp = dataclasses.replace(inp, observe_pins=(), shunt_parts=(
            B.PartInputs("RN1", "resistor", "shunt", "R", 1000.0, (f"RN1.{name}", "RN1.8"),
                         (f"NET_{name}", "+3V3"), "+3V3", 3.3),))
        ms.append(member(inp, drive=drive))
    built = group(ms, [(20, ("A", 0, 20), ("B", 0, 20))], [pair_matrices()])
    assert built.circuit is not None, built.issues
    assert sum(isinstance(e, Resistor) and e.r_ohm == 1000.0 for e in built.circuit.elements) == 2


# --------------------------------------------------------------------------------------- refusals


def test_what_does_not_fit_is_refused():
    ms = two_lines()
    lc = pair_matrices()
    whole = [(20, ("A", 10, 30), ("B", 10, 30))]
    for sections, lcs in ((whole, []),                                                    # no matrix for it
                          ([(20, ("A", 10, 30), ("X", 10, 30))], [lc]),                   # not a member
                          ([(20, ("A", 10, 30), ("B", 10, 25))], [lc])):        # shorter than coupled
        with pytest.raises(B.BuildError):
            group(ms, sections, lcs)
    with pytest.raises(B.BuildError):
        G.build_group([ms[0], ms[0]], geometry(ms), [])
    with pytest.raises(B.BuildError):
        group(ms, whole, [lc], eps=0.0)

    over = group(ms, whole + [(10, ("A", 25, 35), ("B", 30, 40))], [lc] * 2)
    assert over.circuit is None and any(i.kind == B.COUNTED_TWICE for i in over.issues)
    bad = group(ms, whole, [(lc[0], -lc[1])])
    assert bad.circuit is None and "positive definite" in bad.issues[0].message
    a = channel("A", [pad(), line(20), pad(1.0), line(20), pad()])
    past = group([member(a, drive=EDGE), ms[1]], whole, [lc])        # over A's middle pad
    assert past.circuit is None and any("region" in i.message for i in past.issues)
    part = B.PartInputs("R9", "resistor", "shunt", "R", 100.0, ("A2.1", "Z9.1"), ("NET_A", "NET_Z"))
    lost = group(ms, whole, [lc], across_parts=(part,))
    assert lost.circuit is None and "Z9.1" in lost.issues[0].message
    same = channel("B", [pad(), line(50), pad()], net="NET_A")
    assert group([ms[0], member(same)]).circuit is None
    blocked = dataclasses.replace(ms[1].inputs, issues=(B.BuildIssue(B.NO_VALUE, "no value", ("R1",)),))
    out = group([ms[0], member(blocked)])
    assert out.circuit is None and out.issues[0].message.startswith("B: ")


# ------------------------------------------------------------------------------------ a real board


@pytest.mark.skipif("rust" not in __import__("coppernicus.engine.meshing", fromlist=["x"]).available(),
                    reason="the rust mesher (coppermesh) is not installed")
def test_two_channels_of_a_board(tmp_path, monkeypatch):
    """Two parallel tracks of a synthetic board, their inputs from ``channel_inputs``: with sections over the
    stretch between the pads, nothing of either path is lost against its single circuit."""
    import test_si_build as cases
    from shapely.geometry import box

    from coppernicus.engine.si import extract as X
    from coppernicus.engine.synthetic import IN1, F, SyntheticBoard
    from coppernicus.project import SiChannel, SiDriver, SiReceiver, SiReferenceNet
    monkeypatch.setenv(X.CACHE_ENV, str(tmp_path))
    b = SyntheticBoard("si_group_pair", syn.si_stackup())
    for k, net in enumerate(("SIG", "AGG")):
        y = 0.7 * k
        b.square_pad(f"U{2 * k + 1}", "1", net, 0.0, y, 0.5, value="DRIVER")
        b.square_pad(f"U{2 * k + 2}", "1", net, 30.0, y, 0.5, value="RECEIVER")
        b.track(net, F, cases.W, (0.0, y), (30.0, y))
    b.zone("GND", IN1, box(-5, -10, 35, 10))
    ms = []
    for k, net in enumerate(("SIG", "AGG")):
        ch = SiChannel(net, reference_nets=[SiReferenceNet("GND", True)],
                       driver=SiDriver(f"U{2 * k + 1}.1", confirmed=True),
                       receivers=[SiReceiver(f"U{2 * k + 2}.1", confirmed=True)])
        inp = B.channel_inputs(b.snapshot(), ch, STACKUP, t_r_s=RISE,
                               settings=X.ExtractorSettings(super_quick=True))
        assert not inp.issues
        ms.append(G.GroupMember(net, inp, B.ChannelEnds(
            B.ChannelEnd(inp.driver_pin, source(EDGE if k else Dc(0.0))),
            (B.ChannelEnd(inp.receiver_pins[0], load()),), RISE)))
    segs = [m.inputs.paths[0].extraction.segments for m in ms]
    lo, hi = max(s[0].start_mm for s in segs), min(s[-1].end_mm for s in segs)
    e = segs[0][0].extraction
    built = group(ms, [(hi - lo, ("SIG", lo, hi), ("AGG", lo, hi))],
                  [pair_matrices(z0=e.z_line_ohm, dpm=e.delay_s_per_m)])
    assert built.circuit is not None, built.issues
    for m in ms:
        alone = B.build_channel(m.inputs, ends=m.ends)
        want = sum(x.delay_s for x in alone.circuit.elements if isinstance(x, TLine))
        got = sum(x.delay_s for x in built.circuit.elements
                  if isinstance(x, TLine) and f"{m.inputs.paths[0].net}/" in x.name)
        coupled = sum(x.length_m for x in built.circuit.elements if isinstance(x, MTL)) * e.delay_s_per_m
        # the two members' Z differ slightly
        assert got + coupled == pytest.approx(want, rel=1e-3, abs=0.0)
    _, v = waves(built, 1e-12, 1e-9)
    assert 0.01 < np.max(np.abs(v["SIG"]["U1.1"])) < 0.1


# -------------------------------------------------------------------- the step against the victim's peak


def victim_case(kl=0.05, kc=0.04):
    built = whole_pair(pair_matrices(kl, kc), mm=61.7)[1]
    return built, list(built.probes["B"].values()), S.start_step(built.circuit, RISE).h0_s


def test_without_peak_probes_nothing_changes():
    built, probes, h0 = victim_case()
    plain = S.accept_transient(built.circuit, h0, 1.5e-9, swing_v=SWING)
    judged = S.accept_transient(built.circuit, h0, 1.5e-9, swing_v=SWING, peak_probes=probes)
    assert plain.peak_v is plain.peak_error_v is plain.peak_within_target is plain.peak_probe is None
    assert judged.halvings > plain.halvings and judged.within_target and judged.peak_within_target


def test_the_peaks_error_holds_against_the_exact_solution():
    """The error stated at the victim covers the true one, and is within 5 % of the peak or 1 mV."""
    built, probes, h0 = victim_case()
    acc = S.accept_transient(built.circuit, h0, 1.5e-9, swing_v=SWING, peak_probes=probes)
    want = exact_pair(acc.result.times_s, pair_matrices(0.05, 0.04), 0.0617)
    near, far = (acc.result.node_voltages_v[p] for p in probes)
    true = max(np.max(np.abs(near - want.near_2_v)), np.max(np.abs(far - want.far_2_v)))
    assert true <= acc.peak_error_v <= max(0.05 * acc.peak_v, 1e-3)
    peak = max(np.max(np.abs(want.near_2_v)), np.max(np.abs(want.far_2_v)))
    assert acc.peak_v == pytest.approx(peak, rel=0.05)
    assert any("victim's peak" in a for a in acc.assumptions)


def test_the_budget_stops_the_peaks_halving_and_says_so():
    built, probes, h0 = victim_case()
    plain = S.accept_transient(built.circuit, h0, 1.5e-9, swing_v=SWING)
    budget = S.RunBudget(max_steps=int(3.5 * 1.5e-9 / plain.step_s))
    acc = S.accept_transient(built.circuit, h0, 1.5e-9, swing_v=SWING, budget=budget, peak_probes=probes)
    assert acc.within_target and acc.peak_within_target is False
    assert acc.peak_error_v > 1e-3 and any("victim's peak not reached" in w for w in acc.warnings)


def test_a_jump_stops_the_peaks_halving():
    """A jump's interpolation bound does not shrink with h: the halving gives up after two, says so."""
    jump = Pwl((0.0, 1e-10, 1e-10), (0, 0, 0.002))
    built = group([member(channel("A", [pad(), line(61.7), pad()]), drive=jump),
                   member(channel("B", [pad(), line(61.7), pad()]))],
                  [(61.7, ("A", 0, 61.7), ("B", 0, 61.7))], [pair_matrices()])
    probes = list(built.probes["B"].values())
    acc = S.accept_transient(built.circuit, 5e-12, 1e-9, swing_v=SWING, peak_probes=probes)
    assert acc.halvings <= 3 and acc.peak_within_target is False
    assert any("less than a tenth" in w for w in acc.warnings)


def test_a_reused_run_carries_the_peaks_error():
    built, probes, h0 = victim_case()
    acc = S.accept_transient(built.circuit, h0, 1.5e-9, swing_v=SWING, peak_probes=probes)
    again = S.reuse_transient(built.circuit, acc, h0, 1.5e-9, swing_v=SWING, peak_probes=probes)
    assert again.reused and again.peak_error_v >= acc.peak_error_v and again.peak_v == acc.peak_v
    plain = S.accept_transient(built.circuit, h0, 1.5e-9, swing_v=SWING)
    with pytest.raises(ValueError, match="peak"):
        S.reuse_transient(built.circuit, plain, h0, 1.5e-9, swing_v=SWING, peak_probes=probes)
    with pytest.raises(ValueError, match="nowhere"):
        S.accept_transient(built.circuit, h0, 1.5e-9, swing_v=SWING, peak_probes=["nowhere"])


# ----------------------------------------------------------------------------------- coupled inductors


def test_coupled_inductors_against_their_modes():
    """Two equal inductors with mutual M, a step behind R on the first, R at every other end: the sum and the
    difference of the currents are single R-L circuits of L + M and L - M (tau = L/2R)."""
    l_h, m_h, r, v = 5e-9, 2e-9, 50.0, 1.0
    c = Circuit(("s", "a1", "a2", "b1", "b2"), (
        VoltageSource("V", "s", GROUND, Step(0.0, v, 0.0, 0.0)), Resistor("R1", "s", "a1", r),
        Resistor("R2", "a2", GROUND, r), Resistor("R3", "b1", GROUND, r), Resistor("R4", "b2", GROUND, r),
        CoupledInductors("L", ("a1", "a2"), ("b1", "b2"), ((l_h, m_h), (m_h, l_h)))), ("b1", "b2"))
    res = simulate(c, 0.05e-12, 0.4e-9)
    t = res.times_s
    even, odd = (0.25 * v * (1 - np.exp(-t * 2 * r / x)) for x in (l_h + m_h, l_h - m_h))
    assert np.max(np.abs(res.node_voltages_v["b1"] - (even + odd))) <= 1e-4 * v
    assert np.max(np.abs(res.node_voltages_v["b2"] - (even - odd))) <= 1e-4 * v
    with pytest.raises(ValueError, match="positive definite"):
        Circuit(("a1", "a2"), (CoupledInductors("L", ("a1", "a2"), (GROUND, GROUND), ((1, 2), (2, 1))),))
