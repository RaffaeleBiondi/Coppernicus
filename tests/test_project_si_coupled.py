"""The project file's ``si.pairs`` and ``si.crosstalk`` keys (0.7.0): round trip, a project without
them written as before, every refusal naming the key, what is unconfirmed, and the pairs proposed
from net names. Synthetic names only."""

import copy

import pytest
import yaml

from coppernicus.engine.synthetic import save_snapshot, strip_board
from coppernicus.project import (
    Project,
    ProjectError,
    SiAggressor,
    SiCrosstalk,
    SiCrosstalkLimits,
    SiOtherNets,
    SiPair,
    SiPairLimits,
    SiPartValue,
    propose_pairs,
)
from coppernicus.service import ServiceError, Session


def _channel(name, ref="GND"):
    return {"name": name, "nets": [name], "reference_nets": [{"net": ref, "confirmed": True}]}


def _block():
    """The plan's YAML, with the channels it names."""
    extra = yaml.safe_load("""
pairs:
  - {name: CLK, p: CLK_P, n: CLK_N, confirmed: true,
     across_parts: {R9: {resistance_ohm: 100, from_value: "100R", confirmed: true}},
     limits: {zdiff_min_ohm: 90, zdiff_max_ohm: 110, zcm_min_ohm: 20, zcm_max_ohm: 40, skew_max_s: 1.0e-11}}
crosstalk:
  - name: DATA0
    victim: DATA0
    aggressors: auto
    max_aggressors: 4
    victim_states: [low, high]
    quiet_nets: [CFG0]
    other_nets: {swing_v: 3.3, edge_10_90_s: 1.0e-9, confirmed: true}
    limits: {noise_peak_v: 0.2}
""")
    return {"channels": [_channel(n) for n in ("CLK_P", "CLK_N", "DATA0", "DATA1")], **extra}


def _load(si):
    return Project.from_dict({"si": si}).si


def test_the_plans_yaml_loads_and_round_trips(tmp_path):
    si = _load(_block())
    assert si.pairs == [SiPair("CLK", "CLK_P", "CLK_N", True,
                               {"R9": SiPartValue("100R", resistance_ohm=100.0, confirmed=True)},
                               SiPairLimits(90.0, 110.0, 20.0, 40.0, 1e-11))]
    assert si.crosstalk == [SiCrosstalk("DATA0", "DATA0", "auto", 4, ("low", "high"), ["CFG0"],
                                        SiOtherNets(3.3, 1e-9, True), SiCrosstalkLimits(0.2))]
    assert si.pair("CLK") is si.pairs[0] and si.group("DATA0") is si.crosstalk[0]
    path = Project(si=si).save(tmp_path / "p.coppernicus.yml")
    loaded = Project.load(path)
    assert loaded.si == si
    first = path.read_bytes()
    loaded.save()
    assert path.read_bytes() == first


def test_listed_aggressors_and_other_values_round_trip(tmp_path):
    block = _block()
    block["crosstalk"][0].update(
        aggressors=[{"channel": "CLK", "direction": "fall", "delay_s": 2e-10},
                    {"channel": "DATA1", "direction": "rise"}],
        max_aggressors=8, victim_states=["high"])
    si = _load(block)
    group = si.crosstalk[0]
    assert group.aggressors == [SiAggressor("CLK", "fall", 2e-10), SiAggressor("DATA1", "rise", 0.0)]
    assert (group.max_aggressors, group.victim_states) == (8, ("high",))
    path = Project(si=si).save(tmp_path / "p.coppernicus.yml")
    assert Project.load(path).si == si


def test_a_group_of_two_keys_takes_the_defaults():
    block = _block()
    block["crosstalk"] = [{"name": "X", "victim": "CLK"}]
    group = _load(block).crosstalk[0]
    assert group == SiCrosstalk("X", "CLK")
    assert (group.aggressors, group.max_aggressors, group.victim_states) == ("auto", 4, ("low", "high"))
    assert group.other_nets is None and group.quiet_nets == []


def test_a_project_without_the_new_keys_is_written_as_before():
    block = _block()
    del block["pairs"], block["crosstalk"]
    written = Project(si=_load(block)).to_dict()["si"]
    assert list(written) == ["channels"]
    assert written["channels"] == block["channels"]


def _set(path, value):
    def change(block):
        node = block
        for key in path[:-1]:
            node = node[key]
        node[path[-1]] = value
    return change


