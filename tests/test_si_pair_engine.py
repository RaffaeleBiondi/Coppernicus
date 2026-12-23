"""SI service, differential pairs (0.7.0) on the real coupled engine: ``solve_pair``'s impedances, lengths,
delays and copper paths of small synthetic boards, against closed forms and against each other."""

from __future__ import annotations

import pytest
from si_refs import closed_forms as cf

from coppernicus.engine import meshing
from coppernicus.engine import synthetic as SY
from coppernicus.engine.synthetic import IN1, IN2, B, F
from coppernicus.project import Project
from coppernicus.service import si as S
from coppernicus.service import si_pair as SP

pytestmark = pytest.mark.skipif("rust" not in meshing.available(), reason="needs the rust mesher")
THIN_MM = 3e-6                  # copper this thin is the closed forms' zero thickness (within 0.01 %)
DOC = 1e-6                      # documents round numbers to 7 significant digits


@pytest.fixture(scope="module", autouse=True)
def _own_cache(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path_factory.mktemp("si-cache")))
        yield


def _snapshot(*, w=(0.2, 0.2), gap=0.2, length=20.0, extra=0.0, layer=F, planes=(IN1,), copper=0.035, er=4.5,
              split=None, crossing=False, plane_to=None):
    """P (above) and N (below) from U3 to U4, straight, N ``extra`` longer. ``w``: P's and N's width;
    ``crossing``: N goes down to B.Cu near its end and crosses P there; ``plane_to``: the planes end at this
    x. ``split``: (x0, x1), each line cut there by a series resistor (R1 on P, R2 on N, pads at x0 and x1, the
    nets after it ..2)."""
    b = SY.SyntheticBoard("pair", SY.four_layer_stackup(copper=(copper,) * 4, diel=(0.2,) * 3, er=er))
    for pin, net, width, side, end in (("1", "CLK_P", w[0], 1.0, length),
                                       ("2", "CLK_N", w[1], -1.0, length + extra)):
        y, pad, last = side * 0.5 * (gap + width), min(0.1, width), net
        b.square_pad("U3", pin, net, 0.0, y, pad, layers=(layer,), value="DRIVER")
        if crossing and net == "CLK_N":
            b.track(net, F, width, (0.0, y), (15.0, y))
            b.typed_via(net, 15.0, y, (F, IN1, IN2, B), "through", 0.1, 0.18)
            b.track(net, B, width, (15.0, y), (15.0, 3.0))
            b.square_pad("U4", pin, net, 15.0, 3.0, pad, layers=(B,), value="RECEIVER")
            continue
        if split is None:
            b.track(net, layer, width, (0.0, y), (end, y))
        else:
            last = f"{net}2"
            b.track(net, layer, width, (0.0, y), (split[0], y))
            b.track(last, layer, width, (split[1], y), (end, y))
            for p, n, x in (("1", net, split[0]), ("2", last, split[1])):
                b.square_pad(f"R{pin}", p, n, x, y, pad, layers=(layer,), value="22")
        b.square_pad("U4", pin, last, end, y, pad, layers=(layer,), value="RECEIVER")
    for at in planes:
        SY._si_plane(b, at, (-10.0, -15.0, length + extra + 10.0 if plane_to is None else plane_to, 15.0),
                     holes=[(15.0, -0.5 * (gap + w[1]))] if crossing else ())
    return b.snapshot()


