"""Regression tests for the hydrolocation-addition pipeline scaffold (pipelines/hydrolocation_addition, HA-01)."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
PIPELINE = ROOT / "pipelines" / "hydrolocation_addition"
BASELINE = ROOT / "pipelines" / "water_management_subset"
REMOVED_STAGES = {"subset_inputs", "water_management"}


def load(path):
    return yaml.safe_load(path.read_text())


def test_params_match_baseline_settings():
    """Shared settings must equal the water_management_subset baseline so outputs are comparable."""
    params = load(PIPELINE / "params.yaml")
    baseline = load(BASELINE / "params.yaml")
    for key in ("vpuid", "raster_prefix", "domain", "reference_corrections", "refactor", "aggregate"):
        assert params[key] == baseline[key], key
    assert "water_management" not in params


def test_stages_are_baseline_copies_with_redirected_outputs():
    """Every stage is the baseline stage with only the output root changed; removed stages are gone."""
    stages = load(PIPELINE / "dvc.yaml")["stages"]
    baseline = load(BASELINE / "dvc.yaml")["stages"]
    assert set(stages) == set(baseline) - REMOVED_STAGES

    old_root = "output/water_management_subset/"
    new_root = "output/hydrolocation_addition/"
    for name, stage in stages.items():
        expected = yaml.safe_load(yaml.safe_dump(baseline[name]).replace(old_root, new_root))
        assert stage == expected, name
        for path in stage.get("outs", []):
            assert path.startswith(f"../../ngen-workflow/{new_root}${{domain.name}}/"), path