AGG = ["crosstalk", 0, "aggressors"]
REFUSED = {
    "pair key": (_set(["pairs", 0, "gap"], 1), ["pair CLK", "gap"]),
    "pair limit key": (_set(["pairs", 0, "limits", "zdiff_ohm"], 100), ["pair CLK", "zdiff_ohm"]),
    "across part key": (_set(["pairs", 0, "across_parts", "R9", "rail_v"], 1), ["R9", "rail_v"]),
    "across part without value": (_set(["pairs", 0, "across_parts", "R9"], {"confirmed": True}),
                                  ["R9", "resistance_ohm"]),
    "across part also a channel's": (_set(["channels", 0, "shunt_parts"],
                                          {"R9": {"resistance_ohm": 100}}), ["pair CLK", "R9", "CLK_P"]),
    "pair without n": (_set(["pairs", 0, "n"], None), ["pair CLK", "n"]),
    "pair channel": (_set(["pairs", 0, "n"], "CLK_X"), ["pair CLK", "n", "CLK_X"]),
    "p is n": (_set(["pairs", 0, "n"], "CLK_P"), ["pair CLK", "p", "n", "CLK_P"]),
    "pair named as a channel": (_set(["pairs", 0, "name"], "DATA1"), ["pair DATA1", "name"]),
    "pair twice": (lambda b: b["pairs"].append(copy.deepcopy(b["pairs"][0])), ["pair", "CLK"]),
    "references": (_set(["channels", 1, "reference_nets"], [{"net": "GND2", "confirmed": True}]),
                   ["pair CLK", "reference_nets", "CLK_P", "CLK_N"]),
    "zdiff": (_set(["pairs", 0, "limits", "zdiff_min_ohm"], 110), ["zdiff_min_ohm", "zdiff_max_ohm"]),
    "zcm": (_set(["pairs", 0, "limits", "zcm_max_ohm"], 10), ["zcm_min_ohm", "zcm_max_ohm"]),
    "skew": (_set(["pairs", 0, "limits", "skew_max_s"], 0), ["skew_max_s"]),
    "group key": (_set(["crosstalk", 0, "window"], 1), ["crosstalk DATA0", "window"]),
    "group limit key": (_set(["crosstalk", 0, "limits", "noise_v"], 1), ["noise_v"]),
    "noise": (_set(["crosstalk", 0, "limits", "noise_peak_v"], 0), ["noise_peak_v"]),
    "group twice": (lambda b: b["crosstalk"].append(copy.deepcopy(b["crosstalk"][0])),
                    ["crosstalk", "DATA0"]),
    "victim": (_set(["crosstalk", 0, "victim"], "NOPE"), ["victim", "NOPE"]),
    "no victim": (_set(["crosstalk", 0, "victim"], None), ["crosstalk DATA0", "victim"]),
    "aggressors text": (_set(AGG, "all"), ["aggressors", "all"]),
    "aggressors empty": (_set(AGG, []), ["aggressors"]),
    "aggressor key": (_set(AGG, [{"channel": "DATA1", "direction": "rise", "delay": 0}]), ["delay"]),
    "aggressor unknown": (_set(AGG, [{"channel": "NOPE", "direction": "rise"}]), ["channel", "NOPE"]),
    "aggressor twice": (_set(AGG, [{"channel": "DATA1", "direction": "rise"}] * 2), ["DATA1", "twice"]),
    "aggressor in a listed pair": (_set(AGG, [{"channel": "CLK", "direction": "rise"},
                                              {"channel": "CLK_P", "direction": "rise"}]),
                                   ["aggressors", "CLK_P"]),
    "direction": (_set(AGG, [{"channel": "DATA1", "direction": "up"}]), ["direction", "up"]),
    "no direction": (_set(AGG, [{"channel": "DATA1"}]), ["direction"]),
    "delay": (_set(AGG, [{"channel": "DATA1", "direction": "rise", "delay_s": -1e-12}]), ["delay_s"]),
    "own aggressor": (_set(AGG, [{"channel": "DATA0", "direction": "rise"}]),
                      ["aggressors", "DATA0", "victim"]),
    "pair holding the victim": (lambda b: b["crosstalk"][0].update(
        victim="CLK_N", aggressors=[{"channel": "CLK", "direction": "rise"}]),
        ["aggressors", "CLK", "CLK_N"]),
    "member of the victim pair": (lambda b: b["crosstalk"][0].update(
        victim="CLK", aggressors=[{"channel": "CLK_P", "direction": "rise"}]),
        ["aggressors", "CLK_P", "CLK"]),
    "max 0": (_set(["crosstalk", 0, "max_aggressors"], 0), ["max_aggressors"]),
    "max 9": (_set(["crosstalk", 0, "max_aggressors"], 9), ["max_aggressors"]),
    "max text": (_set(["crosstalk", 0, "max_aggressors"], 2.5), ["max_aggressors"]),
    "states empty": (_set(["crosstalk", 0, "victim_states"], []), ["victim_states"]),
    "states": (_set(["crosstalk", 0, "victim_states"], ["mid"]), ["victim_states"]),
    "states twice": (_set(["crosstalk", 0, "victim_states"], ["low", "low"]), ["victim_states"]),
    "quiet not a list": (_set(["crosstalk", 0, "quiet_nets"], "CFG0"), ["quiet_nets"]),
    "quiet twice": (_set(["crosstalk", 0, "quiet_nets"], ["CFG0", "CFG0"]), ["quiet_nets", "CFG0"]),
    "quiet and aggressor": (lambda b: b["crosstalk"][0].update(
        quiet_nets=["CLK_N"], aggressors=[{"channel": "CLK", "direction": "rise"}]),
        ["quiet_nets", "CLK_N", "CLK"]),
    "quiet and aggressor's name": (lambda b: (b["channels"][3].pop("nets"), b["crosstalk"][0].update(
        quiet_nets=["DATA1"], aggressors=[{"channel": "DATA1", "direction": "rise"}])),
        ["quiet_nets", "DATA1"]),
    "other nets key": (_set(["crosstalk", 0, "other_nets", "model"], "x"), ["other_nets", "model"]),
    "no swing": (_set(["crosstalk", 0, "other_nets"], {"edge_10_90_s": 1e-9}), ["swing_v"]),
    "swing 0": (_set(["crosstalk", 0, "other_nets", "swing_v"], 0), ["swing_v"]),
    "no edge": (_set(["crosstalk", 0, "other_nets"], {"swing_v": 1}), ["edge_10_90_s"]),
    "edge 0": (_set(["crosstalk", 0, "other_nets", "edge_10_90_s"], 0), ["edge_10_90_s"]),
}


