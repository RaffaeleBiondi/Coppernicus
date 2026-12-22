"""Missing solder-mask εr in the cut note; the board's stamp is taken before the read."""
import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def test_mask_note_without_epsilon_does_not_raise():
    from coppernicus.app.si_channel import mask_note
    out = mask_note([{"layer": "F.Mask", "thickness_mm": 0.02, "epsilon_r": None},
                     {"layer": "B.Mask", "thickness_mm": 0.02, "epsilon_r": 3.8}])
    assert "F.Mask 0.02 mm, εr not given" in out
    assert "B.Mask 0.02 mm, εr 3.8" in out


def test_controller_passes_the_stamp_to_adopt_board():
    from coppernicus.app.si_controller import SiController
    seen, asked = {}, []
    adopt = lambda b, mtime_ns=None: seen.update(b=b, m=mtime_ns)  # noqa: E731
    fake = SimpleNamespace(session=SimpleNamespace(adopt_board=adopt),
                           generation=0, worker=None, _marked=set(), _results={}, setup_changed=lambda: None,
                           project_opened=lambda: None,
                           file_missing=SimpleNamespace(emit=lambda job, lines: asked.append((job, lines))))
    SiController.board_changed(fake, "BOARD", mtime_ns=123)
    assert seen == {"b": "BOARD", "m": 123}
    assert asked == [("", None)]                    # a question about a missing model file is withdrawn


def test_open_board_stats_before_reading(tmp_path, monkeypatch):
    from coppernicus.app import main_window as mw
    order = []
    f = tmp_path / "b.kicad_pcb"
    f.write_text("x")
    real = mw.Path.stat

    def stat(self, *a, **k):
        if self.name == "b.kicad_pcb":
            order.append("stat")
        return real(self, *a, **k)

    def fake_open(path):
        order.append("open")
        raise mw.EngineError("stop")

    monkeypatch.setattr(mw.Path, "stat", stat)
    monkeypatch.setattr(mw.Board, "open", staticmethod(fake_open))
    monkeypatch.setattr(mw.QMessageBox, "critical", staticmethod(lambda *a, **k: None))
    bar = SimpleNamespace(showMessage=lambda *_: None)
    fake = SimpleNamespace(statusBar=lambda: bar, repaint=lambda: None)
    assert mw.MainWindow.open_board(fake, str(f)) is False
    assert order.count("open") == 1 and order.index("stat") < order.index("open")