def _pair(folder, snapshot, *, swapped=False, limits=None, planes=("In1.Cu",), split=False, **kw):
    """The document of ``solve_pair(extract_only=True)`` for the pair CLK of ``snapshot``."""
    def channel(name, pin):
        part = {"resistance_ohm": 22.0, "from_value": "22", "confirmed": True}
        series = {"series_parts": {f"R{pin}": part}}
        return {"name": name, "nets": [name, f"{name}2"] if split else [name], **(series if split else {}),
                "reference_nets": {x: [{"net": "GND", "confirmed": True}] for x in planes},
                "driver": {"pin": f"U3.{pin}", "confirmed": True,
                           "simple": {"r_out_ohm": 50.0, "v_high_v": 1.8, "edge_10_90_s": 1e-10}},
                "receivers": [{"pin": f"U4.{pin}", "confirmed": True, "simple": {"c_in_f": 0.0}}]}
    folder.mkdir(parents=True, exist_ok=True)
    SY.save_snapshot(snapshot, folder / "board.kipi.json")
    p, n = ("CLK_N", "CLK_P") if swapped else ("CLK_P", "CLK_N")
    path = folder / "p.coppernicus.yml"
    Project.from_dict({"board": "board.kipi.json", "si": {
        "channels": [channel("CLK_P", 1), channel("CLK_N", 2)],
        "pairs": [{"name": "CLK", "p": p, "n": n, "confirmed": True, "limits": limits or {}}]}},
        path).save(path)
    return SP.solve_pair(path, extract_only=True, workers=1, out_dir=folder / "out", **kw)


@pytest.mark.parametrize("kind, w, gap, gate", [
    ("cohn", 0.15, 0.1, 0.0015), ("cohn", 0.15, 0.3, 0.0015),
    ("kj", 0.3, 0.15, 0.006), ("kj", 0.3, 0.6, 0.006)])
def test_zdiff_and_zcm_of_a_board_follow_cohn_and_kirschning_jansen(tmp_path, kind, w, gap, gate):
    """From the board file to the document: a coupled stripline between two planes, a coupled microstrip."""
    if kind == "cohn":
        ref = cf.cohn_coupled_stripline(w, gap, 0.4 + THIN_MM, 4.0)
        board, planes = dict(layer=IN2, planes=(IN1, B), er=4.0), ("In1.Cu", "B.Cu")
    else:
        ref = cf.kirschning_jansen_coupled_microstrip(w, gap, 0.2, 4.3)
        board, planes = dict(er=4.3), ("In1.Cu",)
    doc = _pair(tmp_path, _snapshot(w=(w, w), gap=gap, copper=THIN_MM, **board), planes=planes,
                limits={"zdiff_min_ohm": 1.0})
    (pair,) = doc["pairs"]
    (s,) = pair["profile"]
    assert s["zdiff_ohm"] == pytest.approx(2.0 * ref.z_odd_ohm, rel=gate)
    assert s["zcm_ohm"] == pytest.approx(0.5 * ref.z_even_ohm, rel=gate)
    assert s["zdiff_ohm"] == pytest.approx(2 * s["zodd_ohm"], rel=DOC) and s["symmetric"] is True
    assert s["gap_mm"] == pytest.approx(gap) and s["width_p_mm"] == pytest.approx(w)
    assert s["zdiff_error_ohm"] > 0.0 and s["layer"] == ("In2.Cu" if kind == "cohn" else "F.Cu")
    if not s["error_reliable"]:              # an error that is no bound: never a pass, however wide the limit
        assert doc["verdict"] == "not_judged" and "no reliable error" in pair["verdicts"][0]["reason"]


def test_swapping_p_and_n_changes_the_sign_of_the_differences_and_nothing_else(tmp_path):
    board = _snapshot(w=(0.3, 0.2), extra=5.0)
    (a,), (b,) = (_pair(tmp_path / str(x), board, swapped=x, quick=True)["pairs"] for x in (False, True))
    (s,), (t,) = a["profile"], b["profile"]
    for key in ("zodd_ohm", "zeven_ohm", "zdiff_ohm", "zcm_ohm", "zdiff_error_ohm", "length_mm", "gap_mm"):
        assert s[key] == pytest.approx(t[key], rel=DOC), key
    assert (s["width_p_mm"], s["width_n_mm"]) == (t["width_n_mm"], t["width_p_mm"])
    assert a["p"] == b["n"] and a["n"] == b["p"]
    for key in ("length_difference_mm", "delay_difference_s"):
        assert a[key] == pytest.approx(-b[key], rel=DOC) and abs(a[key]) > 0.0
    assert a["uncoupled_length_p_mm"] == pytest.approx(b["uncoupled_length_n_mm"], rel=DOC)


