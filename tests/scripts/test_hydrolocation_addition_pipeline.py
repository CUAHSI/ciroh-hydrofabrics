"""Regression tests for the hydrolocation-addition pipeline (pipelines/hydrolocation_addition, HA-01, HA-04, HA-06, HA-08, HA-09, HA-10, HA-11)."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
PIPELINE = ROOT / "pipelines" / "hydrolocation_addition"
BASELINE = ROOT / "pipelines" / "water_management_subset"
REMOVED_STAGES = {"subset_inputs", "water_management"}
NEW_STAGES = {"harmonize_sources", "hydrolocation_addition", "hydrolocation_attributes", "hydrolocation_checks"}
# Stages whose input moved from the corrected reference to the hydrolocation_addition output (HA-04).
CORRECTED = "/reference/reference_hydrofabric_corrected.gpkg"
WITH_ADDITIONS = "/reference/reference_hydrofabric_hydrolocations.gpkg"
READS_ADDITIONS = {"refactor"}
# Stages replaced by pipeline-only POI copies (HA-08, HA-09); checked against the baseline
# separately. `classes`: the stage takes aggregate.poi_classes; `extra_outs`: outputs added to the
# baseline ones; `renamed_outs`: baseline outputs written under another name.
POI_STAGES = {
    "refactor": {"script": "R/refactor_pois.r", "wrapper": "bash/run-refactor-pois.sh",
                 "baseline_script": "R/refactor.r", "baseline_wrapper": "./bash/run-refactor.sh",
                 "classes": True, "extra_outs": []},
    "aggregate": {"script": "R/aggregate_pois.Rmd", "wrapper": "bash/run-aggregate-pois.sh",
                  "baseline_script": "R/aggregate.Rmd", "baseline_wrapper": "./bash/run-aggregate.sh",
                  "classes": True, "extra_outs": ["/aggregate/poi_report.csv"]},
    # reconcile_pois works from the poi_ids already in the network, so it needs no class list.
    "reconcile": {"script": "R/reconcile_pois.Rmd", "wrapper": "bash/run-reconcile-pois.sh",
                  "baseline_script": "R/reconcile.Rmd", "baseline_wrapper": "./bash/run-reconcile.sh",
                  "classes": False, "extra_outs": ["/ngen/nexus_poi_conflicts.csv"],
                  # hydrolocation_attributes (HA-10) writes the final ngen_hydrofabric_reconciled.gpkg
                  "renamed_outs": {"/ngen/ngen_hydrofabric_reconciled.gpkg": "/ngen/ngen_hydrofabric_reconciled_base.gpkg"}},
}
REFERENCE_WITH_ADDITIONS = "../../ngen-workflow/output/hydrolocation_addition/${domain.name}" + WITH_ADDITIONS


def load(path):
    return yaml.safe_load(path.read_text())


def test_params_match_baseline_settings():
    """Shared settings must equal the water_management_subset baseline so outputs are comparable;
    `aggregate` only adds `poi_classes` (HA-08)."""
    params = load(PIPELINE / "params.yaml")
    baseline = load(BASELINE / "params.yaml")
    for key in ("vpuid", "raster_prefix", "domain", "reference_corrections", "refactor",
                "water_management"):
        assert params[key] == baseline[key], key
    aggregate = dict(params["aggregate"])
    # POIs are opt-in: the default must reproduce the baseline network (HA-08 decision log).
    assert aggregate.pop("poi_classes") == ""
    assert aggregate == baseline["aggregate"]


def test_stages_are_baseline_copies_with_redirected_outputs():
    """Every baseline stage is copied with only the output root changed (and, for refactor, its
    reference input); removed stages are gone and new stages write under the domain output root.
    The POI stages are checked in test_poi_stages_extend_the_baseline_stages."""
    stages = load(PIPELINE / "dvc.yaml")["stages"]
    baseline = load(BASELINE / "dvc.yaml")["stages"]
    assert set(stages) == (set(baseline) - REMOVED_STAGES) | NEW_STAGES

    old_root = "output/water_management_subset/"
    new_root = "output/hydrolocation_addition/"
    for name, stage in stages.items():
        if name not in NEW_STAGES | set(POI_STAGES):
            text = yaml.safe_dump(baseline[name]).replace(old_root, new_root)
            if name in READS_ADDITIONS:
                text = text.replace(CORRECTED, WITH_ADDITIONS)
            assert stage == yaml.safe_load(text), name
        for path in stage.get("outs", []):
            assert path.startswith(f"../../ngen-workflow/{new_root}${{domain.name}}/"), path


def test_poi_stages_extend_the_baseline_stages():
    """refactor, aggregate (HA-08) and reconcile (HA-09) run pipeline-only copies: the baseline
    params (plus poi_classes where the stage takes it), the baseline outputs plus any reports,
    the new script and wrapper as deps, and the shared scripts left out."""
    stages = load(PIPELINE / "dvc.yaml")["stages"]
    baseline = load(BASELINE / "dvc.yaml")["stages"]
    redirect = ("output/water_management_subset/", "output/hydrolocation_addition/")
    for name, files in POI_STAGES.items():
        stage, base = stages[name], baseline[name]
        classes = {"aggregate.poi_classes"} if files["classes"] else set()
        assert set(stage.get("params", [])) == set(base.get("params", [])) | classes, name
        assert stage["cmd"].rstrip().endswith('"${aggregate.poi_classes}"') == files["classes"], name
        assert files["baseline_wrapper"] not in stage["cmd"], name
        assert f"../../ngen-workflow/{files['baseline_script']}" not in stage["deps"], name
        assert f"./{files['wrapper']}" in stage["cmd"], name
        for path in (files["script"], files["wrapper"]):
            assert f"../../ngen-workflow/{path}" in stage["deps"], (name, path)
            assert (ROOT / "ngen-workflow" / path).exists(), path
        expected_outs = [path.replace(*redirect) for path in base["outs"]]
        for old, new in files.get("renamed_outs", {}).items():
            expected_outs = [path.replace(old, new) for path in expected_outs]
        expected_outs += [f"../../ngen-workflow/output/hydrolocation_addition/${{domain.name}}{path}"
                          for path in files["extra_outs"]]
        assert stage["outs"] == expected_outs, name
        for path in stage["outs"]:
            assert path.replace("../../ngen-workflow", "/ngen-workflow") in stage["cmd"], path
    # aggregate_pois ranks POIs by the reference hydroseq, so it also reads the reference.
    assert REFERENCE_WITH_ADDITIONS in stages["aggregate"]["deps"]
    assert REFERENCE_WITH_ADDITIONS.replace("../../ngen-workflow", "/ngen-workflow") in stages["aggregate"]["cmd"]


def test_poi_wrappers_pass_classes_to_the_r_scripts():
    """The POSIX wrappers forward the 9th argument (poi_classes) to the pipeline-only R scripts."""
    refactor = (ROOT / "ngen-workflow" / POI_STAGES["refactor"]["wrapper"]).read_text()
    aggregate = (ROOT / "ngen-workflow" / POI_STAGES["aggregate"]["wrapper"]).read_text()
    assert "R/refactor_pois.r" in refactor and '--poi_classes "$9"' in refactor
    assert "R/aggregate_pois.Rmd" in aggregate and "poi_classes = '$9'" in aggregate
    for text in (refactor, aggregate):
        assert "[ $# -ne 9 ]" in text and "pipefail" not in text


def test_reconcile_wrapper_passes_the_conflicts_report():
    """The POSIX reconcile wrapper renders the pipeline-only copy and forwards the 6th argument
    (the shared-nexus report) to it (HA-09)."""
    text = (ROOT / "ngen-workflow" / POI_STAGES["reconcile"]["wrapper"]).read_text()
    assert "R/reconcile_pois.Rmd" in text and "nexus_poi_conflicts_file = '$6'" in text
    assert "[ $# -ne 6 ]" in text and "pipefail" not in text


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
    assert "additions_csv" not in params  # the stage always reads the harmonize_sources CSV (HA-06)
    assert 0 < params["id_offset"] <= 2**31 - 1


def test_harmonize_sources_feeds_hydrolocation_addition():
    """hydrolocation_addition reads the harmonizer's additions CSV, which runs on the corrected
    reference with the baseline water_management settings (HA-06)."""
    stages = load(PIPELINE / "dvc.yaml")["stages"]
    harmonize, addition = stages["harmonize_sources"], stages["hydrolocation_addition"]
    additions = [path for path in harmonize["outs"] if path.endswith("/harmonized/water_management_additions.csv")]
    assert len(additions) == 1
    assert additions[0] in addition["deps"]
    assert addition["cmd"].rstrip().endswith(additions[0].replace("../../ngen-workflow", "/ngen-workflow"))

    corrected = stages["reference_corrections"]["outs"][0]
    assert corrected in harmonize["deps"]
    for path in harmonize["outs"]:
        assert path.replace("../../ngen-workflow", "/ngen-workflow") in harmonize["cmd"]
    assert "/params/params.yaml" in harmonize["cmd"]
    # Same tracked settings as the baseline water_management stage, plus the VPU.
    baseline = load(BASELINE / "dvc.yaml")["stages"]["water_management"]
    assert set(harmonize["params"]) == set(baseline["params"]) | {"vpuid"}
    for script in ("harmonize_water_management.py", "water_management.py", "hydrolocation_additions_schema.py"):
        assert f"../../ngen-workflow/Python/{script}" in harmonize["deps"]
    for path in harmonize["deps"]:
        if "${" not in path:
            assert (PIPELINE / path).exists(), path


def test_hydrolocation_attributes_writes_the_final_gpkg():
    """hydrolocation_attributes (HA-10) reads reconcile's base output, the reference with additions
    (classes and the additions report) and the harmonizer attribute tables, and writes the final
    gpkg under the baseline reconcile output name."""
    stages = load(PIPELINE / "dvc.yaml")["stages"]
    baseline = load(BASELINE / "dvc.yaml")["stages"]
    stage = stages["hydrolocation_attributes"]
    final = [path.replace("output/water_management_subset/", "output/hydrolocation_addition/")
             for path in baseline["reconcile"]["outs"]]
    assert stage["outs"] == final
    base = [path for path in stages["reconcile"]["outs"] if path.endswith("_reconciled_base.gpkg")]
    attributes = [path for path in stages["harmonize_sources"]["outs"]
                  if path.endswith("/harmonized/water_management_attributes.gpkg")]
    assert len(base) == 1 and len(attributes) == 1
    inputs = [base[0], REFERENCE_WITH_ADDITIONS, attributes[0]]
    for path in inputs + final:
        assert path.replace("../../ngen-workflow", "/ngen-workflow") in stage["cmd"], path
    for path in inputs:
        assert path in stage["deps"], path
    for path in ("bash/run-hydrolocation-attributes.sh", "Python/hydrolocation_attributes.py",
                 "Python/water_management.py"):
        assert f"../../ngen-workflow/{path}" in stage["deps"], path
        assert (ROOT / "ngen-workflow" / path).exists(), path
    wrapper = (ROOT / "ngen-workflow" / "bash/run-hydrolocation-attributes.sh").read_text()
    assert "Python/hydrolocation_attributes.py" in wrapper and "pipefail" not in wrapper


def test_hydrolocation_checks_read_the_final_outputs_and_report():
    """hydrolocation_checks (HA-11) checks the final gpkg against the reference with additions, the refactored
    reference and the POI reports, with the same poi_classes as refactor/aggregate; the baseline
    gpkg is a param only (another pipeline's output, informational counts)."""
    stages = load(PIPELINE / "dvc.yaml")["stages"]
    params = load(PIPELINE / "params.yaml")
    stage = stages["hydrolocation_checks"]
    final = stages["hydrolocation_attributes"]["outs"]
    reports = [path for name in ("aggregate", "reconcile") for path in stages[name]["outs"]
               if path.endswith(".csv")]
    inputs = [REFERENCE_WITH_ADDITIONS, *stages["refactor"]["outs"], *final, *reports]
    assert len(inputs) == 5
    for path in inputs:
        assert path in stage["deps"], path
        assert path.replace("../../ngen-workflow", "/ngen-workflow") in stage["cmd"], path
    assert stage["outs"] == ["../../ngen-workflow/output/hydrolocation_addition/${domain.name}/checks/hydrolocation_checks.csv"]
    assert stage["outs"][0].replace("../../ngen-workflow", "/ngen-workflow") in stage["cmd"]
    assert set(stage["params"]) == {"aggregate.poi_classes", "hydrolocation_checks.baseline_gpkg"}
    assert '"${aggregate.poi_classes}"' in stage["cmd"] and '--baseline "${hydrolocation_checks.baseline_gpkg}"' in stage["cmd"]
    assert not any("water_management_subset" in path for path in stage["deps"])
    # the committed baseline is the water_management_subset output for the same domain
    baseline = load(BASELINE / "dvc.yaml")["stages"]["reconcile"]["outs"][0]
    assert baseline.replace("${domain.name}", params["domain"]["name"]).endswith(params["hydrolocation_checks"]["baseline_gpkg"])
    for path in ("bash/run-check-hydrolocations.sh", "Python/check_hydrolocations.py"):
        assert f"../../ngen-workflow/{path}" in stage["deps"], path
        assert (ROOT / "ngen-workflow" / path).exists(), path
    wrapper = (ROOT / "ngen-workflow" / "bash/run-check-hydrolocations.sh").read_text()
    assert "Python/check_hydrolocations.py" in wrapper and "pipefail" not in wrapper
