"""The HTML pages of crosstalk and of differential pairs (report.write_si_crosstalk_report and
write_si_pair_report), from the two synthetic documents in tests/data: every number is the document's,
nothing not judged looks like a pass, names are escaped and the page asks nothing of the network."""

import copy
import json
import re
import shutil
import subprocess
from importlib.resources import files
from pathlib import Path

import numpy as np
import pytest

from coppernicus import report
from coppernicus.results import SiCornerWaves

DATA = Path(__file__).parent / "data"
EVIL = 'N<img src="x">&'
EXTERNAL = ("http://", "https://", "<link", "@import", "url(http", "<iframe", "<img", "fetch(",
            "XMLHttpRequest")


def load(name):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def wave(pins, scale=1.0, n=200):
    t = np.linspace(0.0, 2e-9, n)
    bump = np.exp(-((t - 1e-9) / 2e-10) ** 2)
    return SiCornerWaves("typ", float(t[1]), t, {p: scale * (k + 1) * bump for k, p in enumerate(pins)})


def xwaves(doc):
    g = doc["groups"][0]
    return {g["name"]: [(r["label"], wave(["U1.1", "U2.1"], 0.1)) for r in g["runs"]]}


#: A victim path: 10 mm right, a quarter arc, 30 mm down (positions along it, as walk_doc counts them).
WALK = [
    {"kind": "track", "item": "a", "layers": ["F.Cu"], "width_mm": 0.2, "start_xy_mm": [0, 0],
     "end_xy_mm": [10, 0], "from_mm": 0.0, "to_mm": 10.0},
    {"kind": "arc", "item": "b", "layers": ["F.Cu"], "width_mm": 0.2, "start_xy_mm": [10, 0],
     "mid_xy_mm": [13.5355, 1.4645], "end_xy_mm": [15, 5], "from_mm": 10.0, "to_mm": 17.854},
    {"kind": "via", "item": "v", "layers": ["F.Cu", "B.Cu"], "width_mm": 0.0, "start_xy_mm": [15, 5],
     "end_xy_mm": [15, 5], "from_mm": 17.854, "to_mm": 17.854},
    {"kind": "track", "item": "c", "layers": ["B.Cu"], "width_mm": 0.2, "start_xy_mm": [15, 5],
     "end_xy_mm": [15, 27], "from_mm": 17.854, "to_mm": 39.854},
]


def xpage(tmp_path, doc, **kw):
    return report.write_si_crosstalk_report(doc, tmp_path / "x.html", **kw).read_text(encoding="utf-8")


def ppage(tmp_path, doc, **kw):
    return report.write_si_pair_report(doc, tmp_path / "p.html", **kw).read_text(encoding="utf-8")


def row(page, key, value):
    m = re.search(rf'<tr data-{key}="{re.escape(value)}"[^>]*>(.*?)</tr>', page, re.S)
    assert m, f"no row data-{key}={value}"
    return re.findall(r"<td[^>]*>(.*?)</td>", m.group(1), re.S)


def text(cells):
    return " | ".join(re.sub(r"<[^>]+>", " ", c) for c in cells)


def plots(page):
    return [json.loads(x) for x in
            re.findall(r'<script type="application/json" class="si-plot-data">(.*?)</script>', page, re.S)]


def g4(x, scale=1.0):
    return format(x * scale, ".4g")


def test_crosstalk_ranking_holds_every_number(tmp_path):
    doc = load("si_crosstalk_doc.json")
    page = xpage(tmp_path, doc)
    g = doc["groups"][0]
    for a in g["aggressors"]:
        cells = text(row(page, "net", a["net"]))
        for x in (a["peak_v"], a["next_v"], a["fext_v"], a["error_v"], a["coupled_length_mm"], a["swing_v"]):
            assert g4(x) in cells, (a["net"], x)
        assert g4(a["rise_s"], 1e12) in cells and a["drive_source"].replace("'", "&#x27;") in cells
        s = a["sections"][0]
        for x in (s["start_mm"], s["end_mm"], s["gap_mm"]):
            assert g4(x) in cells
    assert "no confirmed channel" in text(row(page, "net", "AGG3"))
    assert "assumed" in text(row(page, "net", "AGG3"))
    assert "declared quiet by the user" in text(row(page, "net", "CFG0"))


