"""Tests for the hydrolocation_checks stage script (HA-11, check_hydrolocations.py, spec section 3.5)."""

import importlib.util
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pyogrio
import pytest
from shapely.geometry import Point

ROOT = Path(__file__).resolve().parents[2]
PYTHON_DIR = ROOT / "ngen-workflow" / "Python"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, PYTHON_DIR / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


val = _load("check_hydrolocations")

CRS = "EPSG:5070"


def write(df, path, layer):
    pyogrio.write_dataframe(df, path, layer=layer, driver="GPKG", append=path.exists())


def points(data):
    return gpd.GeoDataFrame(data, geometry=[Point(i, i) for i in range(len(next(iter(data.values()))))], crs=CRS)


def write_final(path, hydrolocations, classes, n_divides=3):
    """A final gpkg: wb-1..3 drain to nex-1..3, plus hydrolocations and their classes."""
    write(pd.DataFrame({"id": ["wb-1", "wb-2", "wb-3"], "toid": ["nex-1", "nex-2", "nex-3"]}), path, "flowpaths")
    write(pd.DataFrame({"id": ["nex-1", "nex-2", "nex-3"]}), path, "nexus")
    write(pd.DataFrame({"divide_id": [f"cat-{i}" for i in range(n_divides)]}), path, "divides")
    write(points(hydrolocations), path, "hydrolocations")
    write(pd.DataFrame({"hl_reference": list(classes), "hl_class": list(classes.values())}), path,
          "hydrolocation_classes")


CLASSES = {"dam-1": "dam", "gage-2": "gage", "div-a": "diversion"}
FINAL_HL = {"hl_reference": ["dam-1", "gage-2", "div-a"], "id": ["wb-1", "wb-2", "wb-3"],
            "nex_id": ["nex-1", "nex-2", None]}


@pytest.fixture
def inputs(tmp_path):
    """Reference with an added diversion and an off-network bridge, a refactored reference, a
    valid final gpkg (dam and gage on their outlet nexus, diversion carried without one), POI
    reports and a baseline with the same counts."""
    reference = tmp_path / "reference_hydrofabric_hydrolocations.gpkg"
    write(pd.DataFrame({"id": [10.0, 20.0, 30.0]}), reference, "flowpaths")
    write(points({"hl_reference": ["dam-1", "gage-2", "div-a", "bridge-x"],
                  "flowpath_id": [10.0, 20.0, 30.0, 99.0],
                  "hl_class": ["dam", "gage", "diversion", "bridge"]}), reference, "hydrolocations")
    write(pd.DataFrame({"hl_reference": ["div-a", "resops-1"], "status": ["added", "duplicate"]}),
          reference, "hydrolocation_additions_report")

    refactored = tmp_path / "reference_hydrofabric_refactored.gpkg"
    write(points({"hl_reference": ["dam-1", "gage-2", "div-a"]}), refactored, "hydrolocations")

    final = tmp_path / "ngen_hydrofabric_reconciled.gpkg"
    write_final(final, FINAL_HL, CLASSES)

    poi_report = tmp_path / "poi_report.csv"
    pd.DataFrame({"hl_reference": ["dam-1", "gage-2"], "status": ["poi", "poi"]}).to_csv(poi_report, index=False)
    conflicts = tmp_path / "nexus_poi_conflicts.csv"
    pd.DataFrame(columns=["nex_id", "poi_id", "id", "hydroseq", "kept_poi_id", "status"]).to_csv(conflicts, index=False)

    baseline = tmp_path / "baseline.gpkg"
    write_final(baseline, FINAL_HL, CLASSES)
    return {"reference": reference, "refactored": refactored, "final": final, "poi_report": poi_report,
            "conflicts": conflicts, "out": tmp_path / "hydrolocation_checks" / "hydrolocation_checks.csv", "baseline": baseline}


def run(inputs, classes="dam,gage", baseline=True):
    args = [str(inputs[key]) for key in ("reference", "refactored", "final", "poi_report", "conflicts", "out")]
    args.append(classes)
    if baseline:
        args += ["--baseline", str(inputs["baseline"])]
    code = val.main(args)
    return code, pd.read_csv(inputs["out"], dtype=str, keep_default_na=False)


