"""Regression tests for the hydrolocation-addition pipeline (pipelines/hydrolocation_addition, HA-01, HA-04)."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
PIPELINE = ROOT / "pipelines" / "hydrolocation_addition"
BASELINE = ROOT / "pipelines" / "water_management_subset"
REMOVED_STAGES = {"subset_inputs", "water_management"}
NEW_STAGES = {"hydrolocation_addition"}
# Stages whose input moved from the corrected reference to the hydrolocation_addition output (HA-04).
CORRECTED = "/reference/reference_hydrofabric_corrected.gpkg"
WITH_ADDITIONS = "/reference/reference_hydrofabric_hydrolocations.gpkg"
READS_ADDITIONS = {"refactor"}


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
    """Every baseline stage is copied with only the output root changed (and, for refactor, its
    reference input); removed stages are gone and new stages write under the domain output root."""
    stages = load(PIPELINE / "dvc.yaml")["stages"]
    baseline = load(BASELINE / "dvc.yaml")["stages"]
    assert set(stages) == (set(baseline) - REMOVED_STAGES) | NEW_STAGES

    old_root = "output/water_management_subset/"
    new_root = "output/hydrolocation_addition/"
    for name, stage in stages.items():
        if name not in NEW_STAGES:
            text = yaml.safe_dump(baseline[name]).replace(old_root, new_root)
            if name in READS_ADDITIONS:
                text = text.replace(CORRECTED, WITH_ADDITIONS)
            assert stage == yaml.safe_load(text), name
        for path in stage.get("outs", []):
            assert path.startswith(f"../../ngen-workflow/{new_root}${{domain.name}}/"), path


def test_refactor_reads_the_hydrolocation_addition_output():
    """The additions must enter the reference before refactor (spec section 3.1)."""
    stages = load(PIPELINE / "dvc.yaml")["stages"]
    added = stages["hydrolocation_addition"]["outs"]
    assert len(added) == 1 and added[0].endswith(WITH_ADDITIONS)
    assert added[0] in stages["refactor"]["deps"]
    assert added[0].replace("../../ngen-workflow", "/ngen-workflow") in stages["refactor"]["cmd"]


def test_hydrolocation_addition_params_are_declared():
    """Every hydrolocation_addition setting is in params.yaml and tracked by the stage."""
    params = load(PIPELINE / "params.yaml")["hydrolocation_addition"]
    stage = load(PIPELINE / "dvc.yaml")["stages"]["hydrolocation_addition"]
    assert set(stage["params"]) == {f"hydrolocation_addition.{key}" for key in params}
    assert (ROOT / "ngen-workflow" / params["additions_csv"]).exists()
    assert 0 < params["id_offset"] <= 2**31 - 1