def test_crosstalk_noise_verdicts_runs_and_sections(tmp_path):
    doc = load("si_crosstalk_doc.json")
    page = xpage(tmp_path, doc)
    g = doc["groups"][0]
    for key, value in g["noise"].items():
        if value:
            assert g4(value) + " V" in text(row(page, "noise", key)), key
        else:
            assert key in re.search(r'data-noise-zero="([^"]*)"', page).group(1).split(), key
    v = g["verdicts"][0]
    cells = text(row(page, "item", v["item"]))
    for x in (g4(v["value"]), g4(v["value_with_errors"]), g4(v["limit"]), "NOT JUDGED",
              v["reason"], "the user&#x27;s vinl_v"):
        assert x in cells
    for k, run in enumerate(g["runs"]):
        for end in run["ends"]:
            cells = text(row(page, "run", f"{k}:{end['probe']}"))
            for x in (g4(end["level_v"]), g4(end["peak_above_v"]), g4(end["peak_below_v"]),
                      g4(run["step_error_v"]), g4(run["step_s"], 1e12)):
                assert x in cells
    s = g["aggressors"][0]["sections"][0]
    cells = text(row(page, "section", "AGG1:0"))
    for x in (g4(s["kb"]), g4(s["kf_s_per_m"], 1e12), g4(s["next_v"]), g4(s["fext_v"]), s["layer"]):
        assert x in cells
    assert g["assumptions"][0] in page
    assert str(g["max_aggressors"]) in page


def test_not_judged_never_looks_like_a_pass(tmp_path):
    page = xpage(tmp_path, load("si_crosstalk_doc.json"))
    assert 'class="vb nj"' in page and 'class="vb pass"' not in page
    odd = load("si_crosstalk_doc.json")
    odd["verdict"] = odd["groups"][0]["verdict"] = "something_new"
    assert 'class="vb pass"' not in xpage(tmp_path, odd)


def test_a_section_not_judged_shows_it(tmp_path):
    doc = load("si_pair_doc.json")
    doc["pairs"][0]["profile"][0]["verdict"] = "not_judged"
    cells = text(row(ppage(tmp_path, doc), "section", "0"))
    assert "NOT JUDGED" in cells and "PASS" not in cells


def test_left_out_and_unsimulated_nets_are_in_the_page(tmp_path):
    doc = load("si_crosstalk_doc.json")
    a = doc["groups"][0]["aggressors"][1]
    a.update(state="left_out", reason="over max_aggressors")
    page = xpage(tmp_path, doc)
    cells = text(row(page, "net", "AGG2"))
    assert "Left out" in cells and "over max_aggressors" in cells
    assert "Not simulated" in text(row(page, "net", "AGG3"))


def test_crosstalk_waveforms_are_the_runs_given(tmp_path):
    doc = load("si_crosstalk_doc.json")
    waves = xwaves(doc)
    data = [p for p in plots(xpage(tmp_path, doc, waves=waves)) if "curves" in p][0]
    assert [c["label"] for c in data["curves"]] == [label for label, _ in waves["DATA0"]]
    assert [p["pin"] for p in data["probes"]] == ["U1.1", "U2.1"]
    w = waves["DATA0"][0][1]
    assert data["curves"][0]["v"]["U2.1"] == pytest.approx(w.voltages_v["U2.1"].tolist(), rel=1e-6, abs=0.0)
    assert data["curves"][0]["t"] == pytest.approx(w.times_s.tolist(), rel=1e-6, abs=0.0)
    far = data["probes"][1]
    assert [(t["name"], t["v"]) for t in far["thresholds"]] == [("VIL", 0.8), ("VIH", 2.0)]
    assert "No waveform" in xpage(tmp_path, doc)