@pytest.mark.parametrize("case", REFUSED)
def test_a_wrong_entry_is_refused_naming_the_key(case):
    change, words = REFUSED[case]
    block = _block()
    change(block)
    with pytest.raises(ProjectError) as e:
        _load(block)
    for word in words:
        assert word in str(e.value)


def test_save_refuses_what_load_would_refuse(tmp_path):
    si = _load(_block())
    si.crosstalk[0].aggressors = []          # not to be written as "auto"
    with pytest.raises(ProjectError, match="aggressors"):
        Project(si=si).save(tmp_path / "p.coppernicus.yml")
    assert not (tmp_path / "p.coppernicus.yml").exists()


def test_unconfirmed_lists_the_pair_its_parts_and_the_other_nets():
    block = _block()
    si = _load(block)
    assert si.pairs[0].unconfirmed() == [] and si.crosstalk[0].unconfirmed() == []
    del block["pairs"][0]["confirmed"], block["pairs"][0]["across_parts"]["R9"]["confirmed"]
    del block["crosstalk"][0]["other_nets"]["confirmed"]
    si = _load(block)
    assert si.pairs[0].unconfirmed() == ["pair CLK", "part across the pair R9"]
    assert si.crosstalk[0].unconfirmed() == ["drive of the nets with no channel (other_nets)"]


def test_propose_pairs_from_twelve_names():
    names = ["CLK_P", "CLK_N", "LVDS0P", "LVDS0N", "ETH+", "ETH-", "USB_DP", "USB_DM",
             "RESET_N", "EN_P", "EN_N1", "STOP"]
    assert len(names) == 12
    assert propose_pairs(names) == [("CLK_P", "CLK_N"), ("ETH+", "ETH-"), ("LVDS0P", "LVDS0N"),
                                    ("USB_DP", "USB_DM")]
    assert propose_pairs(["D+", "D-", "/usb/D_P", "/usb/D_N"]) == [("/usb/D_P", "/usb/D_N"), ("D+", "D-")]
    assert propose_pairs(["+", "-", "_P", "_N", "STOP", "STON", "WDP", "WDM"]) == []


def test_write_project_takes_the_new_keys(tmp_path):
    board = tmp_path / "s.kipi.json.gz"
    save_snapshot(strip_board(), board)
    session = Session(out_dir=tmp_path / "out")
    out = tmp_path / "power.coppernicus.yml"
    session.write_project(out, board_path=board, si=_block())
    assert Project.load(out).si == _load(_block())
    bad = _block()
    bad["pairs"][0]["n"] = "NOPE"
    with pytest.raises(ServiceError, match="NOPE"):
        session.write_project(out, si=bad, overwrite=True)
    assert Project.load(out).si == _load(_block())
