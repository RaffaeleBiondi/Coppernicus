"""The project file's ``si:`` section (Task 1.7; spec A4, D7, D15).

Gates: round trip; an unknown key is an error naming it, at every level; the example projects
load and save byte-identical. Also D15 (plan amended 2026-12-02): a model references a file of
the user IBIS library by its name and sha256; loading checks only the form, so a project loads
without the library; resolve_si_models, before any SI use, raises with a hint on a file missing
from the library or another sha256 (nothing re-resolved); one driver per channel. The library
files here are synthetic bytes under ``tmp_path``, hashed in the test.
"""

import hashlib
import os
from pathlib import Path

import pytest
import yaml

from coppernicus.engine.synthetic import Strip, save_snapshot, strip_board
from coppernicus.project import (
    SI_CORNERS,
    IbisFileRef,
    IbisLibraryError,
    Project,
    ProjectError,
    SiChannel,
    SiCopper,
    SiDielectric,
    SiDriver,
    SiLimits,
    SiMaterials,
    SiModel,
    SiOptions,
    SiPartValue,
    SiProject,
    SiReceiver,
    SiReferenceNet,
    SiSimpleDriver,
    SiSolderMask,
    SiStackupVariant,
    SiStimulus,
    SiSweep,
    SiThresholds,
    file_sha256,
    ibis_library_file,
    resolve_si_models,
)
from coppernicus.service import ServiceError, Session

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = sorted((ROOT / "examples").glob("**/*.coppernicus.yml"))
IBS = b"[IBIS Ver] 5.0\n[File Name] fpga.ibs\n| synthetic test bytes, not a vendor file\n[End]\n"
PKG = b"[IBIS Ver] 5.0\n[File Name] fpga.pkg\n| synthetic test bytes\n[End]\n"
SHA_IBS = hashlib.sha256(IBS).hexdigest()
SHA_PKG = hashlib.sha256(PKG).hexdigest()


def _library(tmp_path: Path, files=(("fpga.ibs", IBS), ("fpga.pkg", PKG))) -> Path:
    """A library folder laid out as ``<library>/<sha256>/<name>``."""
    lib = tmp_path / "ibis-library"
    for name, data in files:
        folder = lib / hashlib.sha256(data).hexdigest()
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(data)
    lib.mkdir(exist_ok=True)
    return lib


def _full_si() -> SiProject:
    """Every key of the section away from its default (M1 fix wave, review S M7: the copper etch and
    the Z0 limits too, the two keys M1 added)."""
    return SiProject(
        materials=SiMaterials(
            dielectrics=[SiDielectric(("F.Cu", "In1.Cu"), epsilon_r=4.2, loss_tangent=0.018,
                                      source="laminate data sheet"),
                         SiDielectric(("In2.Cu", "B.Cu"), loss_tangent=0.0)],
            solder_mask=SiSolderMask(epsilon_r=3.5, source="mask data sheet"),
            copper=SiCopper(resistivity_ohm_m=1.72e-8, tempco_per_k=0.0039, source="fab",
                            etch_top_width_reduction_mm_per_mm=0.7)),
        models=[SiModel("fpga", IbisFileRef("fpga.ibs", SHA_IBS), component="FPGA",
                        package_pkg=IbisFileRef("fpga.pkg", SHA_PKG), package_model="fpga_pkg"),
                SiModel("adc", IbisFileRef("fpga.ibs", SHA_IBS), package_model="adc_pkg")],
        channels=[
            SiChannel(
                "CLK_ADC", nets=["CLK_ADC_R", "CLK_ADC"],
                series_parts={"R7": SiPartValue("33R", resistance_ohm=33.0, confirmed=True),
                              "R8": SiPartValue("0", resistance_ohm=0.0, confirmed=True),
                              "FB1": SiPartValue("600R@100MHz", inductance_h=1e-6, confirmed=True),
                              "C3": SiPartValue("DNP")},
                shunt_parts={"R9": SiPartValue("49R9", resistance_ohm=49.9, confirmed=True, rail_v=1.65),
                             "R10": SiPartValue("0", resistance_ohm=0.0, rail_v=0.0),
                             "C5": SiPartValue("10p", capacitance_f=1e-11)},
                reference_nets={"F.Cu": [SiReferenceNet("GND", True)],
                                "In1.Cu": [SiReferenceNet("GND", True), SiReferenceNet("+3V3")],
                                "B.Cu": []},
                driver=SiDriver("U3.F8", model="fpga", buffer="LVCMOS33_SLOW_12MA",
                                corners=("typ", "max"), confirmed=True),
                receivers=[SiReceiver("U9.4", c_in_f=3e-12, confirmed=True),
                           SiReceiver("U10.2", model="adc", buffer="IN_3V3",
                                      thresholds=SiThresholds(vinl_v=0.8, vinh_v=2.0)),
                           SiReceiver("J1.1", thresholds=SiThresholds(preset="jesd8_lvcmos33"))],
                observe=["U9.4", "R7.1"],
                stimulus=SiStimulus("clock", frequency_hz=2.5e7, duty=0.4, periods=3, delay_s=1e-9,
                                    stop_s=2e-7),
                limits=SiLimits(0.5, 0.4, 0.1, 0.1, 5e-9, 2e-9, 1e-10, 3e-9, 4e-9, z0_min_ohm=45.0,
                                z0_max_ohm=55.0),
                sweep=SiSweep(corners=("typ", "max"), series_r_ohm={"R7": [0.0, 22.0, 33.0]},
                              buffers=["LVCMOS33_SLOW_8MA", "LVCMOS33_FAST_12MA"],
                              c_load_f=[0.0, 5e-12])),
            SiChannel("DATA0", reference_nets=[SiReferenceNet("GND", True)],
                      driver=SiDriver("U3.A1", simple=SiSimpleDriver(
                          r_out_ohm=25.0, v_high_v=3.3, edge_10_90_s=1e-9, v_low_v=0.1, c_comp_f=2e-12)),
                      receivers=[SiReceiver("U9.5", c_in_f=0.0)],
                      stimulus=SiStimulus("prbs", order=9, seed=5, bit_count=100, ui_s=1e-9),
                      limits=SiLimits(z0_max_ohm=60.0),
                      sweep=SiSweep(c_load_f=[1e-12])),
            SiChannel("DATA1", driver=SiDriver("U3.A2", simple=SiSimpleDriver(10.0, 1.8, 2e-10)),
                      stimulus=SiStimulus("step", stop_s=1e-8)),
            SiChannel("DATA2", stimulus=SiStimulus("pulse", width_s=2e-9)),
            SiChannel("DATA3", stimulus=SiStimulus("sequence", bits="0110", ui_s=1e-9, delay_s=5e-10)),
            SiChannel("DATA4", stimulus=SiStimulus("pwl", times_s=[0.0, 1e-9, 2e-9],
                                                   values_fraction=[0.0, 1.0, 0.5], stop_s=4e-9)),
        ],
        stackup_variants=[SiStackupVariant("low_k", SiMaterials(
                              dielectrics=[SiDielectric(("F.Cu", "In1.Cu"), epsilon_r=3.8)])),
                          SiStackupVariant("hot_copper", SiMaterials(
                              copper=SiCopper(resistivity_ohm_m=1.8e-8))),
                          SiStackupVariant("rectangles", SiMaterials(
                              copper=SiCopper(etch_top_width_reduction_mm_per_mm=0.0)))],
        options=SiOptions(extraction_error_pct=0.25, waveform_error_pct_of_swing=0.5, window_mm=4.0,
                          copper_temp_c=85.0, timestep_factor=0.5))


def _save(tmp_path: Path, si: SiProject, name="p.coppernicus.yml") -> Path:
    (tmp_path / "b.kicad_pcb").write_text("")
    return Project(board=str(tmp_path / "b.kicad_pcb"), si=si).save(tmp_path / name)


def _write(tmp_path: Path, si_block, name="p.coppernicus.yml") -> Path:
    path = tmp_path / name
    path.write_text(yaml.safe_dump({"board": "b.kicad_pcb", "rails": [], "si": si_block},
                                   sort_keys=False, allow_unicode=True))
    return path


def _error(si_block) -> str:
    with pytest.raises(ProjectError) as e:
        Project.from_dict({"board": "b.kicad_pcb", "si": si_block})
    return str(e.value)


# ---------------------------------------------------------------------- round trip

def test_round_trip_keeps_every_key(tmp_path, si_row):
    si_row("1.7-roundtrip", case="every key")
    si = _full_si()
    path = _save(tmp_path, si)
    loaded = Project.load(path)
    assert loaded.si == si
    first = path.read_bytes()
    loaded.save()
    assert path.read_bytes() == first                           # a second save is the same bytes
    assert Project.from_dict(loaded.to_dict()).si == si          # and the dict form too