def test_the_drawing_marks_the_stretches_with_and_without_a_walk(tmp_path):
    doc = load("si_crosstalk_doc.json")
    strip = xpage(tmp_path, doc)
    assert 'data-drawing="strip"' in strip
    walk = xpage(tmp_path, doc, walks={"DATA0": WALK})
    assert 'data-drawing="walk"' in walk
    for page in (strip, walk):
        marks = re.findall(r'data-from="([^"]+)" data-to="([^"]+)" data-net="([^"]+)"', page)
        assert marks and all((a, b) == ("5", "35") for a, b, _ in marks)
        assert "AGG1" in {n for _, _, n in marks} and "CFG0" not in {n for _, _, n in marks}


def test_only_the_stretches_of_the_paths_drawn_are_marked(tmp_path):
    doc = load("si_crosstalk_doc.json")
    a = doc["groups"][0]["aggressors"][0]
    a["sections"].append({**a["sections"][0], "start_mm": 6.0, "end_mm": 9.0, "path": 1})
    walk = [{**step, "path": 0} for step in WALK]
    found = re.findall(r'data-from="([^"]+)" data-to="([^"]+)"', xpage(tmp_path, doc, walks={"DATA0": walk}))
    assert found and set(found) == {("5", "35")}
    assert 'data-from="6"' in xpage(tmp_path, doc)


def test_a_document_without_the_later_fields_is_drawn(tmp_path):
    doc = load("si_crosstalk_doc.json")
    g = doc["groups"][0]
    for key in ("doubts", "added_lines", "hidden_aggressors"):
        del g[key]
    for key in ("merge_error_v", "hidden_v"):
        del g["noise"][key]
    for a in g["aggressors"]:
        for s in a["sections"]:
            del s["path"]
    page = xpage(tmp_path, doc, walks={"DATA0": [{**step, "path": 0} for step in WALK]})
    assert 'data-drawing="walk"' in page and 'data-net="AGG1"' in page


def test_names_are_escaped_and_nothing_is_fetched(tmp_path):
    doc = load("si_crosstalk_doc.json")
    g = doc["groups"][0]
    g["name"] = EVIL
    g["aggressors"][0]["net"] = EVIL
    page = xpage(tmp_path, doc, walks={EVIL: WALK}, waves={EVIL: [(EVIL, wave(["U1.1", "U2.1"]))]})
    pdoc = load("si_pair_doc.json")
    pdoc["pairs"][0]["name"] = EVIL
    pdoc["pairs"][0]["p"]["channel"] = EVIL
    ppg = ppage(tmp_path, pdoc, waves={EVIL: [(EVIL, wave(["U4.1", "U4.2"]))]})
    for p in (page, ppg):
        assert EVIL not in p and "N&lt;img" in p
        for bad in EXTERNAL:
            assert bad not in p, bad
        tags = re.sub(r'"[^"]*"', "", p)
        assert not re.search(r"<[a-z][^<>]*\s(src|href)=", tags)       # no element that loads anything


def test_a_document_without_a_solve(tmp_path):
    doc = load("si_crosstalk_doc.json")
    doc["groups"][0].update(runs=[], worst=None, noise=None, verdicts=[])
    page = xpage(tmp_path, doc)
    assert "No transient" in page and 'data-net="AGG1"' in page
    pdoc = load("si_pair_doc.json")
    pdoc["pairs"][0].update(corners={}, verdicts=[])
    assert "No transient" in ppage(tmp_path, pdoc)