def statuses(report, check):
    return report.loc[report["check"] == check, "status"].tolist()


def failing(report):
    """(check, item) of the failing items; each failing check also has a failing summary row."""
    fails = report[report["status"] == "fail"]
    items = fails[fails["item"] != ""]
    assert set(fails.loc[fails["item"] == "", "check"]) == set(items["check"])
    return set(zip(items["check"], items["item"]))


def test_valid_outputs_pass(inputs):
    code, report = run(inputs)
    assert code == 0
    assert list(report.columns) == ["check", "status", "item", "detail"]
    for check in ("added_in_refactored", "added_in_final", "poi_nexus", "no_lost_hydrolocations"):
        assert statuses(report, check) == ["pass"], check
    assert "2/2" in report.loc[report["check"] == "poi_nexus", "detail"].iloc[0]
    # bridge-x is on a flowpath outside the reference network: listed, not lost
    assert report.loc[report["check"] == "outside_domain", "item"].tolist() == ["bridge-x"]
    assert "3/3" in report.loc[report["check"] == "no_lost_hydrolocations", "detail"].iloc[0]
    counts = report[report["check"] == "counts"]
    assert counts["status"].tolist() == ["info", "info"]
    assert counts["detail"].tolist() == ["3 (baseline 3, +0)", "3 (baseline 3, +0)"]


def test_missing_added_hydrolocation_fails_but_writes_the_report(inputs):
    keep = {key: value[:2] for key, value in FINAL_HL.items()}
    write_final(inputs["final"].with_name("other.gpkg"), keep, CLASSES)
    inputs["final"] = inputs["final"].with_name("other.gpkg")
    code, report = run(inputs)
    assert code == 1
    assert failing(report) == {("added_in_final", "div-a"), ("no_lost_hydrolocations", "div-a")}
    assert statuses(report, "added_in_refactored") == ["pass"]


def test_added_missing_from_the_refactored_reference_fails(inputs):
    write(points({"hl_reference": ["dam-1", "gage-2"]}), inputs["refactored"].with_name("r2.gpkg"), "hydrolocations")
    inputs["refactored"] = inputs["refactored"].with_name("r2.gpkg")
    code, report = run(inputs)
    assert code == 1 and failing(report) == {("added_in_refactored", "div-a")}


@pytest.mark.parametrize("nex_id, reason", [
    (None, "no nex_id"),
    ("nex-1", "not the outlet of wb-2"),
])
def test_poi_without_its_outlet_nexus_fails(inputs, nex_id, reason):
    hl = {**FINAL_HL, "nex_id": ["nex-1", nex_id, None]}
    path = inputs["final"].with_name("bad.gpkg")
    write_final(path, hl, CLASSES)
    inputs["final"] = path
    code, report = run(inputs)
    assert code == 1 and failing(report) == {("poi_nexus", "gage-2")}
    assert reason in report.loc[(report["status"] == "fail") & (report["item"] != ""), "detail"].iloc[0]


def test_nexus_missing_from_the_nexus_layer_fails(inputs):
    path = inputs["final"].with_name("nonexus.gpkg")
    write(pd.DataFrame({"id": ["wb-1", "wb-2", "wb-3"], "toid": ["nex-1", "nex-9", "nex-3"]}), path, "flowpaths")
    write(pd.DataFrame({"id": ["nex-1", "nex-3"]}), path, "nexus")
    write(points({**FINAL_HL, "nex_id": ["nex-1", "nex-9", None]}), path, "hydrolocations")
    write(pd.DataFrame({"hl_reference": list(CLASSES), "hl_class": list(CLASSES.values())}), path, "hydrolocation_classes")
    inputs["final"] = path
    code, report = run(inputs, baseline=False)
    assert code == 1 and failing(report) == {("poi_nexus", "gage-2")}
    assert "not in nexus" in report.loc[(report["status"] == "fail") & (report["item"] != ""), "detail"].iloc[0]