def test_the_saved_section_reads_as_the_spec_sketch(tmp_path):
    """Units in the key names, values with their units, the shapes A4 sketches."""
    data = yaml.safe_load(_save(tmp_path, _full_si()).read_text())
    si = data["si"]
    assert list(data)[-1] == "si"                               # appended after the PI keys
    assert list(si) == ["materials", "models", "channels", "stackup_variants", "options"]
    assert si["materials"] == {
        "dielectrics": [{"between": ["F.Cu", "In1.Cu"], "epsilon_r": 4.2, "loss_tangent": 0.018,
                         "source": "laminate data sheet"},
                        {"between": ["In2.Cu", "B.Cu"], "loss_tangent": 0.0}],
        "solder_mask": {"epsilon_r": 3.5, "source": "mask data sheet"},
        "copper": {"resistivity_ohm_m": 1.72e-8, "tempco_per_k": 0.0039, "source": "fab",
                   "etch": {"top_width_reduction_mm_per_mm": 0.7}}}
    assert si["models"][0] == {"name": "fpga", "ibis": {"library": "fpga.ibs", "sha256": SHA_IBS},
                               "component": "FPGA",
                               "package": {"pkg": {"library": "fpga.pkg", "sha256": SHA_PKG},
                                           "model": "fpga_pkg"}}
    assert si["models"][1] == {"name": "adc", "ibis": {"library": "fpga.ibs", "sha256": SHA_IBS},
                               "package": {"model": "adc_pkg"}}
    ch = si["channels"][0]
    assert list(ch) == ["name", "nets", "series_parts", "shunt_parts", "reference_nets", "driver",
                        "receivers", "observe", "stimulus", "limits", "sweep"]
    assert ch["limits"]["z0_min_ohm"] == 45.0 and ch["limits"]["z0_max_ohm"] == 55.0
    assert si["stackup_variants"][2] == {"name": "rectangles",
                                         "copper": {"etch": {"top_width_reduction_mm_per_mm": 0.0}}}
    assert ch["series_parts"]["R7"] == {"resistance_ohm": 33.0, "from_value": "33R", "confirmed": True}
    assert ch["series_parts"]["R8"] == {"resistance_ohm": 0.0, "from_value": "0", "confirmed": True}
    assert ch["series_parts"]["C3"] == {"from_value": "DNP"}     # pending: no value, not confirmed
    assert ch["shunt_parts"]["C5"] == {"capacitance_f": 1e-11, "from_value": "10p"}
    assert ch["reference_nets"] == {"F.Cu": [{"net": "GND", "confirmed": True}],
                                    "In1.Cu": [{"net": "GND", "confirmed": True}, {"net": "+3V3"}],
                                    "B.Cu": []}
    assert ch["driver"] == {"pin": "U3.F8", "model": "fpga", "buffer": "LVCMOS33_SLOW_12MA",
                            "corners": ["typ", "max"], "confirmed": True}
    assert ch["receivers"] == [
        {"pin": "U9.4", "simple": {"c_in_f": 3e-12}, "confirmed": True},
        {"pin": "U10.2", "model": "adc", "buffer": "IN_3V3", "thresholds": {"vinl_v": 0.8, "vinh_v": 2.0}},
        {"pin": "J1.1", "thresholds": "jesd8_lvcmos33"}]
    assert si["channels"][1] == {
        "name": "DATA0", "reference_nets": [{"net": "GND", "confirmed": True}],
        "driver": {"pin": "U3.A1", "simple": {"r_out_ohm": 25.0, "v_high_v": 3.3, "v_low_v": 0.1,
                                              "edge_10_90_s": 1e-9, "c_comp_f": 2e-12}},
        "receivers": [{"pin": "U9.5", "simple": {"c_in_f": 0.0}}],
        "stimulus": {"kind": "prbs", "order": 9, "seed": 5, "bits": 100, "ui_s": 1e-9},
        "limits": {"z0_max_ohm": 60.0}, "sweep": {"c_load_f": [1e-12]}}
    assert si["options"] == {"extraction_error_pct": 0.25, "waveform_error_pct_of_swing": 0.5,
                             "window_mm": 4.0, "copper_temp_c": 85.0, "timestep_factor": 0.5}


def test_a_channel_written_in_json_syntax_loads(tmp_path):
    """D15: YAML with JSON syntax is accepted."""
    path = tmp_path / "j.coppernicus.yml"
    path.write_text('{"board": "b.kicad_pcb", "rails": [], "si": {"channels": [{"name": "CLK", '
                    '"nets": ["CLK_R", "CLK"], "series_parts": {"R7": {"resistance_ohm": 33, '
                    '"from_value": "33R", "confirmed": true}}, "reference_nets": [{"net": "GND", '
                    '"confirmed": true}], "driver": {"pin": "U3.F8", "confirmed": true}, '
                    '"receivers": [{"pin": "U9.4", "simple": {"c_in_f": 3e-12}}]}]}}')
    ch = Project.load(path).si.channels[0]
    assert ch == SiChannel("CLK", nets=["CLK_R", "CLK"],
                           series_parts={"R7": SiPartValue("33R", resistance_ohm=33.0, confirmed=True)},
                           reference_nets=[SiReferenceNet("GND", True)],
                           driver=SiDriver("U3.F8", confirmed=True),
                           receivers=[SiReceiver("U9.4", c_in_f=3e-12)])


def test_defaults_write_nothing(tmp_path):
    assert "si" not in Project().to_dict()
    assert "si" not in Project(si=SiProject(options=SiOptions())).to_dict()
    assert Project(si=SiProject(channels=[SiChannel("X")])).to_dict()["si"] == {"channels": [{"name": "X"}]}
    one = SiProject(options=SiOptions(window_mm=2.0),
                    channels=[SiChannel("X", driver=SiDriver("U1.1", corners=SI_CORNERS))])
    assert Project(si=one).to_dict()["si"] == {"channels": [{"name": "X", "driver": {"pin": "U1.1"}}],
                                               "options": {"window_mm": 2.0}}
    assert SI_CORNERS == ("typ", "min", "max")                   # D9: all three by default