def test_pair_holds_every_number(tmp_path):
    doc = load("si_pair_doc.json")
    pair = doc["pairs"][0]
    page = ppage(tmp_path, doc)
    s = pair["profile"][0]
    cells = text(row(page, "section", "0"))
    for key in ("start_mm", "end_mm", "length_mm", "width_p_mm", "width_n_mm", "gap_mm", "zodd_ohm",
                "zeven_ohm", "zdiff_ohm", "zcm_ohm", "zdiff_error_ohm", "zcm_error_ohm"):
        assert g4(s[key]) in cells, key
    assert "PASS" in cells
    for side in ("p", "n"):
        cells = text(row(page, "member", side))
        assert g4(pair[side]["length_mm"]) in cells and g4(pair[side]["delay_s"], 1e12) in cells
        assert g4(pair[f"uncoupled_length_{side}_mm"]) in cells
    for x in (f"{g4(pair['coupled_length_mm'])} mm", f"{g4(pair['length_difference_mm'])} mm",
              f"{g4(pair['delay_difference_s'], 1e12)} ps", g4(pair["limits"]["skew_max_s"], 1e12)):
        assert x in page
    r = pair["corners"]["typ"]["receivers"][0]
    cells = text(row(page, "skew", "typ:U4.1"))
    for key in ("v_diff_high_v", "v_diff_low_v", "cm_peak_to_peak_v"):
        assert g4(r[key]) in cells
    assert g4(r["skew_s"], 1e12) in cells
    v = pair["verdicts"][0]
    cells = text(row(page, "item", v["item"]))
    assert "101.2" in cells and "2.1" in cells and "90 to 110" in cells and "PASS" in cells
    assert "technical trial" in page.lower() and "R9" in page and "100" in page
    assert pair["assumptions"][0] in page


def test_pair_profile_and_waveforms(tmp_path):
    doc = load("si_pair_doc.json")
    waves = {"CLK": [("typ", wave(["U4.1", "U4.2"]))]}
    found = plots(ppage(tmp_path, doc, waves=waves))
    zdiff, zcm = [p for p in found if "routes" in p]
    sec = zdiff["routes"][0]["sections"][0]
    assert (sec["z_ohm"], sec["z_error_ohm"], sec["start_mm"], sec["end_mm"]) == (101.2, 2.1, 2.0, 48.0)
    assert {x["name"]: x["v"] for x in zdiff["limits"]} == {"zdiff_min_ohm": 90.0, "zdiff_max_ohm": 110.0}
    assert zcm["limits"] == [] and zcm["routes"][0]["sections"][0]["z_ohm"] == 33.0
    assert zcm["routes"][0]["sections"][0]["verdict"] != "pass"          # no Zcm limit: not a pass of Zcm
    data = [p for p in found if "curves" in p][0]
    v = {c["label"]: c["v"] for c in data["curves"]}
    w = waves["CLK"][0][1].voltages_v
    keys = [p["pin"] for p in data["probes"]]
    assert v["P, typ"][keys[0]] == pytest.approx(w["U4.1"].tolist(), rel=1e-6, abs=0.0)
    assert v["difference, typ"][keys[1]] == pytest.approx((w["U4.1"] - w["U4.2"]).tolist(), rel=1e-6, abs=0.0)
    assert v["common mode, typ"][keys[2]] == pytest.approx(
        ((w["U4.1"] + w["U4.2"]) / 2).tolist(), rel=1e-6, abs=0.0)


def test_the_disclaimer_of_super_quick_comes_first(tmp_path):
    doc = copy.deepcopy(load("si_pair_doc.json"))
    doc["disclaimer"] = "Super quick: no verdicts."
    page = ppage(tmp_path, doc)
    assert page.index("Super quick: no verdicts.") < page.index("<header>")


