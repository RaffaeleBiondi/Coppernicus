"""The app's SI setup (0.6.x Task 2.2, spec D7, D8, D9, D10, D12, D15), offscreen: a channel proposed from a
net of the Nets list, the driver chosen from the net's pins, the checklist where nothing starts confirmed
and an edited value loses its tick, "Add to project" writing only the ticked items, the models, stimulus,
limits and sweeps tabs (each edit through the project's own checks), and the IBIS model not in the
library. Synthetic examples only; settings, cache and IBIS library in temporary folders."""

import os

import pytest

pytest.importorskip("PySide6")

from test_app_window import run_in_window  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
RELAXED = os.path.join(ROOT, "examples", "si", "si-relaxed.coppernicus.yml")
IBIS_PROJECT = os.path.join(ROOT, "examples", "si", "si-ibis.coppernicus.yml")
BOARD = os.path.join(ROOT, "examples", "si", "si.kicad_pcb")
IBS = os.path.join(ROOT, "examples", "si", "synthetic_io33.ibs")

# In the child process: wait for the proposal, and type into the panel's fields as a user would.
HELP = '''
        import time as _time
        panel = window.si_panel

        def wait_idle(timeout=120.0):
            end = _time.monotonic() + timeout
            while window.si.busy() or panel.proposing():
                app.processEvents()
                _time.sleep(0.02)
                assert _time.monotonic() < end, "the proposal did not end"
            app.processEvents()

        def type_in(edit, text):
            edit.setText(text)
            edit.editingFinished.emit()
            app.processEvents()

        def choose(combo, data):
            i = combo.findData(data)
            assert i >= 0, (data, [combo.itemData(k) for k in range(combo.count())])
            combo.setCurrentIndex(i)
            app.processEvents()

        def tick(box, on=True):
            assert box.isEnabled()
            box.setChecked(on)
            app.processEvents()

        def propose_clk():
            window.open_board(BOARD)
            window.dirty = False
            window.nets.select("CLK")                     # the Nets list's net
            app.processEvents()
            assert window.net == "CLK"
            panel.new_channel()
            wait_idle()
            assert panel.draft() is not None, panel.status.text()
'''


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    """The app's settings, the extraction cache and the IBIS library in temp folders (the child process
    inherits them): never the user's."""
    monkeypatch.setenv("COPPERNICUS_SETTINGS_DIR", str(tmp_path / "settings"))
    monkeypatch.setenv("COPPERNICUS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("COPPERNICUS_IBIS_LIBRARY", str(tmp_path / "ibis"))


def _run(body: str) -> None:
    names = (("BOARD", BOARD), ("RELAXED", RELAXED), ("IBIS_PROJECT", IBIS_PROJECT), ("IBS", IBS))
    paths = "".join(f"        {name} = {value!r}\n" for name, value in names)
    run_in_window(body.replace("        #HELP\n", paths + HELP))


def test_proposal_starts_unconfirmed():
    _run('''
        #HELP
        propose_clk()
        ch = panel.draft()
        assert ch.name == "CLK"
        assert ch.unconfirmed() and all(not p.confirmed for p in ch.series_parts.values())
        assert all(not r.confirmed for refs in ch.reference_nets.values() for r in refs)
        # two driver candidates on CLK: none chosen, the list holds the net's pins, the candidates marked
        assert ch.driver is None and panel.driver_box.currentData() is None
        pins = [panel.driver_box.itemData(i) for i in range(panel.driver_box.count())]
        assert set(pins) == {None, "U1.1", "U2.1"}, pins
        assert "candidate" in panel.driver_box.itemText(panel.driver_box.findData("U1.1"))
        assert not panel.driver_tick.isEnabled()
        for box in [*panel.part_ticks.values(), *panel.ref_ticks.values(), *panel.receiver_ticks.values()]:
            assert not box.isChecked()
        assert panel.part_values["R1"].value() == 33.0              # read from its Value 33R
        assert "33R" in panel.part_from["R1"].text()
        # the one-candidate case: proposed from the driver, it is there but not confirmed
        panel.set_driver("U1.1")
        wait_idle()
        ch = panel.draft()
        assert ch.driver.pin == "U1.1" and not ch.driver.confirmed and not panel.driver_tick.isChecked()
        assert [r.pin for r in ch.receivers] == ["U2.1"] and not ch.receivers[0].confirmed
        assert ch.name == "CLK"                                      # the name chosen stays
        assert window.project.si.channels == []                      # nothing written yet
    ''')


def test_value_edit_clears_confirmation():
    _run('''
        #HELP
        propose_clk()
        tick(panel.part_ticks["R1"])
        assert panel.draft().series_parts["R1"].confirmed
        type_in(panel.part_values["R1"], "33")                     # the same value: the tick stays
        assert panel.draft().series_parts["R1"].confirmed and panel.part_ticks["R1"].isChecked()
        type_in(panel.part_values["R1"], "22 Ω")
        part = panel.draft().series_parts["R1"]
        assert part.resistance_ohm == 22.0 and part.from_value == "33R" and not part.confirmed
        assert not panel.part_ticks["R1"].isChecked()
        type_in(panel.part_values["R1"], "")                       # no value: it cannot be confirmed
        assert panel.draft().series_parts["R1"].resistance_ohm is None
        assert not panel.part_ticks["R1"].isEnabled()
    ''')


def test_add_to_project_writes_only_ticked_items():
    _run('''
        #HELP
        propose_clk()
        panel.set_driver("U1.1")
        wait_idle()
        tick(panel.ref_ticks[("In1.Cu", "GND")])
        tick(panel.driver_tick)
        assert window.dirty is False
        panel.add_to_project()
        assert window.dirty is True and panel.draft() is None
        assert panel.current_channel() == "CLK" and panel.channel_names() == ["CLK"]
        from coppernicus.project import _si_out
        entry = _si_out(window.project.si)["channels"][0]
        assert entry["series_parts"] == {"R1": {"resistance_ohm": 33.0, "from_value": "33R"}}, entry
        assert entry["reference_nets"] == {"In1.Cu": [{"net": "GND", "confirmed": True}]}
        assert entry["driver"] == {"pin": "U1.1", "confirmed": True}
        assert entry["receivers"] == [{"pin": "U2.1"}]
        assert sorted(window.project.si.channels[0].unconfirmed()) == ["receiver U2.1", "series part R1"]
        # the channel opens in the same checklist; an edit there goes to the project
        tick(panel.receiver_ticks["U2.1"])
        assert window.project.si.channels[0].receivers[0].confirmed
    ''')


def test_driver_chosen_from_the_nets_pins_proposes_from_that_pin():
    _run('''
        #HELP
        propose_clk()
        asked = []
        real = window.si.propose
        window.si.propose = lambda **kw: (asked.append(kw), real(**kw))[1]
        choose(panel.driver_box, "U1.1")
        wait_idle()
        assert asked == [{"driver": "U1.1"}], asked
        assert panel.draft().driver.pin == "U1.1"
        assert panel.driver_box.currentData() == "U1.1"
        # from outside (the Channel page's map): the same call
        panel.set_driver("U2.1")
        wait_idle()
        assert asked[-1] == {"driver": "U2.1"} and panel.draft().driver.pin == "U2.1"
    ''')


def test_built_channel_equals_si_relaxed_and_saves_as_write_project(tmp_path):
    """Acceptance: built in the app from U1.1 with si-relaxed's ticks, models, stimulus and limits, the saved
    project's channel loads equal to si-relaxed's, and its si: block is what write_project writes."""
    saved = tmp_path / "built.coppernicus.yml"
    reference = tmp_path / "reference.coppernicus.yml"
    _run(f'''
        #HELP
        from pathlib import Path
        import yaml
        from coppernicus.project import Project
        from coppernicus.service.session import Session
        propose_clk()
        choose(panel.driver_box, "U1.1")
        wait_idle()
        for box in (panel.part_ticks["R1"], panel.ref_ticks[("In1.Cu", "GND")], panel.driver_tick,
                    panel.receiver_ticks["U2.1"]):
            tick(box)
        panel.add_to_project()
        # Models: a simple driver and receiver, the receiver judged by a JESD8 preset
        choose(panel.end_kind["U1.1"], "simple")
        type_in(panel.simple_fields[("U1.1", "r_out_ohm")], "20")
        type_in(panel.simple_fields[("U1.1", "v_high_v")], "3.3")
        assert window.project.si.channels[0].driver.simple is None      # incomplete: nothing held yet
        type_in(panel.simple_fields[("U1.1", "edge_10_90_s")], "100p")
        assert window.project.si.channels[0].driver.simple.r_out_ohm == 20.0
        choose(panel.end_kind["U2.1"], "simple")
        type_in(panel.simple_fields[("U2.1", "c_in_f")], "2p")
        choose(panel.threshold_source["U2.1"], "preset")
        choose(panel.threshold_preset["U2.1"], "jesd8_lvcmos33")
        # Stimulus: a clock
        choose(panel.stimulus_kind, "clock")
        type_in(panel.stimulus_fields["frequency_hz"], "100 MHz")
        assert window.project.si.channels[0].stimulus is None            # needs periods
        type_in(panel.stimulus_fields["periods"], "2")
        type_in(panel.stimulus_fields["delay_s"], "100 ps")
        # Limits
        type_in(panel.limit_fields["overshoot_v"], "1")
        type_in(panel.limit_fields["delay_max_s"], "1 ns")
        type_in(panel.limit_fields["z0_min_ohm"], "45")
        type_in(panel.limit_fields["z0_max_ohm"], "55")
        window._save(Path({str(saved)!r}))
        assert window.dirty is False
        built = Project.load({str(saved)!r}).si
        relaxed = Project.load(RELAXED).si
        assert built.channels[0] == relaxed.channels[0], (built.channels[0], relaxed.channels[0])
        # the same entry written by write_project: identical si: YAML
        si = yaml.safe_load(open(RELAXED, encoding="utf-8"))["si"]
        Session().write_project({str(reference)!r}, board_path=BOARD, si=si)
        def si_text(path):
            text = open(path, encoding="utf-8").read()
            return text[text.index("\\nsi:\\n"):]
        assert si_text({str(saved)!r}) == si_text({str(reference)!r})
    ''')


def test_ibis_missing_shows_hint_and_import():
    """Review Focus 5: a model whose file is not in the library shows "not in your IBIS library", the
    service's hint and an Import button; importing the file clears it."""
    _run('''
        #HELP
        from coppernicus.service.si import HINTS
        from coppernicus.service import errors as E
        window.open_project(IBIS_PROJECT)
        app.processEvents()
        panel.refresh()
        for pin in ("U1.1", "U2.1"):
            note = panel.library_notes[pin]
            assert "not in your IBIS library" in note.text(), note.text()
            assert HINTS[E.SI_IBIS_NOT_IN_LIBRARY] in note.text()
            assert not panel.import_buttons[pin].isHidden() and not note.isHidden()
        panel.import_ibis_file(IBS)
        app.processEvents()
        for pin in ("U1.1", "U2.1"):
            assert "not in your IBIS library" not in panel.library_notes[pin].text()
            assert panel.import_buttons[pin].isHidden()
        assert panel.ibis_buffer["U1.1"].currentData() == "SYN_LVC33_DRV12"
    ''')


def test_ibis_model_chosen_from_the_library():
    """An IBIS end: a library file, then its buffer; the si.models entry names the file by name and
    sha256 (its .pkg too), never a path; nothing is prefilled."""
    _run('''
        #HELP
        from coppernicus.service.ibis import import_ibis
        import_ibis(IBS)
        window.open_project(RELAXED)
        app.processEvents()
        panel.refresh()
        choose(panel.end_kind["U1.1"], "ibis")
        assert panel.ibis_file["U1.1"].currentData() is None           # nothing prefilled
        choose(panel.ibis_file["U1.1"], "synthetic_io33.ibs")
        assert panel.ibis_buffer["U1.1"].currentData() is None
        assert window.project.si.channels[0].driver.simple is not None   # incomplete: the old one held
        choose(panel.ibis_buffer["U1.1"], "SYN_LVC33_DRV8")
        si = window.project.si
        driver = si.channels[0].driver
        assert (driver.model, driver.buffer, driver.simple) == ("SYNTHETIC_IO33", "SYN_LVC33_DRV8", None)
        model = si.model("SYNTHETIC_IO33")
        assert model.ibis.library == "synthetic_io33.ibs" and len(model.ibis.sha256) == 64
        assert model.package_model == "SYN_IO33_PKG8" and model.package_pkg.library == "synthetic_io33.pkg"
        assert "/" not in repr(model) and "\\\\" not in repr(model)
        tick(panel.corner_ticks["min"], False)                         # corners: typ and max
        assert window.project.si.channels[0].driver.corners == ("typ", "max")
        assert "not in your IBIS library" not in panel.library_notes["U1.1"].text()
    ''')


def test_limits_start_empty():
    _run('''
        #HELP
        from coppernicus.project import SI_LIMIT_KEYS, SI_Z0_LIMIT_KEYS, SiOptions
        propose_clk()
        panel.add_to_project()
        assert set(panel.limit_fields) == set(SI_LIMIT_KEYS + SI_Z0_LIMIT_KEYS)
        for key, edit in panel.limit_fields.items():
            assert edit.text() == "" and edit.value() is None, key
        keys = ("extraction_error_pct", "quick_error_pct", "waveform_error_pct_of_swing", "window_mm",
                "max_window_factor", "timestep_factor")
        assert set(keys) <= set(panel.option_fields)
        for key in keys:
            edit = panel.option_fields[key]
            assert edit.text() == "", key                            # the default as a placeholder only
            assert "default" in edit.placeholderText(), (key, edit.placeholderText())
        assert "5" in panel.option_fields["quick_error_pct"].placeholderText()
        # nothing prefilled in the models and thresholds either
        assert panel.end_kind["U1.1"].currentData() is None if "U1.1" in panel.end_kind else True
        for pin, box in panel.threshold_source.items():
            assert box.currentData() is None, pin
        assert panel.stimulus_kind.currentData() is None
        type_in(panel.option_fields["quick_error_pct"], "3")
        assert window.project.si.options.quick_error_pct == 3.0
        type_in(panel.option_fields["quick_error_pct"], "")
        assert window.project.si.options.quick_error_pct == SiOptions().quick_error_pct
    ''')


def test_invalid_edit_is_refused_and_previous_value_kept():
    _run('''
        #HELP
        window.open_project(RELAXED)
        app.processEvents()
        panel.refresh()
        window.dirty = False
        before = window.project.si.channels[0].limits
        type_in(panel.limit_fields["delay_min_s"], "2 ns")             # above delay_max_s (1 ns)
        assert window.project.si.channels[0].limits == before
        assert panel.limit_fields["delay_min_s"].text() == ""
        assert "delay_min_s" in panel.status.text() and "Not applied" in panel.status.text()
        assert window.dirty is False
        type_in(panel.option_fields["quick_error_pct"], "50")          # above the quick target's bound
        assert window.project.si.options.quick_error_pct == 5.0
        assert panel.option_fields["quick_error_pct"].text() == ""
        type_in(panel.sweep_series["R1"], "0; 22; 22")                 # a value twice
        assert window.project.si.channels[0].sweep.series_r_ohm == {}
        type_in(panel.sweep_series["R1"], "0; 22 Ω; 47")
        assert window.project.si.channels[0].sweep.series_r_ohm == {"R1": [0.0, 22.0, 47.0]}
        type_in(panel.sweep_c_load, "1p; 2p")
        assert window.project.si.channels[0].sweep.c_load_f == [1e-12, 2e-12]
        tick(panel.sweep_corners["typ"])                               # a simple driver has no corners
        assert window.project.si.channels[0].sweep.corners is None
        assert not panel.sweep_corners["typ"].isChecked()
        assert window.dirty is True
    ''')


def test_stackup_variants_edited_as_a_list():
    _run('''
        #HELP
        window.open_project(RELAXED)
        app.processEvents()
        panel.refresh()
        panel.variants_text.setPlainText("- name: thin\\n  dielectrics:\\n  - between: [F.Cu, In1.Cu]\\n"
                                         "    epsilon_r: 4.0\\n")
        panel.apply_variants()
        assert [v.name for v in window.project.si.stackup_variants] == ["thin"]
        panel.variants_text.setPlainText("- name: nothing\\n")           # overrides nothing: refused
        panel.apply_variants()
        assert [v.name for v in window.project.si.stackup_variants] == ["thin"]
        assert "Not applied" in panel.status.text()
    ''')


def test_existing_channel_proposed_again_keeps_its_setup():
    """An existing channel opens in the checklist; another driver proposes it again, keeping what the user
    set on the same parts and nets, its stimulus and limits; Add to project replaces it. A rename follows
    the channel."""
    _run('''
        #HELP
        window.open_project(RELAXED)
        app.processEvents()
        before = window.project.si.channels[0]
        assert panel.draft() is None and panel.driver_box.currentData() == "U1.1"
        assert panel.part_ticks["R1"].isChecked() and panel.ref_ticks[("In1.Cu", "GND")].isChecked()
        panel.set_driver("U2.1")
        wait_idle()
        ch = panel.draft()
        assert ch.name == "CLK" and ch.driver.pin == "U2.1" and not ch.driver.confirmed
        assert ch.series_parts["R1"].confirmed and ch.reference_nets["In1.Cu"][0].confirmed
        assert ch.stimulus == before.stimulus and ch.limits == before.limits
        assert panel.add_to_project()
        assert panel.channel_names() == ["CLK"]
        assert window.project.si.channels[0].driver.pin == "U2.1"
        type_in(panel.name_edit, "CLK_A")
        assert panel.channel_names() == ["CLK_A"] and panel.current_channel() == "CLK_A"
        assert panel.name_edit.text() == "CLK_A"
    ''')


def test_saved_si_block_equals_write_project_output(tmp_path):
    """A channel built in the app and saved: its si: block is the text write_project writes for the same
    entry, written here by hand."""
    saved = tmp_path / "built.coppernicus.yml"
    reference = tmp_path / "reference.coppernicus.yml"
    _run(f'''
        #HELP
        from pathlib import Path
        from coppernicus.service.session import Session
        propose_clk()
        panel.set_driver("U1.1")
        wait_idle()
        tick(panel.part_ticks["R1"])
        tick(panel.driver_tick)
        panel.add_to_project()
        type_in(panel.limit_fields["z0_min_ohm"], "45 Ω")
        window._save(Path({str(saved)!r}))
        si = {{"channels": [{{"name": "CLK",
                              "series_parts": {{"R1": {{"resistance_ohm": 33.0, "from_value": "33R",
                                                       "confirmed": True}}}},
                              "reference_nets": {{"In1.Cu": [{{"net": "GND"}}]}},
                              "driver": {{"pin": "U1.1", "confirmed": True}},
                              "receivers": [{{"pin": "U2.1"}}],
                              "limits": {{"z0_min_ohm": 45.0}}}}]}}
        Session().write_project({str(reference)!r}, board_path=BOARD, si=si)
        def si_text(path):
            text = open(path, encoding="utf-8").read()
            return text[text.index("\\nsi:\\n"):]
        assert si_text({str(saved)!r}) == si_text({str(reference)!r}), si_text({str(saved)!r})
    ''')


def test_new_channel_follows_the_nets_list_and_answers_only_its_request():
    """The New channel button takes the net the Nets list chose (from its signal); two driver choices in a
    row: the channel is the second's, the first's proposal is not taken for it."""
    _run('''
        #HELP
        window.open_board(BOARD)
        app.processEvents()
        window.nets.select("CLK")
        app.processEvents()
        assert panel.new_button.isEnabled() and "CLK" in panel.new_label.text(), panel.new_label.text()
        panel.new_button.click()
        wait_idle()
        assert panel.draft() is not None and panel.draft().name == "CLK"
        panel.set_driver("U1.1")
        panel.set_driver("U2.1")                       # before the first answer
        wait_idle()
        assert panel.draft().driver.pin == "U2.1", panel.draft().driver
        assert panel.driver_box.currentData() == "U2.1"
    ''')


def test_an_edit_keeps_the_tabs_widgets():
    """An edit that changes no structure keeps every widget (the one the user moves to next is not
    rebuilt under them); the values shown follow the project."""
    _run('''
        #HELP
        window.open_project(RELAXED)
        app.processEvents()
        tick_r1, overshoot = panel.part_ticks["R1"], panel.limit_fields["overshoot_v"]
        edge = panel.simple_fields[("U1.1", "edge_10_90_s")]
        type_in(panel.part_values["R1"], "22")                       # the tick clears, in place
        assert panel.part_ticks["R1"] is tick_r1 and not tick_r1.isChecked()
        type_in(panel.limit_fields["undershoot_v"], "0.5")
        assert panel.limit_fields["overshoot_v"] is overshoot
        type_in(panel.simple_fields[("U1.1", "r_out_ohm")], "25")
        assert panel.simple_fields[("U1.1", "edge_10_90_s")] is edge
        assert window.project.si.channels[0].driver.simple.r_out_ohm == 25.0
        type_in(panel.limit_fields["delay_min_s"], "5 ns")           # refused: the field shows the held value
        assert panel.limit_fields["delay_min_s"].text() == ""
    ''')


def test_an_unsaved_project_holding_only_si_channels_asks_before_it_is_dropped():
    run_in_window('''
        from coppernicus.project import SiChannel

        asked = []

        def question(*_a, **_k):
            asked.append(1)
            return QtWidgets.QMessageBox.Discard

        QtWidgets.QMessageBox.question = staticmethod(question)
        window.project.rails.clear()
        window.project.marked_rails.clear()
        window.project.path = None
        window.dirty = True
        assert window.confirm_discard() and not asked          # nothing worth saving
        window.project.si.channels.append(SiChannel(name="LINE"))
        assert window.confirm_discard() and asked == [1]       # the channel is asked about
        QtWidgets.QMessageBox.question = staticmethod(
            lambda *_a, **_k: QtWidgets.QMessageBox.Cancel)
        assert window.confirm_discard() is False
        window.dirty = False
        assert window.confirm_discard()
    ''')


def test_setup_work_is_not_dropped_without_a_question():
    """Remove asks first (No keeps the channel); choosing another channel, or opening another board, while a
    new channel is not added asks before it is dropped."""
    _run('''
        #HELP
        from PySide6.QtWidgets import QMessageBox
        asked, answer = [], [QMessageBox.No]
        QMessageBox.question = staticmethod(lambda parent, title, text, *a, **k:
                                            asked.append(title) or answer[0])
        window.open_project(RELAXED)
        window.dirty = False
        app.processEvents()
        panel.refresh()
        panel.remove_channel()
        assert asked == ["Remove the channel"] and panel.channel_names() == ["CLK"]
        answer[0] = QMessageBox.Yes
        panel.remove_channel()
        assert panel.channel_names() == []
        # a new channel, not added: asked before it is dropped
        propose_clk()
        window.project.si.channels.append(panel.draft().__class__(name="OTHER"))
        panel.refresh(force=True)
        asked.clear()
        answer[0] = QMessageBox.No
        panel.choose_channel("OTHER")
        assert asked == ["New channel not added"] and panel.draft() is not None
        assert panel.channel_box.currentIndex() == -1             # the box shows the new channel again
        assert window.confirm_discard("opening another board") is False and panel.draft() is not None
        asked.clear()
        window.reload_action.trigger()                            # Reload board: asked too, nothing read
        assert asked == ["New channel not added"] and panel.draft() is not None
        answer[0] = QMessageBox.Discard
        assert window.confirm_discard("opening another board")
        answer[0] = QMessageBox.Yes
        panel.choose_channel("OTHER")
        assert panel.draft() is None and panel.current_channel() == "OTHER"
        asked.clear()
        assert window.reload_board() and not asked                # no new channel: not asked
        propose_clk()
        answer[0] = QMessageBox.Discard
        assert window.reload_board() and panel.draft() is None and asked == ["New channel not added"]
    ''')


# A project with a pair (CLK, CLK_N) and two crosstalk groups; FREE is used by none of them.
COUPLED = '''
        import dataclasses
        from coppernicus.project import SiAggressor, SiCrosstalk, SiPair
        window.open_project(RELAXED)
        app.processEvents()
        si = window.project.si
        clk = si.channels[0]
        window.project.si = dataclasses.replace(
            si, channels=[clk] + [dataclasses.replace(clk, name=n) for n in ("CLK_N", "AGG", "FREE")],
            pairs=[SiPair("PAIR", "CLK", "CLK_N")],
            crosstalk=[SiCrosstalk("G1", "PAIR", [SiAggressor("AGG", "rise")]), SiCrosstalk("G2", "AGG")])
        held = (window.project.si.pairs, window.project.si.crosstalk)
        window.dirty = False
        panel.refresh(force=True)
'''


def test_a_project_with_pairs_and_groups_proposes_and_edits_a_draft():
    """The one-channel copy that checks a proposal or a draft edit leaves the pairs and groups out; the
    project keeps them."""
    _run('''
        #HELP
        #COUPLED
        panel.set_driver("U2.1")
        wait_idle()
        assert panel.draft() is not None, panel.status.text()
        assert panel.draft().driver.pin == "U2.1"
        tick(panel.driver_tick)                                   # an edit of the draft
        assert panel.draft().driver.confirmed, panel.status.text()
        assert panel.add_to_project(), panel.status.text()
        assert (window.project.si.pairs, window.project.si.crosstalk) == held
    '''.replace("        #COUPLED\n", COUPLED))


def test_removing_a_channel_a_pair_or_group_uses_is_refused_naming_them():
    _run('''
        #HELP
        #COUPLED
        from PySide6.QtWidgets import QMessageBox
        asked = []
        QMessageBox.question = staticmethod(lambda parent, title, text, *a, **k:
                                            asked.append(title) or QMessageBox.Yes)
        for name, users in (("CLK", "pair PAIR"), ("CLK_N", "pair PAIR"),
                            ("AGG", "crosstalk group G1, crosstalk group G2")):
            panel.choose_channel(name)
            panel.remove_button.click()
            assert users in panel.status.text(), panel.status.text()
            assert name in panel.channel_names() and not asked and not window.dirty
        panel.choose_channel("FREE")
        panel.remove_button.click()
        assert asked and panel.channel_names() == ["CLK", "CLK_N", "AGG"], panel.status.text()
        assert (window.project.si.pairs, window.project.si.crosstalk) == held
    '''.replace("        #COUPLED\n", COUPLED))
