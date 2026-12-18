"""Only in-process diagnostics: no editor, IPC, or Wallpaper Engine calls."""

from pathlib import Path

from wallpaper_engine.source_diagnostics import source_snapshot, source_status


def test_source_snapshot_unchanged(tmp_path: Path) -> None:
    (tmp_path / "wallpaper_engine").mkdir()
    (tmp_path / "server.py").write_text("pass\n", encoding="utf-8")
    before = source_snapshot(tmp_path / "server.py")
    report = source_status(tmp_path / "server.py", before)
    assert report["changedSinceStartup"] is False
    assert report["changedFiles"] == []
    assert report["recoveryAction"] is None


def test_source_drift_detects_change_and_new_module(tmp_path: Path) -> None:
    package = tmp_path / "wallpaper_engine"
    package.mkdir()
    server = tmp_path / "server.py"
    server.write_text("pass\n", encoding="utf-8")
    before = source_snapshot(server)
    server.write_text("print('changed')\n", encoding="utf-8")
    (package / "added.py").write_text("VALUE = 1\n", encoding="utf-8")
    report = source_status(server, before)
    assert report["changedSinceStartup"] is True
    assert report["changedFiles"] == ["server.py", "wallpaper_engine/added.py"]
    assert "reload" in report["recoveryAction"]


def test_source_drift_detects_removed_module(tmp_path: Path) -> None:
    package = tmp_path / "wallpaper_engine"
    package.mkdir()
    module = package / "gone.py"
    module.write_text("VALUE = 1\n", encoding="utf-8")
    server = tmp_path / "server.py"
    server.write_text("pass\n", encoding="utf-8")
    before = source_snapshot(server)
    module.unlink()
    assert source_status(server, before)["changedFiles"] == ["wallpaper_engine/gone.py"]
