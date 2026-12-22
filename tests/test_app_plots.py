"""The app's plots follow its theme on screen; the files written to disk (the CLI's --out, the
app's Export CSV and PNG) stay light: the theme is applied inside theme.plotting() only, and
matplotlib's own settings are untouched outside it."""

import pytest

pytest.importorskip("PySide6")

from test_app_window import run_in_window  # noqa: E402

from coppernicus.app import theme  # noqa: E402


@pytest.mark.parametrize("name", theme.THEMES)
def test_the_plot_settings_are_the_themes_and_the_series_read_on_its_panel(name):
    from test_app_theme import contrast
    rc = theme.mpl_rc(name)
    t = theme.tokens(name)
    assert rc["axes.facecolor"] == t["panel"] and rc["text.color"] == t["fg"]
    series = rc["axes.prop_cycle"].by_key()["color"]
    assert series == [t[f"series-{i}"] for i in range(1, 5)]
    # Series 1 (the current result, the first curve) reads at 3:1 (WCAG's graphics minimum);
    # the others at 2:1 at least: in light, orange and aqua sit below 3:1, as the palette's
    # validation found, so the plots label those curves directly.
    assert contrast(series[0], t["panel"]) >= 3.0, series[0]
    assert all(contrast(c, t["panel"]) >= 2.0 for c in series), series


def test_plotting_leaves_matplotlibs_own_settings_as_they_were():
    import matplotlib
    before = dict(matplotlib.rcParams)
    with theme.plotting():
        assert matplotlib.rcParams["axes.facecolor"] == theme.color("panel")
    assert dict(matplotlib.rcParams) == before


def test_a_png_written_while_the_app_redraws_stays_light(tmp_path):
    """0.6.1 follow-up M9: matplotlib's settings are the whole process's. A PNG a run writes in its thread
    while the app draws in its dark theme is the file written with nothing else running, byte for byte."""
    import threading

    from coppernicus import signal_integrity as SI
    waves = [SI.SiCornerWaves("typ", 1e-11, [0.0, 1e-9, 2e-9], {"U2.1": [0.0, 1.0, 0.9]})]
    alone = SI.write_wave_png(waves, {}, tmp_path / "alone.png").read_bytes()
    started = threading.Event()

    def write():
        started.set()
        SI.write_wave_png(waves, {}, tmp_path / "during.png")
    thread = threading.Thread(target=write)
    with theme.plotting():
        thread.start()
        assert started.wait(10)
        thread.join(1.0)                       # the writer waits: it would have drawn in the theme's colours
        assert thread.is_alive() and not (tmp_path / "during.png").exists()
    thread.join(30)
    assert (tmp_path / "during.png").read_bytes() == alone


def test_every_function_that_writes_a_figure_holds_the_figure_lock():
    """A new writer (a function that calls savefig) must hold it too."""
    import ast
    from pathlib import Path

    import coppernicus
    found = 0
    for path in Path(coppernicus.__file__).parent.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "savefig(" not in text:
            continue
        for fn in ast.walk(ast.parse(text)):
            if isinstance(fn, ast.FunctionDef) and any(
                    isinstance(n, ast.Attribute) and n.attr == "savefig" for n in ast.walk(fn)):
                found += 1
                held = [getattr(d, "id", None) for d in fn.decorator_list]
                assert held == ["writes_figure"], (path, fn.name)
    assert found >= 7


def test_a_worker_s_series_of_files_lets_the_window_draw_between_two(monkeypatch):
    """A worker that writes one file after the other must not hold the window until the last: the lock is
    free for a moment after each."""
    import threading
    import time

    from coppernicus import figure_lock
    started, waited = threading.Event(), []

    @figure_lock.writes_figure
    def write():
        started.set()
        time.sleep(0.05)
    worker = threading.Thread(target=lambda: [write() for _ in range(10)])
    worker.start()
    started.wait()
    t0 = time.perf_counter()
    with theme.plotting():
        waited.append(time.perf_counter() - t0)
        assert worker.is_alive()
    worker.join()
    assert waited[0] < 0.4                               # all ten take 0.5 s


def test_the_loss_chart_and_the_empty_plots_follow_a_switch():
    run_in_window('''
        from matplotlib.colors import to_hex
        from coppernicus.app import theme
        figs = [window.losses.figure, window.ac_panel.figure]
        figs += [f for f, _c in window.noise_panel.canvases.values()]
        for fig in figs:
            assert to_hex(fig.get_facecolor()) == theme.color("panel"), fig
        window.toggle_theme()
        for fig in figs:
            assert to_hex(fig.get_facecolor()) == theme.color("panel"), fig
        text = window.ac_panel.figure.axes[0].texts[0]
        assert to_hex(text.get_color()) == theme.color("muted")
    ''')