def test_shadowed_pois_are_listed_not_failed(inputs):
    hl = {**FINAL_HL, "nex_id": ["nex-1", None, None]}
    path = inputs["final"].with_name("shadow.gpkg")
    write_final(path, hl, CLASSES)
    inputs["final"] = path
    pd.DataFrame({"hl_reference": ["dam-1", "gage-2"], "status": ["poi", "shadowed"]}).to_csv(inputs["poi_report"], index=False)
    code, report = run(inputs)
    assert code == 0
    assert report.loc[report["check"] == "poi_shadowed", "item"].tolist() == ["gage-2"]
    assert "1/1" in report.loc[report["check"] == "poi_nexus", "detail"].iloc[0]


def test_lost_pois_fail_with_the_poi_report_status(inputs):
    hl = {**FINAL_HL, "nex_id": ["nex-1", None, None]}
    path = inputs["final"].with_name("lost.gpkg")
    write_final(path, hl, CLASSES)
    inputs["final"] = path
    pd.DataFrame({"hl_reference": ["dam-1", "gage-2"], "status": ["poi", "lost"]}).to_csv(inputs["poi_report"], index=False)
    code, report = run(inputs)
    assert code == 1 and "lost in aggregate" in report.loc[(report["status"] == "fail") & (report["item"] != ""), "detail"].iloc[0]


def test_non_poi_nex_id_must_be_the_flowpath_outlet(inputs):
    hl = {**FINAL_HL, "nex_id": ["nex-1", "nex-2", "nex-1"]}  # diversion on wb-3 claims nex-1
    path = inputs["final"].with_name("div.gpkg")
    write_final(path, hl, CLASSES)
    inputs["final"] = path
    code, report = run(inputs)
    assert code == 1 and failing(report) == {("poi_nexus", "div-a")}


def test_only_poi_classes_need_a_nexus(inputs):
    # Without POI classes nothing needs a nexus; with diversion selected, div-a must have one.
    code, report = run(inputs, classes="")
    assert code == 0 and "0/0" in report.loc[report["check"] == "poi_nexus", "detail"].iloc[0]
    code, report = run(inputs, classes="dam, gage ,diversion")
    assert code == 1 and failing(report) == {("poi_nexus", "div-a")}


def test_shared_nexuses_are_listed(inputs):
    pd.DataFrame({"nex_id": ["nex-1", "nex-1"], "poi_id": ["1", "2"], "id": ["wb-1", "wb-9"],
                  "hydroseq": ["1", "2"], "kept_poi_id": ["1", "1"], "status": ["kept", "not_on_nexus"]}
                 ).to_csv(inputs["conflicts"], index=False)
    code, report = run(inputs)
    shared = report[report["check"] == "shared_nexus"]
    assert code == 0 and shared["status"].tolist() == ["info", "info"]
    assert shared["item"].tolist() == ["nex-1", "nex-1"]
    assert "not_on_nexus" in shared["detail"].iloc[1]


def test_counts_skip_without_a_baseline(inputs):
    code, report = run(inputs, baseline=False)
    assert code == 0 and statuses(report, "counts") == ["skip"]
    inputs["baseline"] = inputs["baseline"].with_name("missing.gpkg")
    code, report = run(inputs)
    assert code == 0 and statuses(report, "counts") == ["skip"]


def test_count_differences_warn_only_without_pois(inputs):
    write_final(inputs["baseline"].with_name("small.gpkg"), FINAL_HL, CLASSES, n_divides=2)
    inputs["baseline"] = inputs["baseline"].with_name("small.gpkg")
    code, report = run(inputs, classes="")
    assert code == 0  # informational: never fails the stage
    assert statuses(report, "counts") == ["warn", "info"]
    assert report.loc[report["check"] == "counts", "detail"].iloc[0] == "3 (baseline 2, +1)"
    code, report = run(inputs)
    assert statuses(report, "counts") == ["info", "info"]


def test_no_additions_report_skips_check_1(inputs):
    reference = inputs["reference"].with_name("noreport.gpkg")
    write(pd.DataFrame({"id": [10.0, 20.0, 30.0]}), reference, "flowpaths")
    write(points({"hl_reference": ["dam-1", "gage-2", "div-a"], "flowpath_id": [10.0, 20.0, 30.0],
                  "hl_class": ["dam", "gage", "diversion"]}), reference, "hydrolocations")
    inputs["reference"] = reference
    code, report = run(inputs)
    assert code == 0
    assert statuses(report, "added_in_refactored") == ["skip"] and statuses(report, "added_in_final") == ["skip"]
