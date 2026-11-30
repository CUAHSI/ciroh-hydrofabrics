"""Tests for the water-management harmonizer (HA-06, harmonize_water_management.py)."""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pyogrio
import pytest
from shapely.geometry import LineString, Point, box

ROOT = Path(__file__).resolve().parents[2]
NGEN_WORKFLOW = ROOT / "ngen-workflow"
PYTHON_DIR = NGEN_WORKFLOW / "Python"
sys.path.insert(0, str(PYTHON_DIR))  # the script imports water_management and the schema


def _load(name):
    spec = importlib.util.spec_from_file_location(name, PYTHON_DIR / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


hw = _load("harmonize_water_management")
ha = _load("hydrolocation_addition")
schema = _load("hydrolocation_additions_schema")

SCRIPT = PYTHON_DIR / "harmonize_water_management.py"
WRAPPER = NGEN_WORKFLOW / "bash" / "run-harmonize-sources.sh"
PARAMS = ROOT / "pipelines" / "hydrolocation_addition" / "params.yaml"
CFG = hw.wm.load_config(PARAMS)
CRS = "EPSG:5070"


@pytest.fixture
def inputs(tmp_path):
    """A 3-flowpath reference whose divides cover x -10..50, y -10..30, and sources with one
    diversion and one reservoir inside the divides and one of each outside.

    Flowpath 101 (Green River, order 3) runs along y=0; 102 -> 103 are LakePond reaches of the
    Blue River along y=20.
    """
    reference = tmp_path / "reference.gpkg"
    usgs = tmp_path / "usgs.gpkg"
    data = tmp_path / "data"
    for folder in ("feature_sources/wade_data/Utah", "feature_sources/diversions", "feature_sources/reservoirs"):
        (data / folder).mkdir(parents=True)

    flow = gpd.GeoDataFrame(
        {"id": [101, 102, 103], "toid": [0, 103, 0], "streamorde": [3, 2, 2], "totdasqkm": [10.0, 5.0, 6.0]},
        geometry=[LineString([(0, 0), (40, 0)]), LineString([(0, 20), (20, 20)]), LineString([(20, 20), (40, 20)])],
        crs=CRS,
    )
    hw.wm.write_layer(flow, reference, "flowpaths")
    divides = gpd.GeoDataFrame({"divide_id": [1, 2]}, geometry=[box(-10, -10, 50, 10), box(-10, 10, 50, 30)], crs=CRS)
    hw.wm.write_layer(divides, reference, "divides")
    hw.wm.write_layer(pd.DataFrame({
        "comid": [101, 102, 103],
        "gnis_id": [1, 2, 2],
        "gnis_name": ["Green River", "Blue River", "Blue River"],
        "wbareatype": ["StreamRiver", "LakePond", "LakePond"],
    }), usgs, "reference_flowline")

    # Inside: diversion at (10, 0), reservoir at (5, 20). Outside: both at (5000, 5000).
    lonlat = gpd.GeoSeries([Point(10, 0), Point(5, 20), Point(5000, 5000)], crs=CRS).to_crs("EPSG:4326")
    pd.DataFrame({
        "ID": [1, 2], "WadeID": ["d100", "d200"], "State": ["UT", "UT"],
        "Y": [lonlat[0].y, lonlat[2].y], "X": [lonlat[0].x, lonlat[2].x],
        "SOURCE_NATIVE_ID": ["pod1", "pod2"],
    }).to_csv(data / "feature_sources/diversions/diversion_points_lopez.csv", index=False)
    pd.DataFrame({
        "SiteUUID": ["u1", "u2"], "SiteNativeID": ["d100", "d200"], "SiteName": ["Green ditch", "Far ditch"],
    }).to_csv(data / "feature_sources/wade_data/Utah/sites.csv", index=False)
    pd.DataFrame({
        "SiteUUID": ["u1", "u2"], "WaterSourceUUID": ["w1", "w1"], "BeneficialUseCategory": ["Irrigation", "Irrigation"],
    }).to_csv(data / "feature_sources/wade_data/Utah/waterallocations.csv", index=False)
    pd.DataFrame({
        "WaterSourceUUID": ["w1"], "WaterSourceName": ["Green River"],
    }).to_csv(data / "feature_sources/wade_data/Utah/watersources.csv", index=False)
    pd.DataFrame({
        "DAM_ID": [7, 8], "DAM_NAME": ["Blue Dam", "Far Dam"], "NID_ID": ["UT001", "UT002"],
        "LONGITUDE": [lonlat[1].x, lonlat[2].x], "LATITUDE": [lonlat[1].y, lonlat[2].y],
    }).to_csv(data / "feature_sources/reservoirs/updated_reservoir_attributes.csv", index=False)
    pd.DataFrame({
        "GRAND_ID": [7, 8], "RIVER": ["Blue River", "Far River"], "CAP_MCM": [1.0, 2.0],
        "DAM_HGT_M": [10.0, 20.0], "AREA_SKM": [1.0, 2.0], "MAIN_USE": ["Irrigation", "Hydro"],
    }).to_csv(data / "feature_sources/reservoirs/GRAND.csv", index=False)
    return reference, usgs, data


def outputs(tmp_path):
    out = tmp_path / "harmonized"
    return out / "water_management_additions.csv", out / "water_management_attributes.gpkg", out / "usgs_flowpath_attributes.csv"


def harmonize(inputs, tmp_path):
    reference, usgs, data = inputs
    return hw.harmonize(reference, usgs, data, "14", *outputs(tmp_path), CFG)


def test_column_mapping_and_clipping_to_the_divides(inputs, tmp_path):
    harmonize(inputs, tmp_path)
    csv = outputs(tmp_path)[0]
    table = schema.read_additions(csv)
    assert list(table.columns) == schema.ALL_COLUMNS
    # The points outside the divides (d200, DAM_ID 8) are clipped away.
    assert table.drop(columns=["latitude", "longitude"]).astype(object).where(table.notna(), None).to_dict("records") == [
        {"hl_type": "diversion", "hl_link": "d100", "epsg": "4326", "hl_source": "WaDE", "hl_class": None,
         "flowpath_id": "101", "vpuid": "14", "link_method": "name match", "description": "Green ditch"},
        {"hl_type": "resops", "hl_link": "7", "epsg": "4326", "hl_source": "ResOpsUS", "hl_class": None,
         "flowpath_id": "103", "vpuid": "14", "link_method": "lakepond name match", "description": "Blue Dam"},
    ]
    # Coordinates are the source's, unchanged.
    sources = pd.read_csv(inputs[2] / "feature_sources/reservoirs/updated_reservoir_attributes.csv")
    assert float(table.loc[1, "latitude"]) == pytest.approx(sources.loc[0, "LATITUDE"])
    assert float(table.loc[1, "longitude"]) == pytest.approx(sources.loc[0, "LONGITUDE"])


def test_output_passes_the_schema_with_default_classes(inputs, tmp_path):
    harmonize(inputs, tmp_path)
    normalized = schema.load_additions(outputs(tmp_path)[0], vpuid="14")
    assert list(normalized["hl_reference"]) == ["diversion-d100", "resops-7"]
    assert list(normalized["hl_class"]) == ["diversion", "reservoir"]


def test_attribute_tables_are_keyed_by_hl_reference(inputs, tmp_path):
    harmonize(inputs, tmp_path)
    _, gpkg, attrs_csv = outputs(tmp_path)
    layers = {name for name, _ in pyogrio.list_layers(gpkg)}
    assert layers == {hw.DIVERSION_LAYER, hw.RESERVOIR_LAYER, hw.USGS_LAYER, hw.PROVENANCE_LAYER}

    diversions = pyogrio.read_dataframe(gpkg, layer=hw.DIVERSION_LAYER, read_geometry=False)
    reservoirs = pyogrio.read_dataframe(gpkg, layer=hw.RESERVOIR_LAYER, read_geometry=False)
    assert diversions.columns[0] == reservoirs.columns[0] == "hl_reference"
    assert list(diversions["hl_reference"]) == ["diversion-d100"]
    assert list(reservoirs["hl_reference"]) == ["resops-7"]
    assert diversions.loc[0, "BENEFICIAL_CATEGORY_USE"] == "Irrigation"
    assert (reservoirs.loc[0, "NID_ID"], reservoirs.loc[0, "RIVER"], reservoirs.loc[0, "CAP_MCM"]) == ("UT001", "Blue River", 1.0)

    usgs = pyogrio.read_dataframe(gpkg, layer=hw.USGS_LAYER, read_geometry=False)
    assert sorted(usgs["id"]) == [101, 102, 103]
    assert sorted(pd.read_csv(attrs_csv)["comid"]) == [101, 102, 103]


def test_no_points_in_the_domain_gives_a_header_only_csv(inputs, tmp_path):
    _, _, data = inputs
    # Keep only the sources outside the divides (d200, DAM_ID 8).
    for path in (data / "feature_sources/diversions/diversion_points_lopez.csv",
                 data / "feature_sources/reservoirs/updated_reservoir_attributes.csv"):
        pd.read_csv(path).iloc[1:].to_csv(path, index=False)

    table = harmonize(inputs, tmp_path)
    csv, gpkg, _ = outputs(tmp_path)
    assert table.empty
    assert csv.read_text().strip() == ",".join(schema.ALL_COLUMNS)
    assert pyogrio.read_dataframe(gpkg, layer=hw.DIVERSION_LAYER, read_geometry=False).empty


def test_repeated_type_and_link_keep_the_first_row():
    table = pd.DataFrame({"hl_type": ["diversion", "diversion", "resops"], "hl_link": ["a", "a", "a"], "n": [1, 2, 3]})
    kept, dropped = hw.drop_repeated(table)
    assert list(kept["n"]) == [1, 3]
    assert dropped == ["diversion-a"]


def test_schema_problems_stop_the_harmonizer():
    bad = pd.DataFrame([["diversion", "a", 95.0, 0.0, 4326] + [None] * 6], columns=schema.ALL_COLUMNS)
    with pytest.raises(ValueError, match="out of range"):
        hw.to_csv_text(bad)


def run_cli(inputs, tmp_path, *options):
    reference, usgs, data = inputs
    return hw.main([str(reference), str(usgs), str(data), "14", *map(str, outputs(tmp_path)), "--params", str(PARAMS), *options])


def test_skip_writes_header_only_csv_that_the_pipeline_accepts(inputs, tmp_path):
    assert run_cli(inputs, tmp_path, "--skip") == 0
    csv, gpkg, attrs_csv = outputs(tmp_path)
    assert csv.read_text().strip() == ",".join(schema.ALL_COLUMNS)
    assert pd.read_csv(attrs_csv).empty
    for layer in (hw.DIVERSION_LAYER, hw.RESERVOIR_LAYER):
        table = pyogrio.read_dataframe(gpkg, layer=layer, read_geometry=False)
        assert table.empty and "hl_reference" in table.columns
    provenance = pyogrio.read_dataframe(gpkg, layer=hw.PROVENANCE_LAYER, read_geometry=False)
    assert list(provenance["source"]) == ["skipped"]
    assert ha.load_all_additions([csv], vpuid="14").empty


def test_cli_rejects_outputs_that_overwrite_inputs(inputs, tmp_path):
    reference, usgs, data = inputs
    with pytest.raises(SystemExit):
        hw.main([str(reference), str(usgs), str(data), "14", str(reference), str(tmp_path / "a.gpkg"),
                 str(tmp_path / "a.csv"), "--params", str(PARAMS)])


def run_wrapper(inputs, tmp_path, enabled):
    reference, usgs, data = inputs
    env = {**os.environ, "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}"}
    return subprocess.run(
        ["sh", str(WRAPPER), str(reference), str(usgs), str(data), "14", *map(str, outputs(tmp_path)), str(PARAMS), enabled],
        cwd=NGEN_WORKFLOW, env=env, capture_output=True, text=True,
    )


@pytest.mark.parametrize("enabled, rows", [("true", 2), ("True", 2), ("false", 0), ("False", 0)])
def test_wrapper_accepts_dvc_boolean_values(inputs, tmp_path, enabled, rows):
    result = run_wrapper(inputs, tmp_path, enabled)
    assert result.returncode == 0, result.stderr
    assert len(pd.read_csv(outputs(tmp_path)[0])) == rows


def test_wrapper_rejects_bad_arguments(inputs, tmp_path):
    assert run_wrapper(inputs, tmp_path, "maybe").returncode == 1
    assert subprocess.run(["sh", str(WRAPPER), "a", "b"], capture_output=True).returncode == 1


# Real data

STRAWBERRY_REFERENCE = (
    NGEN_WORKFLOW / "output" / "hydrolocation_addition" / "strawberry_14060004"
    / "reference" / "reference_hydrofabric_corrected.gpkg"
)
USGS_REFERENCE = NGEN_WORKFLOW / "data/water_management/reference_data/usgs_reference/reference_CONUS.gpkg"
WATER_MANAGEMENT_DATA = NGEN_WORKFLOW / "data/water_management"


@pytest.mark.skipif(not (STRAWBERRY_REFERENCE.exists() and USGS_REFERENCE.exists()),
                    reason="Strawberry pipeline output or USGS reference not available")
def test_strawberry_harmonized_rows_and_duplicates(tmp_path):
    csv, gpkg, attrs_csv = outputs(tmp_path)
    table = hw.harmonize(STRAWBERRY_REFERENCE, USGS_REFERENCE, WATER_MANAGEMENT_DATA, "14", csv, gpkg, attrs_csv, CFG)
    assert table["hl_type"].value_counts().to_dict() == {"diversion": 5, "resops": 2}
    assert table["flowpath_id"].notna().all()
    links = dict(zip(table["hl_link"], table["flowpath_id"]))
    assert (links["d1042932179"], links["d1042780434"], links["488"], links["493"]) == (11966111, 11967773, 11967775, 944060020)

    # Both reservoirs exist as grand-<DAM_ID>, so only the 5 diversions are added.
    report = ha.add_hydrolocations(STRAWBERRY_REFERENCE, [csv], tmp_path / "out.gpkg", vpuid="14")
    assert report.groupby("hl_type")["status"].value_counts().to_dict() == {
        ("diversion", "added"): 5, ("resops", "duplicate"): 2,
    }
    assert set(report.loc[report["status"] == "duplicate", "matched_hl_reference"]) == {"grand-488", "grand-493"}