@pytest.mark.parametrize("example", EXAMPLES, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_examples_load_and_save_byte_identical(example, tmp_path, si_row):
    """Gate: the example projects (no si: section) are the same bytes after a load and a save."""
    si_row("1.7-examples", case="every example project")
    copy = tmp_path / example.parent.name / example.name
    copy.parent.mkdir()
    copy.write_bytes(example.read_bytes())
    before = hashlib.md5(copy.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    project = Project.load(copy)
    project.save()
    assert hashlib.md5(copy.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == before


def test_there_are_example_projects():
    assert len(EXAMPLES) >= 11


# ---------------------------------------------------------------------- strict keys

UNKNOWN_KEY_CASES = {      # case: (the si block, the level the message names, the unknown key)
    "si": ({"sweeps": {}}, "si", "sweeps"),
    "materials": ({"materials": {"laminate": 1}}, "materials", "laminate"),
    "dielectric": ({"materials": {"dielectrics": [{"between": ["F.Cu", "In1.Cu"], "dk": 4}]}},
                   "dielectric", "dk"),
    "solder_mask": ({"materials": {"solder_mask": {"epsilon_r": 3.5, "thickness_mm": 0.02}}},
                    "solder_mask", "thickness_mm"),
    "copper": ({"materials": {"copper": {"roughness_um": 1}}}, "copper", "roughness_um"),
    "copper etch (Task 1.8's)": ({"materials": {"copper": {"etch": {"top_width_reduction_mm": 0}}}},
                                 "etch", "top_width_reduction_mm"),
    "model": ({"models": [{"name": "m", "ibis": {"library": "a.ibs", "sha256": SHA_IBS}, "file": "a"}]},
              "model", "file"),
    "ibis": ({"models": [{"name": "m", "ibis": {"library": "a.ibs", "sha256": SHA_IBS, "path": "x"}}]},
             "ibis", "path"),
    "package": ({"models": [{"name": "m", "ibis": {"library": "a.ibs", "sha256": SHA_IBS},
                             "package": {"model": "p", "rlc": 1}}]}, "package", "rlc"),
    "pkg": ({"models": [{"name": "m", "ibis": {"library": "a.ibs", "sha256": SHA_IBS},
                         "package": {"model": "p", "pkg": {"library": "a.pkg", "sha256": SHA_PKG,
                                                           "md5": "x"}}}]}, "pkg", "md5"),
    "channel": ({"channels": [{"name": "C", "terminations": {"kind": "clock"}}]}, "channel", "terminations"),
    "series part": ({"channels": [{"name": "C", "series_parts": {"R1": {"resistance_ohm": 1,
                                                                        "tol_pct": 1}}}]},
                    "series part", "tol_pct"),
    "shunt part": ({"channels": [{"name": "C", "shunt_parts": {"R1": {"voltage_v": 3.3}}}]},
                   "shunt part", "voltage_v"),
    "reference net": ({"channels": [{"name": "C", "reference_nets": [{"net": "GND", "layer": "F.Cu"}]}]},
                      "reference net", "layer"),
    "reference net on a layer": ({"channels": [{"name": "C", "reference_nets": {
        "F.Cu": [{"net": "GND", "ok": True}]}}]}, "reference net", "ok"),
    "driver": ({"channels": [{"name": "C", "driver": {"pin": "U1.1", "slew": 1}}]}, "driver", "slew"),
    "receiver": ({"channels": [{"name": "C", "receivers": [{"pin": "U1.1", "slew": "x"}]}]},
                 "receiver", "slew"),
    "simple": ({"channels": [{"name": "C", "receivers": [{"pin": "U1.1", "simple": {"c_in_pf": 3}}]}]},
               "simple", "c_in_pf"),
    "options": ({"options": {"frobnicate_pct": 2}}, "options", "frobnicate_pct"),
}


@pytest.mark.parametrize("case", list(UNKNOWN_KEY_CASES))
def test_an_unknown_key_is_an_error_naming_it(case, si_row):
    si_row("1.7-unknown-key", case="every level of si:")
    block, level, key = UNKNOWN_KEY_CASES[case]
    message = _error(block)
    assert f"unknown {level} key {key}" in message
    assert "the keys:" in message                                  # and says which are known


def test_an_unknown_key_names_its_owner():
    assert "si channel C: unknown channel key terminations" in _error(UNKNOWN_KEY_CASES["channel"][0])
    assert "si channel C, series part R1: unknown series part key tol_pct" in \
        _error(UNKNOWN_KEY_CASES["series part"][0])
    assert "si model m: unknown model key file" in _error(UNKNOWN_KEY_CASES["model"][0])


def test_the_section_must_be_a_mapping():
    assert "si must be a mapping" in _error([1])
    assert "si channels must be a list" in _error({"channels": {"name": "C"}})


def test_an_unknown_key_is_reported_through_project_load(tmp_path):
    with pytest.raises(ProjectError, match="unknown channel key terminations"):
        Project.load(_write(tmp_path, UNKNOWN_KEY_CASES["channel"][0]))


# ---------------------------------------------------------------------- the IBIS library (D15)

def test_a_project_with_models_loads_without_the_library(tmp_path):
    """Plan amended 2026-12-02: a PI user or a CI runner without the library still loads it."""
    path = _save(tmp_path, _full_si())
    assert Project.load(path).si == _full_si()


def test_resolve_finds_the_files_of_a_matching_library(tmp_path):
    lib = _library(tmp_path)
    project = Project.load(_save(tmp_path, _full_si()))
    got = resolve_si_models(project, lib)
    assert list(got) == ["fpga", "adc"]
    assert got["fpga"].ibis_path == lib / SHA_IBS / "fpga.ibs"
    assert got["fpga"].pkg_path == lib / SHA_PKG / "fpga.pkg"
    assert got["adc"].ibis_path == lib / SHA_IBS / "fpga.ibs" and got["adc"].pkg_path is None
    assert got["fpga"].model is project.si.models[0]
    assert resolve_si_models(project.si, lib) == got                 # the si block alone too
    assert ibis_library_file(lib, IbisFileRef("fpga.ibs", SHA_IBS)) == lib / SHA_IBS / "fpga.ibs"
    assert file_sha256(lib / SHA_IBS / "fpga.ibs") == SHA_IBS


def test_a_model_missing_from_the_library_is_an_error_with_a_hint(tmp_path):
    lib = _library(tmp_path, files=[("fpga.pkg", PKG)])
    with pytest.raises(IbisLibraryError) as e:
        resolve_si_models(_full_si(), lib)
    assert "si model fpga" in str(e.value) and "fpga.ibs" in str(e.value)
    assert "not in the IBIS library" in str(e.value)
    assert "import" in e.value.hint and "fpga.ibs" in e.value.hint
    assert e.value.hint in str(e.value)
    assert isinstance(e.value, ProjectError)


def test_another_version_in_the_library_is_an_error_naming_both_hashes(tmp_path):
    """Nothing is silently re-resolved: the library's other fpga.ibs is not taken instead."""
    newer = IBS + b"| a newer revision\n"
    lib = _library(tmp_path, files=[("fpga.ibs", newer), ("fpga.pkg", PKG)])
    with pytest.raises(IbisLibraryError) as e:
        resolve_si_models(_full_si(), lib)
    message = str(e.value)
    assert SHA_IBS in message and hashlib.sha256(newer).hexdigest() in message
    assert "another sha256" in message and "import" in e.value.hint


def test_a_library_file_changed_in_place_is_an_error(tmp_path):
    lib = _library(tmp_path)
    (lib / SHA_IBS / "fpga.ibs").write_bytes(IBS + b"| edited\n")
    with pytest.raises(IbisLibraryError, match="changed since it was imported") as e:
        resolve_si_models(_full_si(), lib)
    assert "import" in e.value.hint


def test_the_package_file_is_checked_too(tmp_path):
    lib = _library(tmp_path, files=[("fpga.ibs", IBS)])
    with pytest.raises(IbisLibraryError, match="fpga.pkg"):
        resolve_si_models(_full_si(), lib)
    assert list(resolve_si_models(_full_si(), lib, names=["adc"])) == ["adc"]   # adc has no .pkg


def test_resolve_takes_only_the_named_models(tmp_path):
    lib = _library(tmp_path, files=[("fpga.ibs", IBS)])
    assert resolve_si_models(_full_si(), lib, names=[]) == {}
    with pytest.raises(ProjectError, match="no si model fgpa"):
        resolve_si_models(_full_si(), lib, names=["fgpa"])


def test_models_without_a_library_folder_cannot_be_resolved():
    with pytest.raises(IbisLibraryError, match="no IBIS library folder") as e:
        resolve_si_models(_full_si(), None)
    assert e.value.hint


def test_no_models_resolve_to_nothing_and_read_no_library(tmp_path):
    si = SiProject(channels=[SiChannel("X", driver=SiDriver("U1.1"))])
    assert resolve_si_models(si, None) == {}
    assert resolve_si_models(si, tmp_path / "no-such-folder") == {}


def test_from_dict_does_not_check_the_library(tmp_path):
    """Editors validate a project through from_dict: it reads no file."""
    data = Project(si=_full_si()).to_dict()
    assert Project.from_dict(data).si == _full_si()


# ---------------------------------------------------------------------- the agents' write_project

def _strip_project(tmp_path: Path, si_block) -> Path:
    board = tmp_path / "strip.kipi.json.gz"
    save_snapshot(strip_board(), board)
    path = tmp_path / "s.coppernicus.yml"
    path.write_text(yaml.safe_dump({"board": board.name, "rails": [], "si": si_block}, sort_keys=False))
    return path


def test_write_project_keeps_the_si_section(tmp_path):
    """Edited by an agent (a rail added), the si: section is kept, models and all, without a
    library on this machine."""
    si_block = Project(si=_full_si()).to_dict()["si"]
    path = _strip_project(tmp_path, si_block)
    rail = {"net": Strip.NET, "sources": [{"ref": "J1", "voltage_v": 1.0}],
            "loads": [{"ref": "U1", "current_a": 0.5, "pins": ["1"]}]}
    Session(out_dir=tmp_path / "out").write_project(path, rails=[rail], overwrite=True)
    project = Project.load(path)
    assert project.si == _full_si() and [r.net for r in project.rails] == [Strip.NET]


def test_write_project_refuses_an_invalid_si_section_before_writing(tmp_path):
    path = _strip_project(tmp_path, {"channels": [{"name": "C", "terminations": {"kind": "clock"}}]})
    before = path.read_bytes()
    with pytest.raises(ServiceError, match="unknown channel key terminations"):
        Session(out_dir=tmp_path / "out").write_project(path, settings={"max_edge_mm": 0.4},
                                                        overwrite=True)
    assert path.read_bytes() == before
    out = tmp_path / "copy.coppernicus.yml"
    with pytest.raises(ServiceError, match="unknown channel key terminations"):
        Session(out_dir=tmp_path / "out").write_project(out, from_project=path)
    assert not out.exists()


@pytest.mark.parametrize("name", ["../fpga.ibs", "/x/fpga.ibs", "sub/fpga.ibs", "C:\\fpga.ibs",
                                  "a\\fpga.ibs", "..", ".", "", "C:fpga.ibs", "~", "...", "fpga.ibs.",
                                  "fpga.ibs ", "CON", "nul.ibs", "COM1.pkg", "a\nb.ibs", "a\tb.ibs"])
def test_a_library_name_is_a_bare_file_name(name):
    message = _error({"models": [{"name": "m", "ibis": {"library": name, "sha256": SHA_IBS}}]})
    assert "si model m: ibis library" in message and "file name" in message


@pytest.mark.parametrize("sha", ["abc", SHA_IBS[:-1] + "g", SHA_IBS + "0", 12345, None])
def test_a_sha256_is_64_hex_digits(sha):
    message = _error({"models": [{"name": "m", "ibis": {"library": "a.ibs", "sha256": sha}}]})
    assert "sha256" in message and "64" in message


def test_a_sha256_is_kept_in_lower_case():
    si = Project.from_dict({"si": {"models": [{"name": "m", "ibis": {"library": "a.ibs",
                                                                    "sha256": SHA_IBS.upper()}}]}}).si
    assert si.models[0].ibis.sha256 == SHA_IBS


def test_model_entries_need_a_name_and_an_ibis_file():
    assert "each si model needs a name" in _error({"models": [{"ibis": {"library": "a.ibs",
                                                                         "sha256": SHA_IBS}}]})
    assert "si model m needs its ibis file" in _error({"models": [{"name": "m"}]})
    assert "si model names must be unique: m" in _error(
        {"models": [{"name": "m", "ibis": {"library": "a.ibs", "sha256": SHA_IBS}}] * 2})
    assert "package needs its model" in _error(
        {"models": [{"name": "m", "ibis": {"library": "a.ibs", "sha256": SHA_IBS},
                     "package": {"pkg": {"library": "a.pkg", "sha256": SHA_PKG}}}]})


# ---------------------------------------------------------------------- one driver per channel (D15)

def test_a_second_driver_is_an_error_naming_the_channel():
    two = [{"pin": "U1.1"}, {"pin": "U2.1"}]
    for block in ({"channels": [{"name": "BUS0", "driver": two}]},
                  {"channels": [{"name": "BUS0", "drivers": two}]},
                  {"channels": [{"name": "BUS0", "drivers": [two[0]]}]}):
        message = _error(block)
        assert "si channel BUS0" in message and "one driver per channel" in message
        assert "several drivers on one net arrive after 0.6" in message


def test_the_driver_is_one_mapping():
    assert "driver is one mapping" in _error({"channels": [{"name": "C", "driver": [{"pin": "U1.1"}]}]})
    assert "driver is one mapping" in _error({"channels": [{"name": "C", "driver": "U1.1"}]})


def test_a_pin_is_on_the_channel_once():
    message = _error({"channels": [{"name": "C", "driver": {"pin": "U1.1"},
                                    "receivers": [{"pin": "U2.1"}, {"pin": "U1.1"}]}]})
    assert "si channel C" in message and "U1.1" in message and "more than once" in message


@pytest.mark.parametrize("pin", ["U1", ".1", "U1.", ""])
def test_a_pin_is_ref_dot_pad(pin):
    assert "REF.PIN" in _error({"channels": [{"name": "C", "receivers": [{"pin": pin}]}]})


def test_a_driver_or_receiver_model_names_an_si_model():
    model = {"name": "fpga", "ibis": {"library": "a.ibs", "sha256": SHA_IBS}}
    message = _error({"models": [model], "channels": [
        {"name": "C", "driver": {"pin": "U1.1", "model": "fgpa", "buffer": "B"}}]})
    assert "si channel C, driver U1.1" in message and "fgpa" in message and "fpga" in message
    assert "not in si models" in _error({"channels": [
        {"name": "C", "receivers": [{"pin": "U1.1", "model": "adc", "buffer": "IN"}]}]})


def test_a_model_and_its_buffer_go_together():
    model = {"name": "fpga", "ibis": {"library": "a.ibs", "sha256": SHA_IBS}}
    for end in ({"pin": "U1.1", "model": "fpga"}, {"pin": "U1.1", "buffer": "B"}):
        message = _error({"models": [model], "channels": [{"name": "C", "driver": end}]})
        assert "model and buffer" in message and "both" in message


def test_a_receiver_has_an_ibis_model_or_a_simple_one_not_both():
    model = {"name": "adc", "ibis": {"library": "a.ibs", "sha256": SHA_IBS}}
    message = _error({"models": [model], "channels": [{"name": "C", "receivers": [
        {"pin": "U1.1", "model": "adc", "buffer": "IN", "simple": {"c_in_f": 1e-12}}]}]})
    assert "si channel C, receiver U1.1" in message and "not both" in message
    assert "simple needs c_in_f" in _error({"channels": [{"name": "C", "receivers": [
        {"pin": "U1.1", "simple": {}}]}]})
    assert "c_in_f" in _error({"channels": [{"name": "C", "receivers": [
        {"pin": "U1.1", "simple": {"c_in_f": -1e-12}}]}]})


@pytest.mark.parametrize("corners, words", [
    (["typ", "fast"], "typ, min or max"), ([], "at least one"), (["typ", "typ"], "twice"),
    ("typ", "a list"),
])
def test_corners_are_checked(corners, words):
    model = {"name": "fpga", "ibis": {"library": "a.ibs", "sha256": SHA_IBS}}
    message = _error({"models": [model], "channels": [
        {"name": "C", "driver": {"pin": "U1.1", "model": "fpga", "buffer": "B", "corners": corners}}]})
    assert words in message


def test_corners_need_an_ibis_model():
    assert "corners" in _error({"channels": [{"name": "C", "driver": {"pin": "U1.1",
                                                                       "corners": ["typ"]}}]})


# ---------------------------------------------------------------------- parts (D7)

def test_a_zero_value_is_kept(tmp_path):
    """A 0R jumper and a 0 loss tangent are values, not 'unset'."""
    si = SiProject(materials=SiMaterials(dielectrics=[SiDielectric(("F.Cu", "In1.Cu"), loss_tangent=0.0)]),
                   channels=[SiChannel("C", series_parts={"R1": SiPartValue("0R", resistance_ohm=0.0,
                                                                            confirmed=True)})])
    assert Project.load(_save(tmp_path, si)).si == si


@pytest.mark.parametrize("entry, words", [
    ({"resistance_ohm": 33, "capacitance_f": 1e-9, "from_value": "33R"}, "at most one of"),
    ({"from_value": "DNP", "confirmed": True}, "confirmed with no value"),
    ({"resistance_ohm": -1}, "resistance_ohm"),
    ({"capacitance_f": 0}, "capacitance_f"),
    ({"inductance_h": -1e-9}, "inductance_h"),
    ({"resistance_ohm": float("nan")}, "resistance_ohm"),
    ({"resistance_ohm": True}, "resistance_ohm"),
    ({"resistance_ohm": "33R"}, "resistance_ohm"),
    ({"from_value": 33}, "from_value"),
    ({"resistance_ohm": 1, "confirmed": "yes"}, "confirmed"),
    ("33R", "mapping"),
])
def test_part_values_are_checked(entry, words):
    message = _error({"channels": [{"name": "C", "series_parts": {"R1": entry}}]})
    assert "si channel C, series part R1" in message and words in message


def test_a_shunt_part_has_the_same_checks():
    message = _error({"channels": [{"name": "C", "shunt_parts": {"R9": {"from_value": "",
                                                                        "confirmed": True}}}]})
    assert "si channel C, shunt part R9" in message and "confirmed with no value" in message


def test_a_part_is_series_or_shunt_not_both():
    message = _error({"channels": [{"name": "C", "series_parts": {"R1": {"resistance_ohm": 1}},
                                    "shunt_parts": {"R1": {"resistance_ohm": 1}}}]})
    assert "si channel C" in message and "R1" in message and "series and shunt" in message


def test_a_part_reference_is_a_part_not_a_pin():
    assert "a part reference" in _error({"channels": [{"name": "C", "series_parts": {"R1.1": {}}}]})


# ---------------------------------------------------------------------- reference nets (A9)

def test_reference_nets_keep_their_shape_and_give_the_confirmed_ones(tmp_path):
    per_layer = SiChannel("A", reference_nets={"F.Cu": [SiReferenceNet("GND", True), SiReferenceNet("+3V3")],
                                               "In1.Cu": [SiReferenceNet("+3V3")]})
    flat = SiChannel("B", reference_nets=[SiReferenceNet("GND", True), SiReferenceNet("+1V8")])
    loaded = Project.load(_save(tmp_path, SiProject(channels=[per_layer, flat]))).si
    assert loaded.channels == [per_layer, flat]
    # the shapes Task 1.4's channel_sections takes; nothing unconfirmed is used
    assert loaded.channels[0].confirmed_reference_nets() == {"F.Cu": ("GND",), "In1.Cu": ()}
    assert loaded.channels[1].confirmed_reference_nets() == ("GND",)


@pytest.mark.parametrize("refs, words", [
    (["GND"], "{net: NAME, confirmed: true|false}"),
    ([{"net": "GND"}, {"net": "GND"}], "GND is listed twice"),
    ({"F.Cu": "GND"}, "list"),
    ([{"confirmed": True}], "needs its net"),
    ("GND", "a list"),
    ({"": [{"net": "GND"}]}, "copper layer names"),
])
def test_reference_nets_are_checked(refs, words):
    message = _error({"channels": [{"name": "C", "reference_nets": refs}]})
    assert "si channel C" in message and words in message


def test_unconfirmed_items_are_listed():
    ch = _full_si().channels[0]
    assert ch.unconfirmed() == ["series part C3", "shunt part R10", "shunt part C5",
                                "reference net +3V3 on In1.Cu", "receiver U10.2", "receiver J1.1"]
    assert SiChannel("X", driver=SiDriver("U1.1")).unconfirmed() == ["driver U1.1"]


# ---------------------------------------------------------------------- channels, materials, options

def test_channels_need_unique_names_and_nets():
    assert "each si channel needs a name" in _error({"channels": [{"nets": ["A"]}]})
    assert "si channel names must be unique: C" in _error({"channels": [{"name": "C"}, {"name": "C"}]})
    assert "si channel C: nets" in _error({"channels": [{"name": "C", "nets": ["A", "A"]}]})
    assert "si channel C: nets" in _error({"channels": [{"name": "C", "nets": "A"}]})


@pytest.mark.parametrize("materials, words", [
    ({"dielectrics": [{"between": ["F.Cu"], "epsilon_r": 4}]}, "two copper layer names"),
    ({"dielectrics": [{"between": ["F.Cu", "F.Cu"], "epsilon_r": 4}]}, "two different copper layers"),
    ({"dielectrics": [{"between": ["F.Cu", "In1.Cu"]}]}, "epsilon_r or loss_tangent"),
    ({"dielectrics": [{"between": ["F.Cu", "In1.Cu"], "epsilon_r": 0.9}]}, "epsilon_r"),
    ({"dielectrics": [{"between": ["F.Cu", "In1.Cu"], "loss_tangent": -0.1}]}, "loss_tangent"),
    ({"dielectrics": [{"between": ["F.Cu", "In1.Cu"], "epsilon_r": 4}] * 2}, "twice"),
    ({"dielectrics": [{"between": ["F.Cu", "In1.Cu"], "epsilon_r": 4, "source": 3}]}, "source"),
    ({"solder_mask": {"source": "x"}}, "epsilon_r"),
    ({"copper": {"resistivity_ohm_m": 0}}, "resistivity_ohm_m"),
    ({"copper": {"tempco_per_k": -1}}, "tempco_per_k"),
    ({"copper": {"source": "fab"}}, "copper gives no value: set resistivity_ohm_m, tempco_per_k or etch"),
    ({"dielectrics": {"between": ["F.Cu", "In1.Cu"]}}, "a list"),
])
def test_material_overrides_are_checked(materials, words):
    message = _error({"materials": materials})
    assert "si materials" in message and words in message


@pytest.mark.parametrize("options, words", [
    ({"extraction_error_pct": 0}, "extraction_error_pct"),
    ({"waveform_error_pct_of_swing": -1}, "waveform_error_pct_of_swing"),
    ({"window_mm": 0}, "window_mm"),
    ({"window_mm": "3mm"}, "window_mm"),
])
def test_options_are_checked(options, words):
    message = _error({"options": options})
    assert "si options" in message and words in message


def test_a_name_that_yaml_reads_as_true_or_false_is_refused():
    message = _error(yaml.safe_load("channels: [{name: C, nets: [SIG, ON]}]"))
    assert "reads as true" in message and "quote it" in message


# ---------------------------------------------------------------------- fix round 1

MISSPELT_REQUIRED_KEYS = {    # case: (the si block, the level, the misspelt key in a required key's place)
    "channel name": ({"channels": [{"Name": "C"}]}, "channel", "Name"),
    "model name": ({"models": [{"nmae": "m", "ibis": {"library": "a.ibs", "sha256": SHA_IBS}}]},
                   "model", "nmae"),
    "model ibis": ({"models": [{"name": "m", "IBIS": {"library": "a.ibs", "sha256": SHA_IBS}}]},
                   "model", "IBIS"),
    "ibis library": ({"models": [{"name": "m", "ibis": {"Library": "a.ibs", "sha256": SHA_IBS}}]},
                     "ibis", "Library"),
    "ibis sha256": ({"models": [{"name": "m", "ibis": {"library": "a.ibs", "sha": SHA_IBS}}]},
                    "ibis", "sha"),
    "package model": ({"models": [{"name": "m", "ibis": {"library": "a.ibs", "sha256": SHA_IBS},
                                   "package": {"Model": "p"}}]}, "package", "Model"),
    "driver pin": ({"channels": [{"name": "C", "driver": {"pn": "U1.1"}}]}, "driver", "pn"),
    "receiver pin": ({"channels": [{"name": "C", "receivers": [{"Pin": "U1.1"}]}]}, "receiver", "Pin"),
    "simple c_in_f": ({"channels": [{"name": "C", "receivers": [{"pin": "U1.1",
                                                                "simple": {"cin_f": 1e-12}}]}]},
                      "simple", "cin_f"),
    "reference net": ({"channels": [{"name": "C", "reference_nets": [{"Net": "GND"}]}]},
                      "reference net", "Net"),
    "dielectric between": ({"materials": {"dielectrics": [{"Between": ["F.Cu", "In1.Cu"], "epsilon_r": 4}]}},
                           "dielectric", "Between"),
    "solder_mask epsilon_r": ({"materials": {"solder_mask": {"Epsilon_r": 3.5}}}, "solder_mask", "Epsilon_r"),
}


@pytest.mark.parametrize("case", list(MISSPELT_REQUIRED_KEYS))
def test_a_misspelt_required_key_is_named(case):
    """I1: the keys of a block are checked before any of its values is read."""
    block, level, key = MISSPELT_REQUIRED_KEYS[case]
    assert f"unknown {level} key {key}" in _error(block)


def test_before_its_name_is_known_an_entry_is_named_by_its_place():
    assert "si channel #2: unknown channel key Name" in _error({"channels": [{"name": "A"}, {"Name": "B"}]})
    assert "si channel C, driver: unknown driver key pn" in _error(
        {"channels": [{"name": "C", "driver": {"pn": "U1.1"}}]})
    assert "si channel C, receiver #1: unknown receiver key Pin" in _error(
        {"channels": [{"name": "C", "receivers": [{"Pin": "U1.1"}]}]})


NOT_TEXT = {    # case: (YAML text of the si block, the key the message names, the type)
    "leading zero": ("channels: [{name: C, nets: [SIG, 010]}]", "nets", "int"),
    "sexagesimal": ("channels: [{name: C, nets: [1:20]}]", "nets", "int"),
    "hex": ("channels: [{name: C, nets: [0x1F]}]", "nets", "int"),
    "date": ("channels: [{name: C, nets: [2024-01-02]}]", "nets", "date"),
    "float": ("channels: [{name: C, nets: [1.5]}]", "nets", "float"),
    "a list as a name": ("channels: [{name: [a, b]}]", "name", "list"),
    "a dict as a net": ("channels: [{name: C, reference_nets: [{net: {a: 1}}]}]", "net", "dict"),
    "a number as a pin": ("channels: [{name: C, receivers: [{pin: 5}]}]", "pin", "int"),
    "a number as a part": ("channels: [{name: C, series_parts: {010: {resistance_ohm: 1}}}]", "series_parts",
                           "int"),
    "a number as a layer": ("channels: [{name: C, reference_nets: {1: [{net: GND}]}}]", "reference_nets",
                            "int"),
    "a number as a model": ("models: [{name: 010, ibis: {library: a.ibs, sha256: %s}}]" % SHA_IBS, "name",
                            "int"),
    "a number as a buffer": ("models: [{name: m, ibis: {library: a.ibs, sha256: %s}}]\n"
                             "channels: [{name: C, driver: {pin: U1.1, model: m, buffer: 12}}]" % SHA_IBS,
                             "buffer", "int"),
    "a number as a layer of between": ("materials: {dielectrics: [{between: [F.Cu, 2], epsilon_r: 4}]}",
                                       "between", "int"),
}


@pytest.mark.parametrize("case", list(NOT_TEXT))
def test_a_name_must_be_yaml_text(case):
    """I2 (GC4): a name, net, part, pin or layer YAML reads as something else is an error naming
    the key and the type, never turned into text silently (010 is 8, 1:20 is 80, 0x1F is 31)."""
    text, key, kind = NOT_TEXT[case]
    message = _error(yaml.safe_load(text))
    assert key in message and kind in message and "quote it, e.g. '010'" in message


def test_two_names_equal_once_trimmed_are_an_error_naming_both():
    message = _error({"channels": [{"name": "C", "series_parts": {
        " R7": {"resistance_ohm": 33, "confirmed": True}, "R7": {"from_value": "DNP"}}}]})
    assert "' R7'" in message and "'R7'" in message and "series_parts" in message
    message = _error({"channels": [{"name": "C", "reference_nets": {
        " F.Cu": [{"net": "GND", "confirmed": True}], "F.Cu": [{"net": "+3V3"}]}}]})
    assert "' F.Cu'" in message and "'F.Cu'" in message and "reference_nets" in message
    message = _error({"channels": [{"name": "C", "nets": ["SIG", " SIG"]}]})
    assert "'SIG'" in message and "' SIG'" in message


def test_a_net_confirmed_on_one_layer_only_is_listed_unconfirmed_on_the_other():
    """Ruling (a): 1.8 passes only confirmed entries and lists each unconfirmed per-layer one."""
    ch = SiChannel("A", reference_nets={"F.Cu": [SiReferenceNet("GND", True)],
                                        "In1.Cu": [SiReferenceNet("GND"), SiReferenceNet("+3V3", True)]})
    assert ch.confirmed_reference_nets() == {"F.Cu": ("GND",), "In1.Cu": ("+3V3",)}
    assert ch.unconfirmed_reference_nets() == {"F.Cu": (), "In1.Cu": ("GND",)}
    assert ch.unconfirmed() == ["reference net GND on In1.Cu"]
    flat = SiChannel("B", reference_nets=[SiReferenceNet("GND", True), SiReferenceNet("+1V8")])
    assert flat.unconfirmed_reference_nets() == ("+1V8",)


DUPLICATE_DRIVER = """board: b.kicad_pcb
rails: []
si:
  channels:
  - name: C
    driver: {pin: U1.1}
    receivers: [{pin: U3.1}]
    driver: {pin: U2.1}
"""


def test_a_duplicate_key_in_the_si_section_is_an_error_naming_it_and_its_line(tmp_path):
    """Ruling (b): YAML keeps the last of two equal keys without a word; in si: it is an error."""
    path = tmp_path / "d.coppernicus.yml"
    path.write_text(DUPLICATE_DRIVER)
    with pytest.raises(ProjectError) as e:
        Project.load(path)
    assert "driver" in str(e.value) and "line 8" in str(e.value) and "line 6" in str(e.value)
    path.write_text("si:\n  channels:\n  - name: C\n    series_parts:\n      R7: {from_value: 33R}\n"
                    "      R7: {from_value: DNP}\n")
    with pytest.raises(ProjectError, match="R7.*line 6"):
        Project.load(path)


def test_duplicate_keys_outside_si_load_as_before(tmp_path):
    """PI behaviour unchanged: outside si: the last of two equal keys wins, as YAML loads it."""
    path = tmp_path / "pi.coppernicus.yml"
    path.write_text("board: b.kicad_pcb\nsettings: {max_edge_mm: 0.3, max_edge_mm: 0.4}\nrails: []\n"
                    "si: {channels: [{name: C}]}\n")
    with pytest.warns(UserWarning, match="max_edge_mm"):           # owner decision (6): a warning
        project = Project.load(path)
    assert project.settings.max_edge_mm == 0.4 and project.si.channels == [SiChannel("C")]


def test_write_project_refuses_a_duplicate_key_in_si(tmp_path):
    path = _strip_project(tmp_path, {})
    path.write_text(path.read_text().replace("si: {}\n", DUPLICATE_DRIVER.split("rails: []\n")[1]))
    before = path.read_bytes()
    with pytest.raises(ServiceError, match="driver"):
        Session(out_dir=tmp_path / "out").write_project(path, settings={"max_edge_mm": 0.4}, overwrite=True)
    assert path.read_bytes() == before


def test_a_huge_number_is_a_project_error():
    """M2: 10**400 is no float: an error naming the key, not an OverflowError."""
    for block in ({"channels": [{"name": "C", "series_parts": {"R1": {"resistance_ohm": 10 ** 400}}}]},
                  {"options": {"window_mm": 10 ** 400}}):
        message = _error(block)
        assert "resistance_ohm" in message or "window_mm" in message


def test_a_missing_library_folder_has_its_own_message(tmp_path):
    """M3: a mistyped folder is not 'import the file'."""
    with pytest.raises(IbisLibraryError, match="no IBIS library folder at") as e:
        resolve_si_models(_full_si(), tmp_path / "typo")
    assert "is its name right" in e.value.hint and "import fpga.ibs" not in str(e.value)


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0,
                    reason="needs a file mode a non-root POSIX user cannot read")
def test_an_unreadable_library_file_is_a_library_error(tmp_path):
    """M4: an OSError while hashing is an IbisLibraryError, which callers of ProjectError handle."""
    lib = _library(tmp_path)
    f = lib / SHA_IBS / "fpga.ibs"
    f.chmod(0)
    try:
        with pytest.raises(IbisLibraryError, match="cannot be read"):
            resolve_si_models(_full_si(), lib)
    finally:
        f.chmod(0o644)


def test_null_blocks_are_empty():
    si = Project.from_dict({"si": {"materials": None, "models": None, "channels": None,
                                   "options": None}}).si
    assert si == SiProject()
    assert Project.from_dict({"si": None}).si == SiProject()


# ---------------------------------------------------------------------- Task P: keys for the transient

def _ch(**keys) -> dict:
    return {"channels": [{"name": "C", **keys}]}


def _loaded(block) -> SiProject:
    return Project.from_dict({"board": "b.kicad_pcb", "si": block}).si


def test_the_new_keys_are_written_only_when_set(tmp_path):
    full = Project(si=_full_si()).to_dict()["si"]
    c = full["channels"][0]
    assert c["stimulus"] == {"kind": "clock", "frequency_hz": 2.5e7, "duty": 0.4, "periods": 3,
                             "delay_s": 1e-9, "stop_s": 2e-7}
    assert c["observe"] == ["U9.4", "R7.1"] and c["sweep"]["corners"] == ["typ", "max"]
    assert c["shunt_parts"]["R10"] == {"resistance_ohm": 0.0, "from_value": "0", "rail_v": 0.0}
    assert full["options"]["timestep_factor"] == 0.5 and full["options"]["copper_temp_c"] == 85.0
    d1 = full["channels"][1]
    assert d1["driver"]["simple"] == {"r_out_ohm": 25.0, "v_high_v": 3.3, "v_low_v": 0.1,
                                      "edge_10_90_s": 1e-9, "c_comp_f": 2e-12}
    assert d1["stimulus"] == {"kind": "prbs", "order": 9, "seed": 5, "bits": 100, "ui_s": 1e-9}
    # defaults: duty 0.5, seed 1, delay 0, v_low 0, c_comp 0 and the options (copper_temp_c unset, the
    # settings' since V-M9; step factor 1) are omitted
    out = Project(si=SiProject(
        channels=[SiChannel("X", driver=SiDriver("U1.1", simple=SiSimpleDriver(10.0, 3.3, 1e-9)),
                            stimulus=SiStimulus("clock", frequency_hz=1e6, periods=2))],
        options=SiOptions(copper_temp_c=None, timestep_factor=1.0))).to_dict()["si"]
    assert out == {"channels": [{"name": "X",
                                 "driver": {"pin": "U1.1", "simple": {"r_out_ohm": 10.0, "v_high_v": 3.3,
                                                                      "edge_10_90_s": 1e-9}},
                                 "stimulus": {"kind": "clock", "frequency_hz": 1e6, "periods": 2}}]}
    assert "si" not in Project(si=SiProject(channels=[], stackup_variants=[])).to_dict()


def test_round_trip_of_the_new_keys_through_a_file_is_stable(tmp_path, si_row):
    si_row("P-roundtrip", case="every transient key, load-save-load")
    path = _save(tmp_path, _full_si())
    first = path.read_bytes()
    again = Project.load(path)
    assert again.si == _full_si()
    again.save()
    assert path.read_bytes() == first
    assert yaml.safe_load(first)["si"]["channels"][4]["stimulus"]["bits"] == "0110"   # a string stays one


NEW_UNKNOWN = {
    "stimulus": (_ch(stimulus={"kind": "clock", "frequency_hz": 1, "periods": 1, "slew": 1}),
                 "clock stimulus", "slew"),
    "stimulus key of another kind": (_ch(stimulus={"kind": "step", "stop_s": 1e-8, "frequency_hz": 1}),
                                     "step stimulus", "frequency_hz"),
    "limits": (_ch(limits={"overshoot_v": 0.5, "ringing_v": 1}), "limits", "ringing_v"),
    "sweep": (_ch(sweep={"slew": [1]}), "sweep", "slew"),
    "simple driver": (_ch(driver={"pin": "U1.1", "simple": {"r_out_ohm": 1, "v_high_v": 3, "edge_10_90_s": 1,
                                                            "slew": 2}}), "simple", "slew"),
    "thresholds": (_ch(receivers=[{"pin": "U1.1", "thresholds": {"vinl_v": 1, "vinh_v": 2, "vref": 1}}]),
                   "thresholds", "vref"),
    "variant": ({"stackup_variants": [{"name": "v", "thickness_mm": 1}]}, "stackup variant", "thickness_mm"),
    "series part rail": (_ch(series_parts={"R1": {"resistance_ohm": 1, "rail_v": 3.3}}),
                         "series part", "rail_v"),
    "channel": (_ch(terminations=[]), "channel", "terminations"),
}


@pytest.mark.parametrize("case", list(NEW_UNKNOWN))
def test_an_unknown_key_in_the_new_blocks_names_it_and_the_known_keys(case, si_row):
    si_row("P-errors", case="an unknown key at every level")
    block, level, key = NEW_UNKNOWN[case]
    message = _error(block)
    assert f"unknown {level} key {key}" in message and "the keys:" in message


def test_keys_are_checked_before_values_in_the_new_blocks():
    # a bad value next to an unknown key: the unknown key is what is named
    assert "unknown limits key bad" in _error(_ch(limits={"overshoot_v": "x", "bad": 1}))
    assert "unknown sweep key bad" in _error(_ch(sweep={"c_load_f": "x", "bad": 1}))


@pytest.mark.parametrize("stimulus, words", [
    ({}, "kind must be one of"),
    ({"kind": "chirp"}, "kind must be one of"),
    ({"kind": "step"}, "needs stop_s"),
    ({"kind": "pulse", "stop_s": 1e-8}, "needs width_s"),
    ({"kind": "clock", "frequency_hz": 1e6}, "needs periods"),
    ({"kind": "clock", "frequency_hz": 0, "periods": 1}, "frequency_hz"),
    ({"kind": "clock", "frequency_hz": 1e6, "periods": 1, "duty": 1.0}, "duty"),
    ({"kind": "clock", "frequency_hz": 1e6, "periods": 1.5}, "periods"),
    ({"kind": "clock", "frequency_hz": 1e6, "periods": 0}, "periods"),
    ({"kind": "clock", "frequency_hz": 1e6, "periods": 1, "delay_s": -1e-9}, "delay_s"),
    ({"kind": "step", "stop_s": 1e-9, "delay_s": 2e-9}, "after delay_s"),
    ({"kind": "sequence", "bits": 110, "ui_s": 1e-9}, "quote it"),
    ({"kind": "sequence", "bits": "012", "ui_s": 1e-9}, "string of 0 and 1"),
    ({"kind": "sequence", "bits": "", "ui_s": 1e-9}, "string of 0 and 1"),
    ({"kind": "sequence", "bits": "01", "ui_s": 0}, "ui_s"),
    ({"kind": "pwl", "times_s": [0, 1e-9], "values_fraction": [0], "stop_s": 2e-9}, "same length"),
    ({"kind": "pwl", "times_s": [0, 0], "values_fraction": [0, 1], "stop_s": 2e-9}, "increase strictly"),
    ({"kind": "pwl", "times_s": [0, 1e-9], "values_fraction": [0, 1.5], "stop_s": 2e-9}, "fractions"),
    ({"kind": "pwl", "times_s": [0, 3e-9], "values_fraction": [0, 1], "stop_s": 2e-9}, "before the last"),
    ({"kind": "prbs", "order": 8, "bits": 10, "ui_s": 1e-9}, "order must be one of 7, 9, 15"),
    ({"kind": "prbs", "order": 9, "bits": 10, "ui_s": 1e-9, "seed": 0}, "seed must be from 1 to 511"),
    ({"kind": "prbs", "order": 7, "bits": 10, "ui_s": 1e-9, "seed": 128}, "seed must be from 1 to 127"),
    ({"kind": "prbs", "order": 9, "bits": 0, "ui_s": 1e-9}, "bits"),
    ({"kind": "prbs", "order": 9, "bits": "10", "ui_s": 1e-9}, "whole number"),
    ("clock", "mapping"),
])
def test_stimulus_errors_say_what_to_fix(stimulus, words):
    message = _error(_ch(stimulus=stimulus))
    assert "si channel C: stimulus" in message and words in message


def test_a_sequence_may_be_written_as_a_list_of_bits():
    st = _loaded(_ch(stimulus={"kind": "sequence", "bits": [0, 1, 1, 0], "ui_s": 1e-9})).channels[0].stimulus
    assert st.bits == "0110"


@pytest.mark.parametrize("limits, words", [
    ({"overshoot_v": -0.1}, "overshoot_v"),
    ({"settling_band_v": 0}, "settling_band_v"),
    ({"rise_time_max_s": 0}, "rise_time_max_s"),
    ({"delay_max_s": "fast"}, "delay_max_s"),
    ({"delay_min_s": 3e-9, "delay_max_s": 2e-9}, "delay_min_s"),
    ([1], "mapping"),
])
def test_limits_are_checked(limits, words):
    message = _error(_ch(limits=limits))
    assert "si channel C: limits" in message and words in message or "must be a mapping" in message


def test_zero_limits_that_can_be_zero_are_kept():
    lim = _loaded(_ch(limits={"overshoot_v": 0, "delay_min_s": 0})).channels[0].limits
    assert lim.overshoot_v == 0.0 and lim.delay_min_s == 0.0 and lim.settling_band_v is None


def test_observe_is_a_list_of_pins_each_once():
    assert _loaded(_ch(observe=["U9.4", "R7.1"])).channels[0].observe == ["U9.4", "R7.1"]
    assert "not REF.PIN" in _error(_ch(observe=["U9"]))
    assert "twice" in _error(_ch(observe=["U9.4", "U9.4"]))
    assert "list of pins" in _error(_ch(observe="U9.4"))


@pytest.mark.parametrize("thresholds, words", [
    ("jesd8_99", "unknown preset"),
    ({"vinl_v": 2, "vinh_v": 1}, "below vinh_v"),
    ({"vinl_v": 1}, "needs vinl_v and vinh_v"),
    (3, "preset name"),
])
def test_thresholds_are_a_known_preset_or_two_levels(thresholds, words):
    message = _error(_ch(receivers=[{"pin": "U1.1", "thresholds": thresholds}]))
    assert "thresholds" in message and words in message


def test_a_preset_error_lists_the_presets(si_row):
    si_row("P-errors", case="unknown preset")
    message = _error(_ch(receivers=[{"pin": "U1.1", "thresholds": "lvcmos"}]))
    for name in ("jesd8_lvcmos33", "jesd8_25", "jesd8_18", "jesd8_15", "jesd8_12", "cmos5"):
        assert name in message


def test_a_receiver_takes_thresholds_with_a_simple_or_an_ibis_model():
    r = _loaded(_ch(receivers=[{"pin": "U1.1", "simple": {"c_in_f": 1e-12}, "thresholds": "cmos5"}])
                ).channels[0].receivers[0]
    assert r.thresholds == SiThresholds(preset="cmos5") and r.c_in_f == 1e-12


@pytest.mark.parametrize("simple, words", [
    ({"v_high_v": 3.3, "edge_10_90_s": 1e-9}, "needs r_out_ohm"),
    ({"r_out_ohm": 25, "edge_10_90_s": 1e-9}, "needs v_high_v"),
    ({"r_out_ohm": 25, "v_high_v": 3.3}, "needs edge_10_90_s"),
    ({"r_out_ohm": 0, "v_high_v": 3.3, "edge_10_90_s": 1e-9}, "r_out_ohm"),
    ({"r_out_ohm": 25, "v_high_v": 3.3, "edge_10_90_s": 0}, "edge_10_90_s"),
    ({"r_out_ohm": 25, "v_high_v": 0.0, "edge_10_90_s": 1e-9}, "above v_low_v"),
    ({"r_out_ohm": 25, "v_high_v": 3.3, "edge_10_90_s": 1e-9, "c_comp_f": -1e-12}, "c_comp_f"),
])
def test_a_simple_driver_is_checked(simple, words):
    message = _error(_ch(driver={"pin": "U1.1", "simple": simple}))
    assert "driver U1.1: simple" in message and words in message


def test_a_driver_with_simple_and_model_is_refused(si_row):
    si_row("P-errors", case="a driver with simple and model")
    block = {"models": [{"name": "m", "ibis": {"library": "a.ibs", "sha256": SHA_IBS}}],
             "channels": [{"name": "C", "driver": {
                 "pin": "U1.1", "model": "m", "buffer": "B",
                 "simple": {"r_out_ohm": 25, "v_high_v": 3.3, "edge_10_90_s": 1e-9}}}]}
    message = _error(block)
    assert "an IBIS model (model, buffer) or a simple one (simple), not both" in message


def test_corners_stay_an_ibis_models_not_a_simple_drivers():
    assert "need model and buffer" in _error(_ch(driver={
        "pin": "U1.1", "corners": ["typ"], "simple": {"r_out_ohm": 25, "v_high_v": 3.3,
                                                      "edge_10_90_s": 1e-9}}))


def test_rail_v_is_a_shunt_part_key_and_zero_is_a_value():
    parts = _loaded(_ch(shunt_parts={"R9": {"resistance_ohm": 49.9, "rail_v": 0}})).channels[0].shunt_parts
    assert parts["R9"].rail_v == 0.0
    assert "rail_v" in _error(_ch(shunt_parts={"R9": {"resistance_ohm": 1, "rail_v": "3v3"}}))


def _channel_with_shunt(rail_v=None, refs=(("GND", True),)) -> SiChannel:
    return SiChannel("C", shunt_parts={"R9": SiPartValue("49R9", resistance_ohm=49.9, confirmed=True,
                                                         rail_v=rail_v)},
                     reference_nets=[SiReferenceNet(n, c) for n, c in refs])


def test_a_shunt_to_a_non_reference_net_needs_rail_v(si_row):
    si_row("P-errors", case="shunt to a non-reference net without rail_v")
    c = _channel_with_shunt()
    with pytest.raises(ProjectError) as e:
        c.shunt_rail_v("R9", "+3V3")
    assert "give rail_v" in str(e.value) and "+3V3" in str(e.value) and "R9" in str(e.value)
    assert _channel_with_shunt(rail_v=1.65).shunt_rail_v("R9", "+3V3") == 1.65


def test_a_shunt_to_a_confirmed_reference_net_is_0_v_and_an_unconfirmed_one_is_not():
    assert _channel_with_shunt().shunt_rail_v("R9", "GND") == 0.0
    assert _channel_with_shunt(rail_v=0.0).shunt_rail_v("R9", "GND") == 0.0
    with pytest.raises(ProjectError, match="gives rail_v 3.3"):
        _channel_with_shunt(rail_v=3.3).shunt_rail_v("R9", "GND")
    with pytest.raises(ProjectError, match="not a confirmed reference net"):
        _channel_with_shunt(refs=(("GND", False),)).shunt_rail_v("R9", "GND")
    layered = SiChannel("C", shunt_parts={"R9": SiPartValue(resistance_ohm=1.0)},
                        reference_nets={"F.Cu": [SiReferenceNet("GND", True)], "B.Cu": []})
    assert layered.shunt_rail_v("R9", "GND") == 0.0
    with pytest.raises(ProjectError, match="not a shunt part"):
        layered.shunt_rail_v("R1", "GND")


@pytest.mark.parametrize("sweep, words", [
    ({"corners": []}, "corners"),
    ({"corners": ["slow"]}, "corners"),
    ({"corners": ["typ", "typ"]}, "twice"),
    ({"series_r_ohm": [0, 22]}, "maps a part reference"),
    ({"series_r_ohm": {"R7": []}}, "non-empty list"),
    ({"series_r_ohm": {"R7": [-1]}}, "series_r_ohm R7"),
    ({"series_r_ohm": {"R7": [22, 22]}}, "twice"),
    ({"series_r_ohm": {"U1.2": [22]}}, "not a part reference"),
    ({"buffers": []}, "non-empty list"),
    ({"buffers": ["A", "A"]}, "twice"),
    ({"c_load_f": [-1e-12]}, "c_load_f"),
    ({"c_load_f": "5p"}, "non-empty list"),
])
def test_sweeps_are_checked(sweep, words):
    message = _error(_ch(sweep=sweep))
    assert "si channel C: sweep" in message and words in message


def test_a_sweep_of_a_shunt_part_or_of_a_simple_drivers_buffers_is_refused():
    assert "a shunt part" in _error(_ch(shunt_parts={"R9": {"resistance_ohm": 1}},
                                        sweep={"series_r_ohm": {"R9": [0]}}))
    simple = {"pin": "U1.1", "simple": {"r_out_ohm": 25, "v_high_v": 3.3, "edge_10_90_s": 1e-9}}
    assert "an IBIS model's" in _error(_ch(driver=simple, sweep={"buffers": ["B"]}))
    assert "an IBIS model's" in _error(_ch(driver=simple, sweep={"corners": ["typ"]}))
    ok = _loaded(_ch(driver=simple, sweep={"c_load_f": [0, 1e-12], "series_r_ohm": {"R7": [0]}}))
    assert ok.channels[0].sweep.c_load_f == [0.0, 1e-12]


def test_stackup_variants_are_named_override_sets():
    v = _loaded({"stackup_variants": [{"name": "low_k", "dielectrics": [
        {"between": ["F.Cu", "In1.Cu"], "epsilon_r": 3.8}], "copper": {"resistivity_ohm_m": 1.8e-8}}]}
                ).stackup_variants
    assert v[0].name == "low_k" and v[0].materials.dielectrics[0].epsilon_r == 3.8
    assert v[0].materials.copper.resistivity_ohm_m == 1.8e-8
    assert "needs a name" in _error({"stackup_variants": [{"dielectrics": []}]})
    assert "overrides nothing" in _error({"stackup_variants": [{"name": "v"}]})
    assert "unique" in _error({"stackup_variants": [{"name": "v", "copper": {"tempco_per_k": 0.004}},
                                                    {"name": "v", "copper": {"tempco_per_k": 0.003}}]})
    assert "si stackup variant v" in _error({"stackup_variants": [
        {"name": "v", "dielectrics": [{"between": ["F.Cu", "In1.Cu"]}]}]})
    assert "must be a list" in _error({"stackup_variants": {"name": "v"}})


VARIANT_THICKNESS = {"stackup_variants": [
    {"name": "thin", "dielectrics": [{"between": ["F.Cu", "In1.Cu"], "thickness_mm": 0.15}]},
    {"name": "heavy", "copper": {"thickness_mm": {"F.Cu": 0.07, "B.Cu": 0.07}}},
    {"name": "etched", "copper": {"etch": {"top_width_reduction_mm_per_mm": 0.7}}},
    {"name": "all", "dielectrics": [{"between": ["F.Cu", "In1.Cu"], "epsilon_r": 4.0, "thickness_mm": 0.18}],
     "copper": {"resistivity_ohm_m": 1.8e-8, "thickness_mm": {"F.Cu": 0.05}}}]}


def test_a_stackup_variant_takes_thicknesses_and_an_etch_alone(tmp_path):
    """Task 3.6 (4.1's proposed keys, the Step D fix V carry): a variant's dielectric takes
    ``thickness_mm`` (its new total) and its copper ``thickness_mm: {layer: mm}``; a thickness alone or an
    etch alone is an override; strict keys; the round trip keeps them; save writes them."""
    v = _loaded(VARIANT_THICKNESS).stackup_variants
    assert [x.name for x in v] == ["thin", "heavy", "etched", "all"]
    m = [x.materials for x in v]
    assert m[0].dielectrics[0].thickness_mm == 0.15 and m[0].dielectrics[0].epsilon_r is None
    assert m[1].copper.thickness_mm == {"F.Cu": 0.07, "B.Cu": 0.07}
    assert m[2].copper.etch_top_width_reduction_mm_per_mm == 0.7 and not m[2].copper.thickness_mm
    assert m[3].dielectrics[0].thickness_mm == 0.18 and m[3].copper.thickness_mm == {"F.Cu": 0.05}
    path = tmp_path / "p.coppernicus.yml"
    Project.from_dict({"board": "b.kicad_pcb", "si": VARIANT_THICKNESS}, path).save(path)
    assert Project.load(path).si.stackup_variants == v
    assert yaml.safe_load(path.read_text())["si"] == VARIANT_THICKNESS


@pytest.mark.parametrize("block, words", [
    ({"materials": {"copper": {"thickness_mm": {"F.Cu": 0.07}}}}, "unknown copper key thickness_mm"),
    ({"materials": {"dielectrics": [{"between": ["F.Cu", "In1.Cu"], "thickness_mm": 0.1}]}},
     "unknown dielectric key thickness_mm"),
    ({"stackup_variants": [{"name": "v", "thickness_mm": 0.1}]}, "unknown stackup variant key thickness_mm"),
    ({"stackup_variants": [{"name": "v", "copper": {"thickness_mm": 0.07}}]}, "maps copper layer names"),
    ({"stackup_variants": [{"name": "v", "copper": {"thickness_mm": {}}}]}, "maps copper layer names"),
    ({"stackup_variants": [{"name": "v", "copper": {"thickness_mm": {"F.Cu": 0}}}]}, "above 0"),
    ({"stackup_variants": [{"name": "v", "copper": {"thickness_mm": {"F.Cu": "1oz"}}}]}, "F.Cu"),
    ({"stackup_variants": [{"name": "v", "dielectrics": [{"between": ["F.Cu", "In1.Cu"],
                                                           "thickness_mm": -0.1}]}]}, "above 0"),
    ({"stackup_variants": [{"name": "v", "dielectrics": [{"between": ["F.Cu", "In1.Cu"]}]}]},
     "epsilon_r or loss_tangent or thickness_mm"),
    ({"stackup_variants": [{"name": "v", "copper": {"source": "fab"}}]},          # Step E review W M8
     "copper gives no value: set resistivity_ohm_m, tempco_per_k, etch or thickness_mm"),
])
def test_the_variant_thicknesses_are_checked_and_only_a_variant_takes_them(block, words):
    """``si.materials`` never takes a thickness (a thickness what-if re-stacks the board: a variant)."""
    assert words in _error(block)


def test_save_never_writes_a_thickness_into_si_materials(tmp_path):
    """Save never writes what load refuses: a thickness set on ``si.materials`` is refused at save."""
    si = SiProject(materials=SiMaterials(copper=SiCopper(thickness_mm={"F.Cu": 0.07})))
    with pytest.raises(ProjectError, match="thickness_mm"):
        Project(si=si).save(tmp_path / "p.coppernicus.yml")
    assert not (tmp_path / "p.coppernicus.yml").exists()


@pytest.mark.parametrize("options, words", [
    ({"timestep_factor": 2}, "at most 1"),
    ({"timestep_factor": 1.0001}, "can only tighten"),
    ({"timestep_factor": 0}, "timestep_factor"),
    ({"timestep_factor": "half"}, "timestep_factor"),
    ({"copper_temp_c": -300}, "copper_temp_c"),
    ({"copper_temp_c": "hot"}, "copper_temp_c"),
    ({"max_window_factor": 0.5}, "at least 1"),
    ({"max_window_factor": 0}, "max_window_factor"),
    ({"max_window_factor": "big"}, "max_window_factor"),
    ({"max_window_factor": True}, "max_window_factor"),
    ({"max_window_factor": float("inf")}, "max_window_factor"),
])
def test_the_new_options_are_checked(options, words, si_row):
    si_row("P-errors", case="timestep_factor > 1 and the other option values")
    message = _error({"options": options})
    assert "si options" in message and words in message


def test_the_options_defaults_and_a_tightened_step():
    o = SiOptions()
    assert o.copper_temp_c is None and o.timestep_factor == 1.0      # unset: the settings' (V-M9)
    assert _loaded({"options": {"timestep_factor": 0.25, "copper_temp_c": 0}}).options == SiOptions(
        copper_temp_c=0.0, timestep_factor=0.25)
    assert _loaded({"options": {"timestep_factor": 1}}).options.timestep_factor == 1.0


def test_a_file_without_si_loads_unchanged(tmp_path, si_row):
    si_row("P-no-si", case="a file without si:")
    path = tmp_path / "p.coppernicus.yml"
    path.write_text("board: b.kicad_pcb\nrails: []\n")
    p = Project.load(path)
    assert p.si == SiProject() and "si" not in p.to_dict()


def test_save_refuses_a_state_load_would_refuse_and_writes_nothing(tmp_path, si_row):
    si_row("P-save-refuses", case="an invalid state")
    path = tmp_path / "p.coppernicus.yml"
    path.write_text("board: b.kicad_pcb\nrails: []\n")
    before = path.read_bytes()
    bad = {
        "negative sweep value": SiProject(channels=[SiChannel("C", sweep=SiSweep(c_load_f=[-1.0]))]),
        "confirmed part without a value": SiProject(channels=[SiChannel(
            "C", series_parts={"R1": SiPartValue(confirmed=True)})]),
        "step factor above 1": SiProject(options=SiOptions(timestep_factor=2.0)),
        "window cap below 1": SiProject(options=SiOptions(max_window_factor=0.5)),
        "unknown preset": SiProject(channels=[SiChannel("C", receivers=[
            SiReceiver("U1.1", thresholds=SiThresholds(preset="nope"))])]),
        "two channels, one name": SiProject(channels=[SiChannel("C"), SiChannel("C")]),
        "stimulus of an unknown kind": SiProject(channels=[SiChannel("C", stimulus=SiStimulus("chirp"))]),
    }
    for name, si in bad.items():
        project = Project(board="b.kicad_pcb", si=si)
        with pytest.raises(ProjectError, match="refusing to save"):
            project.save(path)
        assert path.read_bytes() == before, name
    fresh = tmp_path / "new.coppernicus.yml"
    with pytest.raises(ProjectError, match="nothing written"):
        Project(board="b.kicad_pcb", si=bad["step factor above 1"]).save(fresh)
    assert not fresh.exists()


def test_a_refused_save_leaves_the_project_untouched(tmp_path):
    project = Project(board="sub/b.kicad_pcb", si=SiProject(options=SiOptions(timestep_factor=3.0)))
    with pytest.raises(ProjectError):
        project.save(tmp_path / "p.coppernicus.yml")
    assert project.board == "sub/b.kicad_pcb" and project.path is None


def test_the_new_keys_are_strict_through_a_file(tmp_path):
    path = _write(tmp_path, _ch(stimulus={"kind": "clock", "frequency_hz": 1e6, "periods": 2,
                                          "frequency": 3}))
    with pytest.raises(ProjectError, match="unknown clock stimulus key frequency "):
        Project.load(path)


# ---------------------------------------------------------------------- Step C fix wave (part E)

def test_save_refuses_states_the_file_cannot_hold(tmp_path):
    """V-M12: a state whose written form would lose data is refused, not normalised: thresholds with
    a preset AND values (the file holds one or the other), a stimulus field of another kind away from
    its default (it is not written). Nothing is written."""
    path = tmp_path / "p.coppernicus.yml"
    path.write_text("board: b.kicad_pcb\nrails: []\n")
    before = path.read_bytes()
    bad = {
        "preset and values": (SiProject(channels=[SiChannel("C", receivers=[SiReceiver(
            "U1.1", thresholds=SiThresholds(preset="cmos5", vinl_v=0.8, vinh_v=2.0))])]), "preset"),
        "width on a step": (SiProject(channels=[SiChannel("C", stimulus=SiStimulus(
            "step", stop_s=1e-8, width_s=2e-9))]), "width_s"),
        "duty on a sequence": (SiProject(channels=[SiChannel("C", stimulus=SiStimulus(
            "sequence", bits="01", ui_s=1e-9, duty=0.3))]), "duty"),
        "a bit string on a prbs": (SiProject(channels=[SiChannel("C", stimulus=SiStimulus(
            "prbs", order=7, bit_count=10, ui_s=1e-9, bits="0101"))]), "bits"),
    }
    for name, (si, word) in bad.items():
        with pytest.raises(ProjectError, match="refusing to save") as e:
            Project(board="b.kicad_pcb", si=si).save(path)
        assert word in str(e.value), (name, str(e.value))
        assert path.read_bytes() == before, name
    # a field of another kind AT its default is not data: saved as before
    ok = SiProject(channels=[SiChannel("C", stimulus=SiStimulus("step", stop_s=1e-8, duty=0.5, seed=1))])
    Project(board="b.kicad_pcb", si=ok).save(path)
    assert Project.load(path).si == ok


def test_the_si_copper_temperature_follows_the_settings_unless_set():
    """V-M9: si.options.copper_temp_c unset (None, not written) takes PI's settings.copper_temp_c (one
    temperature for one board); set, it is the SI one, and a value differing from the settings' is a
    load warning naming both."""
    p = Project.from_dict({"board": "b.kicad_pcb", "settings": {"copper_temp_c": 60.0}, "si": {}})
    assert p.si.options.copper_temp_c is None
    temp, source = p.si_copper_temp_c()
    assert temp == 60.0 and "settings.copper_temp_c" in source
    assert not p.load_warnings
    q = Project.from_dict({"board": "b.kicad_pcb", "settings": {"copper_temp_c": 60.0},
                           "si": {"options": {"copper_temp_c": 85.0}}})
    temp, source = q.si_copper_temp_c()
    assert temp == 85.0 and "si.options.copper_temp_c" in source
    warn = [w for w in q.load_warnings if "copper_temp_c" in w]
    assert warn and "85" in warn[0] and "60" in warn[0]
    same = Project.from_dict({"board": "b.kicad_pcb", "settings": {"copper_temp_c": 60.0},
                              "si": {"options": {"copper_temp_c": 60.0}}})
    assert not same.load_warnings
    assert "si" not in Project(si=SiProject(options=SiOptions())).to_dict()


def test_a_duplicate_key_outside_si_is_a_warning_naming_it(tmp_path):
    """Owner decision 2026-12-03 (6): outside si: a key given twice still loads, the last one winning as
    YAML loads it, with a warning naming the key and both lines; inside si: it stays an error."""
    path = tmp_path / "pi.coppernicus.yml"
    path.write_text("board: b.kicad_pcb\nsettings: {max_edge_mm: 0.3, max_edge_mm: 0.4}\nrails: []\n"
                    "rails: []\n")
    with pytest.warns(UserWarning) as record:
        project = Project.load(path)
    assert project.settings.max_edge_mm == 0.4
    hits = [w for w in project.load_warnings if "max_edge_mm" in w]
    assert hits and "line 2" in hits[0] and "settings" in hits[0]
    assert any("rails" in w and "line 3" in w and "line 4" in w for w in project.load_warnings)
    issued = sorted(str(w.message) for w in record)
    assert issued == sorted(f"{path.name}: {w}" for w in project.load_warnings)
    with pytest.warns(UserWarning):
        again = Project.load(path)
    assert again.load_warnings == project.load_warnings                     # every load says it


def test_a_project_without_duplicates_loads_without_warnings(tmp_path):
    path = tmp_path / "p.coppernicus.yml"
    path.write_text("board: b.kicad_pcb\nrails: []\n")
    assert Project.load(path).load_warnings == []
    for example in EXAMPLES:
        assert Project.load(example).load_warnings == [], example.name


def test_the_project_module_loads_without_the_engine():
    """The stimulus schema lives in project.py (load, save and the engine's build use it): importing
    the project module must not pull in the engine or KiPI."""
    import subprocess
    import sys
    code = ("import sys, coppernicus.project; "
            "print(any(m == 'kipi' or m.startswith('kipi.') for m in sys.modules), "
            "any(m == 'coppernicus.engine' or m.startswith('coppernicus.engine.') for m in sys.modules))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                         timeout=120)
    assert out.stdout.split() == ["False", "False"]


@pytest.mark.parametrize("stimulus, words", [
    ({"kind": "prbs", "order": 9, "bits": 1, "ui_s": 1e-9}, "at least 2"),
    ({"kind": "sequence", "bits": "0", "ui_s": 1e-9}, "at least 2 bits"),
    ({"kind": "sequence", "bits": "000", "ui_s": 1e-9}, "no transition"),
    ({"kind": "sequence", "bits": "01" * 500_001, "ui_s": 1e-9}, "bits"),
    ({"kind": "prbs", "order": 9, "bits": 1_000_001, "ui_s": 1e-9}, "bits"),
    ({"kind": "clock", "frequency_hz": 1e6, "periods": 50_001}, "edges"),
    ({"kind": "pwl", "times_s": [0, 1e-9, 1e-9], "values_fraction": [0, 0, 1], "stop_s": 2e-9}, "rise time"),
])
def test_the_stimulus_bounds_are_the_engines(stimulus, words):
    """V-I1: one schema, so the load refuses what the stimulus builder would refuse (prbs bits >= 2; a
    sequence of 2 or more bits with a transition; the edge and bit bounds; a zero-time change in a pwl
    refused with a hint)."""
    message = _error(_ch(stimulus=stimulus))
    assert "si channel C: stimulus" in message and words in message, message


def test_the_window_cap_option_round_trips_and_is_omitted_at_its_default(tmp_path):
    """si.options.max_window_factor (owner ruling 2026-12-04): the coupling window's cap, × its
    starting window; default 4 (the extractor's), not written then; any number from 1 read back."""
    from coppernicus.engine.si.extract import DEFAULT_MAX_WINDOW_FACTOR
    assert SiOptions().max_window_factor == DEFAULT_MAX_WINDOW_FACTOR == 4.0
    assert "si" not in Project(si=SiProject(options=SiOptions(max_window_factor=4.0))).to_dict()
    for factor in (1, 2.5, 8):
        path = _save(tmp_path, SiProject(options=SiOptions(max_window_factor=float(factor))))
        assert Project.load(path).si.options.max_window_factor == factor
        assert Project.load(path).to_dict()["si"]["options"] == {"max_window_factor": factor}
    assert _loaded({"options": {"max_window_factor": 8}}).options == SiOptions(max_window_factor=8.0)