def test_the_profile_readout_names_the_pair_quantity(tmp_path):
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    js = files("coppernicus").joinpath("report_assets", "si_plots.js").read_text(encoding="utf-8")
    block = js[js.index("// pure (no DOM"):js.index("// end pure")]
    sec = {"z_ohm": 101.2, "z_error_ohm": 2.1, "estimate_reliable": True, "layer": "F.Cu", "width_mm": 0.15,
           "gap_mm": 0.2, "start_mm": 2, "end_mm": 48, "verdict": "pass"}
    script = tmp_path / "r.js"
    script.write_text(block + f"\nconsole.log(z0Text({json.dumps(sec)}, 'Zdiff'));\n", encoding="utf-8")
    out = subprocess.run(["node", str(script)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    assert "Zdiff 101.2" in out.stdout and "± 2.1" in out.stdout and "gap 0.2 mm" in out.stdout
    assert "extraction target" not in out.stdout


def marks_of(page):
    bar = re.search(r'<div class="noisebar">(.*?)</div>', page, re.S).group(1)
    return [(float(left), title) for left, title in
            re.findall(r'class="lim" style="left:([\d.]+)%" title="([^"]+)"', bar)]


def test_the_noise_bar_marks_the_room_to_the_threshold(tmp_path):
    doc = load("si_crosstalk_doc.json")
    top = 0.8 * 1.08
    [(left, title)] = marks_of(xpage(tmp_path, doc))
    assert title == "room to VIL 0.8 V" and left == pytest.approx(100 * 0.8 / top, abs=0.01)

    g = doc["groups"][0]                                          # held high at 3.3 V, VIH 2 V
    g["worst"] = {"run": 2, "probe": "U2.1", "peak_v": 0.11}
    g["noise"].update(simulated_v=0.11, total_v=0.148)
    g["verdicts"][0].update(victim_state="high", limit=2.0, limit_kind="min", value=3.19)
    [(left, title)] = marks_of(xpage(tmp_path, doc))
    assert title == "room to VIH 1.3 V" and left == pytest.approx(100 * 1.3 / (1.3 * 1.08), abs=0.01)


def test_a_pair_with_a_section_not_judged_shows_no_pass_above_it(tmp_path):
    doc = load("si_pair_doc.json")
    pair = doc["pairs"][0]
    reason = "101.2 ... 112.5 ohm straddles 110 ohm"
    pair["profile"].append(dict(pair["profile"][0], index=1, start_mm=48.0, end_mm=50.0, length_mm=2.0,
                                zdiff_ohm=109.5, zdiff_error_ohm=3.0, verdict="not_judged"))
    entry = dict(pair["verdicts"][0], section=1, value=109.5, value_error=3.0, verdict="not_judged",
                 reason=reason)
    pair["verdicts"].append(entry)
    pair["verdict"] = doc["verdict"] = "not_judged"
    doc["not_judged"] = [entry]
    page = ppage(tmp_path, doc)
    boxes = re.findall(r'<div class="verdictbox (\w+)">', page)
    assert boxes == ["nj", "nj"]
    assert "NOT JUDGED" in text(row(page, "section", "1"))


def test_the_page_shows_where_the_lines_run_apart(tmp_path):
    """The uncoupled stretch with its lengths and Z0s, its fail, and the length over a pad, only listed."""
    doc = load("si_pair_doc.json")
    pair = doc["pairs"][0]
    alone = dict(pair["profile"][0], coupled=False, zodd_ohm=None, zeven_ohm=None,
                 gap_mm=None, uncoupled_p_mm=2.0, uncoupled_n_mm=1.5, z0_p_ohm=79.8, z0_n_ohm=80.2, note="",
                 length_mm=2.0)
    pair["profile"] += [
        dict(alone, index=1, start_mm=0.0, end_mm=2.0, zdiff_ohm=160.0, verdict="fail"),
        dict(alone, index=2, start_mm=48.0, end_mm=50.0, zdiff_ohm=None, zcm_ohm=None, zdiff_error_ohm=None,
             zcm_error_ohm=None, verdict="", note="over the lines' own copper (pad): no line impedance")]
    entry = dict(pair["verdicts"][0], section=1, coupled=False, value=160.0, verdict="fail", reason="above")
    pair["verdicts"].insert(0, entry)
    pair["verdict"] = doc["verdict"] = "fail"
    doc["failed"] = [entry]
    page = ppage(tmp_path, doc)
    cells = text(row(page, "section", "1"))
    for words in ("no: 2 mm of P (Z0 79.8", "1.5 mm of N (Z0 80.2", "160", "FAIL"):
        assert words in cells, words
    assert "own copper (pad)" in text(row(page, "section", "2"))
    assert "NOT" not in text(row(page, "section", "2"))
    assert "1 (uncoupled)" in text(row(page, "item", "zdiff_ohm"))
    (zdiff,) = [p for p in plots(page) if p.get("quantity") == "Zdiff"]
    assert [s["dashed"] for s in zdiff["routes"][0]["sections"]] == [False, True, True]


def test_a_curve_flat_but_for_rounding_gets_a_drawable_span(tmp_path):
    """A symmetric pair's common mode: the axis must not span a rounding (its ticks never ended)."""
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    js = files("coppernicus").joinpath("report_assets", "si_plots.js").read_text(encoding="utf-8")
    block = js[js.index("// pure (no DOM"):js.index("// end pure")]
    script = tmp_path / "pad.js"
    script.write_text(block + "\nconst [a, b] = pad(1.65, 1.65 + 4e-16, 0.06);\n"
                      "console.log(b - a, niceTicks(a, b, 6).length);\n", encoding="utf-8")
    out = subprocess.run(["node", str(script)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    span, ticks = out.stdout.split()
    assert float(span) > 0.01 and 1 < int(ticks) < 20


SKEW_KEYS = ("skew_error_s", "skew_step_error_s", "skew_line_error_s", "skew_error_reason")


def test_the_skew_is_given_with_its_error_and_its_parts(tmp_path):
    page = ppage(tmp_path, load("si_pair_doc.json"))
    assert "12 ± 0.5 ps" in text(row(page, "skew", "typ:U4.1"))
    cells = text(row(page, "skewerr", "typ:U4.1"))
    assert "12 ± 0.5 ps" in cells and "0.2" in cells and "0.3" in cells and "Not judged" not in cells
    cells = text(row(page, "item", "skew_s"))
    assert "12 ± 0.5 ps" in cells and "max 20 ps" in cells and "PASS" in cells


def test_a_document_without_the_skew_error_keys_renders(tmp_path):
    doc = load("si_pair_doc.json")
    pair = doc["pairs"][0]
    for key in SKEW_KEYS:
        pair["corners"]["typ"]["receivers"][0].pop(key)
    pair["verdicts"] = pair["verdicts"][:1]
    page = ppage(tmp_path, doc)
    assert "12 ps (error not known)" in text(row(page, "skew", "typ:U4.1"))
    assert "12 ps (error not known)" in text(row(page, "skewerr", "typ:U4.1"))


def test_an_unreliable_skew_error_says_why_and_is_not_judged(tmp_path):
    doc = load("si_pair_doc.json")
    pair = doc["pairs"][0]
    why = "a stretch of N has no reliable delay error"
    pair["corners"]["typ"]["receivers"][0].update(skew_error_s=None, skew_line_error_s=None,
                                                  skew_error_reason=why)
    pair["verdicts"][1].update(value_error=None, verdict="not_judged", reason=why)
    pair["verdict"] = doc["verdict"] = "not_judged"
    page = ppage(tmp_path, doc)
    cells = text(row(page, "skewerr", "typ:U4.1"))
    assert "Not judged" in cells and why in cells and "12 ps (error not known)" in cells
    cells = text(row(page, "item", "skew_s"))
    assert "NOT JUDGED" in cells and "PASS" not in cells and why in cells
    assert re.findall(r'<div class="verdictbox (\w+)">', page) == ["nj", "nj"]


def test_a_pair_without_path_and_with_an_entry_without_limit_still_renders(tmp_path):
    """``path`` is optional in ``profile``; "coupling_modelled" has neither a value nor a limit."""
    doc = load("si_pair_doc.json")
    (pair,) = doc["pairs"]
    for s in pair["profile"]:
        assert s.pop("path") == 0
    pair["verdicts"].append({"pair": "CLK", "item": "coupling_modelled", "value": None, "value_error": None,
                             "limit": None, "limit_kind": None, "source": None, "verdict": "not_judged",
                             "reason": "N crosses P", "section": None})
    text = report.write_si_pair_report(doc, tmp_path / "r.html").read_text(encoding="utf-8")
    assert "Zdiff" in text and "N crosses P" in text


def test_the_noise_total_says_why_it_is_larger_than_the_waveform(tmp_path):
    doc = load("si_crosstalk_doc.json")
    noise = doc["groups"][0]["noise"]
    noise["hidden_v"] = 0.0
    noise["pads_vias_v"] = None
    noise["total_v"] = None
    doc["groups"][0]["hidden_aggressors"] = [{"net": "AGG2", "channel": None, "hidden_by": ["AGG1"],
                                              "noise_v": 0.02}]
    page = xpage(tmp_path, doc)
    assert "hidden_v" in re.search(r'data-noise-zero="([^"]*)"', page).group(1)
    assert "not known" in text(row(page, "noise", "pads_vias_v"))
    assert "not known" in text(row(page, "noise", "total_v"))
    assert "show the simulated part only" in page and "AGG2 behind AGG1 (0.02 V)" in page
    assert "not known: at pads and vias (estimate), so the total is not known" in page


def test_the_first_lines_say_why_it_is_not_judged(tmp_path):
    doc = load("si_crosstalk_doc.json")
    g = doc["groups"][0]
    doubt = "the bound on the copper not looked at rests on an assumed drive"
    g["doubts"] = [doubt]
    base = {**g["verdicts"][0], "verdict": "not_judged"}
    straddle = {**base, "item": "noise_peak_v", "value": 0.05, "value_with_errors": 0.6, "limit": 0.1,
                "reason": "straddles its limit 0.1 V: 0.05 V simulated; more"}
    g["verdicts"] = [{**base, "reason": f"AGG3: its drive is assumed (no confirmed channel); {doubt}"},
                     straddle]
    page = xpage(tmp_path, doc)
    first = page[:page.index("<h2>")]
    assert f"{g['name']}: {doubt}" in first
    why = re.findall(r'<ul class="why">(.*?)</ul>', page, re.S)[1]
    assert why.count("<li>") == 3 and why.count(doubt) == 1
    assert "AGG3: its drive is assumed (no confirmed channel)" in why
    assert "inside the error band: noise_peak_v" in why and "0.6 V with everything added" in why


def test_curves_that_share_a_label_are_named_by_their_run(tmp_path):
    doc = load("si_crosstalk_doc.json")
    runs = doc["groups"][0]["runs"]
    pairs = xwaves(doc)["DATA0"]
    page = xpage(tmp_path, doc, waves={"DATA0": [("typ", w) for _, w in pairs]})
    names = json.dumps(plots(page))
    assert all(r["label"] in names for r in runs)


def test_a_long_list_is_folded_and_an_ecl_driver_is_said(tmp_path):
    doc = load("si_pair_doc.json")
    doc["pairs"][0]["assumptions"] = [f"note {k}" for k in range(20)] + ["ECL output taken as a follower"]
    page = ppage(tmp_path, doc)
    assert "Assumptions of this pair (21)</summary>" in page
    assert '<p class=warnline>Reduced accuracy. ECL output taken as a follower</p>' in page


def test_the_skew_says_what_it_holds_or_why_there_is_none(tmp_path):
    doc = load("si_pair_doc.json")
    doc["assumptions"].append("it holds the drivers' own rise and fall")
    assert "<p class=muted>it holds the drivers&#x27; own rise and fall</p>" in ppage(tmp_path, doc)
    (pair,) = doc["pairs"]
    pair["corners"], pair["verdict"] = {}, "not_judged"
    pair["verdicts"] = [{"pair": "CLK", "item": "skew_s", "value": None, "value_error": None,
                         "limit": 35e-12, "limit_kind": "max", "source": None, "verdict": "not_judged",
                         "reason": "extracted only, no waveform", "section": None}]
    page = ppage(tmp_path, doc)
    assert "Skew not judged: extracted only, no waveform" in page
    assert "CLK: skew_s: extracted only, no waveform" in page[:page.index("<h2>")]