def test_unequal_members_are_said_and_not_judged(tmp_path):
    (pair,) = _pair(tmp_path, _snapshot(w=(0.3, 0.15)), quick=True, limits={"zdiff_min_ohm": 1.0})["pairs"]
    assert pair["profile"][0]["symmetric"] is False
    assert pair["verdict"] == "not_judged" and "approximation" in pair["verdicts"][0]["reason"]


def test_the_extra_length_of_n_is_alone_and_is_its_delay(tmp_path):
    """N 5 mm longer: 5 mm more of single line, and the delay of 5 mm of N within 1 %."""
    (pair,) = _pair(tmp_path, _snapshot(extra=5.0), quick=True)["pairs"]
    assert pair["length_difference_mm"] == pytest.approx(5.0, rel=DOC)
    assert pair["uncoupled_length_n_mm"] - pair["uncoupled_length_p_mm"] == pytest.approx(5.0, rel=DOC)
    assert pair["coupled_length_mm"] + pair["uncoupled_length_p_mm"] == pytest.approx(20.0, rel=DOC)
    assert pair["delay_difference_s"] == pytest.approx(pair["n"]["delay_s"] * 5.0 / 25.0, rel=0.01)


def test_the_profile_and_the_copper_paths_count_from_the_driver(tmp_path):
    """Two nets on each line, a series resistor between them (its pads 1 mm apart): two paths. The profile's
    stretch on the second one, looked up in the held path of the same number, is where the copper is."""
    held = S.SiHeld()
    doc = _pair(tmp_path, _snapshot(split=(8.0, 9.0)), split=True, quick=True, held=held)
    (pair,) = doc["pairs"]
    assert {s["path"] for s in pair["profile"]} == {0, 1} and set(held.walks) == {"CLK_P", "CLK_N"}
    for name, y in (("CLK_P", 0.2), ("CLK_N", -0.2)):
        walks = held.walks[name]
        assert set(walks) == {0, 1} and walks[0][-1]["to_mm"] == pytest.approx(8.0)
        assert walks[1][0]["from_mm"] == pytest.approx(8.0) and walks[1][-1]["to_mm"] == pytest.approx(19.0)
        (track,) = [s for s in walks[1] if s["kind"] == "track"]
        assert track["start_xy_mm"] == pytest.approx([9.0, y])
        assert track["end_xy_mm"] == pytest.approx([20.0, y])
    for s in pair["profile"]:
        first, last = held.walks["CLK_P"][s["path"]][0], held.walks["CLK_P"][s["path"]][-1]
        assert first["from_mm"] <= s["start_mm"] < s["end_mm"] <= last["to_mm"] + 1e-6


def test_a_stretch_without_a_plane_is_blocked_and_holds_the_pair_back(tmp_path):
    (pair,) = _pair(tmp_path, _snapshot(plane_to=10.0), quick=True, limits={"zdiff_min_ohm": 1.0})["pairs"]
    blocked = [s for s in pair["profile"] if s["blocking"]]
    assert blocked and all("confirmed reference" in s["blocking"][0] for s in blocked)
    assert blocked[-1]["end_mm"] > 19.0 and pair["verdict"] == "not_judged"
    assert "no copper of a confirmed reference" in pair["verdicts"][-1]["reason"]


def test_a_crossing_is_not_modelled_and_holds_the_pair_back(tmp_path):
    (pair,) = _pair(tmp_path, _snapshot(crossing=True, planes=(IN1, IN2)), planes=("In1.Cu", "In2.Cu"),
                    quick=True, limits={"zdiff_min_ohm": 1.0})["pairs"]
    (own,) = [v for v in pair["verdicts"] if v["item"] == "coupling_modelled"]
    assert "CLK_N crosses CLK_P" in own["reason"] and own["verdict"] == pair["verdict"] == "not_judged"
    assert own["reason"] in "; ".join(pair["warnings"])
