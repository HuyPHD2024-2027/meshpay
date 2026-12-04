"""Artifact layout and PNG-only output regression checks."""
from pathlib import Path
import hashlib
import json
import sys

from experiments.paths import ROOT, FIGURES_ROOT


def test_publication_assets_are_under_results_and_preserve_hashes():
    manifest = json.loads((ROOT / "experiments/studies/publications.json").read_text())
    for publication in manifest["publications"].values():
        for asset in publication["assets"]:
            path = ROOT / asset["canonical"]
            assert path.is_relative_to(ROOT / "results")
            assert path.is_file(), path
            assert hashlib.sha256(path.read_bytes()).hexdigest() == asset["sha256"]
            if path.is_relative_to(FIGURES_ROOT):
                assert path.suffix.lower() == ".png", path


def test_no_legacy_image_formats_in_active_curated_assets():
    for path in FIGURES_ROOT.rglob("*"):
        if path.is_file():
            assert path.suffix.lower() not in {".pdf", ".jpg", ".jpeg"}, path


def test_pending_radio_panels_export_png_only(tmp_path, monkeypatch):
    from analysis.reporting import radio
    out = tmp_path / "figures"
    monkeypatch.setattr(sys, "argv", ["radio", "--pending", "--output", str(out)])
    radio.main()
    assert {p.stem for p in out.glob("*.png")} == set(radio.NAMES)
    assert not list(out.glob("*.pdf"))
    assert json.loads((out / "status.json").read_text())["status"] == "PENDING_ROOT_EXECUTION"
