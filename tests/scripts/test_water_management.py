"""Regression tests for the single-stage water-management workflow."""

import importlib.util
import hashlib
import os
import subprocess
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pyogrio
import pytest
import yaml
from geopandas.testing import assert_geodataframe_equal
from shapely.geometry import LineString, Point, box

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "ngen-workflow" / "Python" / "water_management.py"
spec = importlib.util.spec_from_file_location("water_management", SCRIPT)
assert spec is not None and spec.loader is not None
wm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wm)


@pytest.fixture
def inputs(tmp_path):
    reference = tmp_path / "reference.gpkg"
    attrs = tmp_path / "usgs.gpkg"
    final = tmp_path / "final.gpkg"
    data = tmp_path / "data"
    for folder in ("feature_sources/wade_data/Utah", "feature_sources/diversions",
                   "feature_sources/reservoirs", "reference_data/wbd"):
        (data / folder).mkdir(parents=True)

    flow = gpd.GeoDataFrame(
        {
            "id": [101, 102, 103],
            "toid": [0, 103, 0],
            "streamorde": [3, 2, 2],
            "totdasqkm": [10.0, 5.0, 6.0],
        },
        geometry=[
            LineString([(0, 0), (40, 0)]),
            LineString([(0, 20), (20, 20)]),
            LineString([(20, 20), (40, 20)]),
        ],
        crs="EPSG:5070",
    )
    wm.write_layer(flow, reference, "flowpaths")
    wm.write_layer(pd.DataFrame({
            "comid": [101, 102, 103],
            "gnis_id": [1, 2, 2],
            "gnis_name": ["Green River", "Blue River", "Blue River"],
            "wbareatype": ["StreamRiver", "LakePond", "LakePond"],
        }), attrs, "reference_flowline")
    region = gpd.GeoDataFrame({"huc2": ["14"]}, geometry=[box(-100, -100, 100, 100)], crs=flow.crs)
    region.to_file(data / "reference_data/wbd" / "WBDHU2.shp")

    locations = gpd.GeoSeries([Point(10, 0), Point(5, 20)], crs=flow.crs).to_crs("EPSG:4326")
    pd.DataFrame({
        "ID": [1], "WadeID": ["site1"], "State": ["UT"],
        "Y": [locations.iloc[0].y], "X": [locations.iloc[0].x],
        "SOURCE_NATIVE_ID": ["pod1"],
    }).to_csv(data / "feature_sources/diversions" / "diversion_points_lopez.csv", index=False)
    pd.DataFrame({
        "SiteUUID": ["uuid1"], "SiteNativeID": ["site1"], "SiteName": ["Test diversion"],
    }).to_csv(data / "feature_sources/wade_data/Utah/sites.csv", index=False)
    pd.DataFrame({
        "SiteUUID": ["uuid1"], "WaterSourceUUID": ["water1"], "BeneficialUseCategory": ["Irrigation"],
    }).to_csv(data / "feature_sources/wade_data/Utah/waterallocations.csv", index=False)
    pd.DataFrame({
        "WaterSourceUUID": ["water1"], "WaterSourceName": ["Green River"],
    }).to_csv(data / "feature_sources/wade_data/Utah/watersources.csv", index=False)
    pd.DataFrame({
        "DAM_ID": [1], "DAM_NAME": ["Test reservoir"], "NID_ID": ["nid1"],
        "LONGITUDE": [locations.iloc[1].x], "LATITUDE": [locations.iloc[1].y],
    }).to_csv(data / "feature_sources/reservoirs/updated_reservoir_attributes.csv", index=False)
    pd.DataFrame({
        "GRAND_ID": [1], "RIVER": ["Blue River"], "CAP_MCM": [1.0],
        "DAM_HGT_M": [10.0], "AREA_SKM": [1.0], "MAIN_USE": ["Irrigation"],
    }).to_csv(data / "feature_sources/reservoirs/GRAND.csv", index=False)

    final_flow = gpd.GeoDataFrame(
        {"id": ["wb-a", "wb-b"], "toid": ["nex-a", "nex-b"]},
        geometry=[flow.geometry.iloc[0], LineString([(0, 20), (40, 20)])],
        crs=flow.crs,
    )
    wm.write_layer(final_flow, final, "flowpaths")
    wm.write_layer(
        pd.DataFrame({
            "id": ["wb-a", "wb-b", "wb-b", "nex-a"],
            "hf_id": [101.1, 101.2, 103.1, None],
            "hf_hydroseq": [1, 10, 2, None],
        }),
        final, "network",
    )
    wm.write_layer(pd.DataFrame({"value": ["unchanged"]}), final, "model_metadata")
    return reference, final, attrs, data


PARAMS = ROOT / "pipelines/water_management/params.yaml"
CFG = wm.load_config(PARAMS)


def run_workflow(inputs, points, out, *options):
    reference, final, attrs, data = inputs
    return subprocess.run(
        [sys.executable, str(SCRIPT), "run", str(reference), str(final), str(attrs),
         str(data), "14", str(points.with_name("usgs_flowpath_attributes.csv")),
         str(points), str(out), "--params", str(PARAMS), *options],
        capture_output=True, text=True, check=True,
    )


def test_single_stage_writes_three_products_and_preserves_existing_layers(inputs, tmp_path):
    points, out = tmp_path / "points.gpkg", tmp_path / "extended.gpkg"
    original_bytes = {path: path.read_bytes() for path in inputs[:3]}
    run_workflow(inputs, points, out)
    lookup = tmp_path / "usgs_flowpath_attributes.csv"
    assert list(pd.read_csv(lookup).columns) == list(wm.USGS_ATTRIBUTE_COLUMNS)
    assert len(pd.read_csv(lookup)) == 3
    checksum = hashlib.sha256(inputs[2].read_bytes()).hexdigest()
    provenance = pyogrio.read_dataframe(points, layer="provenance", read_geometry=False)
    assert provenance["source"].str.contains(checksum, regex=False).any()
    assert set(pyogrio.read_dataframe(points, layer="usgs_flowpath_attributes", read_geometry=False)["usgs_source"]) == {
        f"USGS usgs.gpkg, layer reference_flowline; SHA256 {checksum}; 3 unique COMIDs; "
        "3 of 3 NOAA COMIDs matched; 0 missing; via usgs_flowpath_attributes.csv",
    }

    assert {name for name, _ in pyogrio.list_layers(points)} == {
        "DIVERSION_POINTS", "RESERVOIR_POINTS", "usgs_flowpath_attributes", "provenance",
    }
    for layer, source, flowpath, nexus in (
        ("DIVERSION_POINTS", 101, "wb-a", "nex-a"),
        ("RESERVOIR_POINTS", 103, "wb-b", "nex-b"),
    ):
        reference_points = pyogrio.read_dataframe(points, layer=layer)
        attached = pyogrio.read_dataframe(out, layer=layer)
        assert len(attached) == len(reference_points) == 1
        assert reference_points["SOURCE_COMID"].iloc[0] == source
        assert attached["FLOWPATH_ID"].iloc[0] == flowpath
        assert attached["NEXUS_ID"].iloc[0] == nexus
        assert attached["FINAL_LINK"].iloc[0] == "crosswalk"
        assert attached.geometry.equals(reference_points.geometry)
    assert pyogrio.read_dataframe(out, layer="DIVERSION_POINTS")["N_CANDIDATE_FLOWPATHS"].iloc[0] == 2
    final = inputs[1]
    assert_geodataframe_equal(
        pyogrio.read_dataframe(final, layer="flowpaths"),
        pyogrio.read_dataframe(out, layer="flowpaths"),
    )
    for layer in ("network", "model_metadata"):
        pd.testing.assert_frame_equal(
            pyogrio.read_dataframe(final, layer=layer, read_geometry=False),
            pyogrio.read_dataframe(out, layer=layer, read_geometry=False),
        )
    for path, original in original_bytes.items():
        assert path.read_bytes() == original
    run_workflow(inputs, points, out)
    assert len(pyogrio.read_dataframe(points, layer="DIVERSION_POINTS")) == 1
    assert len(pyogrio.read_dataframe(out, layer="RESERVOIR_POINTS")) == 1
    assert len(pd.read_csv(lookup)) == 3


def test_disabled_stage_copies_final_without_source_inputs(inputs, tmp_path):
    points, out = tmp_path / "points.gpkg", tmp_path / "extended.gpkg"
    run_workflow(inputs, points, out)
    missing_inputs = (tmp_path / "missing-reference", inputs[1], tmp_path / "missing-usgs", tmp_path / "missing-data")
    result = run_workflow(missing_inputs, points, out, "--skip")
    assert "disabled" in result.stdout
    assert out.read_bytes() == inputs[1].read_bytes()
    assert {name for name, _ in pyogrio.list_layers(points)} == {"provenance"}
    assert pyogrio.read_dataframe(points, layer="provenance", read_geometry=False)["source"].tolist() == ["skipped"]
    lookup = pd.read_csv(tmp_path / "usgs_flowpath_attributes.csv")
    assert lookup.empty
    assert list(lookup.columns) == list(wm.USGS_ATTRIBUTE_COLUMNS)


def test_attachment_retains_nearest_fallback_and_unlinked_points(inputs):
    final = inputs[1]
    flowpaths = pyogrio.read_dataframe(final, layer="flowpaths")
    points = gpd.GeoDataFrame(
        {"SOURCE_COMID": [101.0, 999.0, 998.0]},
        geometry=[Point(10, 0), Point(10, 2), Point(1000, 1000)], crs=flowpaths.crs,
    )
    attached = wm.attach_layer(points, wm.comid_crosswalk(final), flowpaths, 5)
    assert attached["FINAL_LINK"].tolist() == ["crosswalk", "nearest_flowpath", "unlinked"]
    assert attached["FLOWPATH_ID"].iloc[1] == "wb-a"
    assert attached["NEXUS_ID"].iloc[1] == "nex-a"
    assert pd.isna(attached["FLOWPATH_ID"].iloc[2])
    assert attached.geometry.equals(points.geometry)


def test_usgs_csv_preserves_literal_names_and_blank_names(inputs):
    reference, _, attrs, _ = inputs
    csv = attrs.with_suffix(".csv")
    pd.DataFrame({
        "comid": [101, 102, 103],
        "gnis_id": [None, 2, 3],
        "gnis_name": ["", "NA", "00123"],
        "wbareatype": ["", "LakePond", "LakePond"],
    }).to_csv(csv, index=False)
    flow = wm.load_flowpaths(reference, csv, CFG)
    assert pd.isna(flow["gnis_name"].iloc[0])
    assert flow["gnis_name"].iloc[1:].tolist() == ["NA", "00123"]
    assert flow["gnis_name_norm"].tolist() == ["", "na", "00123"]
    assert flow["wbareatype"].iloc[0] == ""
    assert pd.isna(flow["gnis_id"].iloc[0])
    assert flow["usgs_match"].all()


@pytest.mark.parametrize("column", wm.USGS_ATTRIBUTE_COLUMNS)
def test_usgs_csv_requires_each_lookup_column(inputs, column):
    reference, _, attrs, _ = inputs
    csv = attrs.with_suffix(".csv")
    wm.extract_usgs_attributes(attrs, csv)
    table = pd.read_csv(csv).drop(columns=column)
    table.to_csv(csv, index=False)
    with pytest.raises(ValueError, match="Usecols do not match columns"):
        wm.load_flowpaths(reference, csv, CFG)


def test_extraction_command_supports_new_sources_and_layer_names(inputs, tmp_path):
    source = tmp_path / "new_usgs.gpkg"
    csv = tmp_path / "lookup.csv"
    attrs = pyogrio.read_dataframe(inputs[2], layer="reference_flowline", read_geometry=False)
    duplicate = attrs.iloc[[0]].assign(gnis_name="Duplicate should not replace first")
    wm.write_layer(pd.concat([attrs, duplicate], ignore_index=True), source, "new_flowlines")
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "extract-usgs-attributes", str(source), str(csv),
         "--usgs-layer", "new_flowlines"],
        capture_output=True, text=True, check=True,
    )
    table = pd.read_csv(csv)
    assert list(table.columns) == list(wm.USGS_ATTRIBUTE_COLUMNS)
    assert len(table) == 3
    assert table.loc[table["comid"] == 101, "gnis_name"].iloc[0] == "Green River"
    assert hashlib.sha256(source.read_bytes()).hexdigest() in result.stdout
    assert "new_flowlines" in result.stdout
    wm.extract_usgs_attributes(source, csv, "new_flowlines")
    pd.testing.assert_frame_equal(pd.read_csv(csv), table)


def test_stage_selects_only_noaa_comids_from_larger_usgs_source(inputs, tmp_path):
    table = pyogrio.read_dataframe(inputs[2], layer="reference_flowline", read_geometry=False)
    extra = table.iloc[[0]].assign(comid=999, gnis_name="Unrelated region")
    duplicate = table.iloc[[0]].assign(gnis_name="Duplicate must not replace first")
    source = tmp_path / "reference_CONUS.gpkg"
    wm.write_layer(pd.concat([table, extra, duplicate], ignore_index=True), source, "reference_flowline")
    original = source.read_bytes()
    result = run_workflow(
        (inputs[0], inputs[1], source, inputs[3]), tmp_path / "points.gpkg", tmp_path / "extended.gpkg",
    )
    csv = pd.read_csv(tmp_path / "usgs_flowpath_attributes.csv")
    assert list(csv.columns) == list(wm.USGS_ATTRIBUTE_COLUMNS)
    assert csv["comid"].tolist() == [101, 102, 103]
    assert csv.loc[csv["comid"] == 101, "gnis_name"].iloc[0] == "Green River"
    assert "3 of 3 NOAA COMIDs matched; 0 missing" in result.stdout
    assert source.read_bytes() == original


def test_subset_command_supports_custom_layer_and_reports_missing_matches(inputs, tmp_path):
    source, csv = tmp_path / "source.gpkg", tmp_path / "lookup.csv"
    table = pyogrio.read_dataframe(inputs[2], layer="reference_flowline", read_geometry=False)
    wm.write_layer(table.loc[table["comid"] != 102], source, 'custom "flowlines"')
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "extract-usgs-attributes", str(source), str(csv),
         "--usgs-layer", 'custom "flowlines"', "--reference-gpkg", str(inputs[0])],
        capture_output=True, text=True, check=True,
    )
    assert pd.read_csv(csv)["comid"].tolist() == [101, 103]
    assert "2 of 3 NOAA COMIDs matched; 1 missing" in result.stdout
    assert "Warning: 1 NOAA COMIDs have no USGS attributes" in result.stderr
    flow = wm.load_flowpaths(inputs[0], csv, CFG)
    assert flow["usgs_match"].tolist() == [True, False, True]


def test_subset_rejects_zero_matches_without_writing_csv(inputs, tmp_path):
    source, csv = tmp_path / "source.gpkg", tmp_path / "lookup.csv"
    table = pyogrio.read_dataframe(inputs[2], layer="reference_flowline", read_geometry=False)
    wm.write_layer(table.assign(comid=999), source, "reference_flowline")
    with pytest.raises(ValueError, match="No USGS COMIDs match"):
        wm.extract_usgs_attributes(source, csv, reference_gpkg=inputs[0])
    assert not csv.exists()


@pytest.mark.parametrize("ids", [[], [None], [101.5], [float("inf")]])
def test_subset_rejects_empty_or_invalid_noaa_comids(inputs, tmp_path, ids):
    reference, csv = tmp_path / "invalid_reference.gpkg", tmp_path / "lookup.csv"
    wm.write_layer(pd.DataFrame({"id": pd.Series(ids, dtype=float)}), reference, "flowpaths")
    with pytest.raises(ValueError, match="no flowpath COMIDs|non-null integers"):
        wm.extract_usgs_attributes(inputs[2], csv, reference_gpkg=reference)
    assert not csv.exists()


def test_subset_cannot_overwrite_noaa_reference(inputs):
    original = inputs[0].read_bytes()
    with pytest.raises(ValueError, match="must not overwrite its NOAA reference"):
        wm.extract_usgs_attributes(inputs[2], inputs[0], reference_gpkg=inputs[0])
    assert inputs[0].read_bytes() == original


@pytest.mark.parametrize("column", wm.USGS_ATTRIBUTE_COLUMNS)
@pytest.mark.parametrize("subset", [False, True])
def test_extraction_reports_missing_source_columns(inputs, tmp_path, column, subset):
    source, csv = tmp_path / "invalid.gpkg", tmp_path / "lookup.csv"
    table = pyogrio.read_dataframe(inputs[2], layer="reference_flowline", read_geometry=False)
    wm.write_layer(table.drop(columns=column), source, "reference_flowline")
    with pytest.raises(ValueError, match="missing required columns"):
        wm.extract_usgs_attributes(source, csv, reference_gpkg=inputs[0] if subset else None)
    assert not csv.exists()


@pytest.mark.parametrize("comid", [None, 101.5, float("inf")])
def test_extraction_rejects_invalid_comids(inputs, tmp_path, comid):
    source, csv = tmp_path / "invalid.gpkg", tmp_path / "lookup.csv"
    table = pyogrio.read_dataframe(inputs[2], layer="reference_flowline", read_geometry=False)
    table["comid"] = table["comid"].astype(float)
    table.loc[0, "comid"] = comid
    wm.write_layer(table, source, "reference_flowline")
    with pytest.raises(ValueError, match="non-null integers"):
        wm.extract_usgs_attributes(source, csv)
    assert not csv.exists()


@pytest.mark.parametrize("subset", [False, True])
def test_extraction_rejects_an_empty_source_layer(inputs, tmp_path, subset):
    source, csv = tmp_path / "empty.gpkg", tmp_path / "lookup.csv"
    table = pyogrio.read_dataframe(inputs[2], layer="reference_flowline", read_geometry=False)
    wm.write_layer(table.iloc[:0], source, "reference_flowline")
    with pytest.raises(ValueError, match="contains no reference reaches"):
        wm.extract_usgs_attributes(source, csv, reference_gpkg=inputs[0] if subset else None)
    assert not csv.exists()


def test_extraction_cannot_overwrite_source(inputs):
    original = inputs[2].read_bytes()
    with pytest.raises(ValueError, match="must not overwrite"):
        wm.extract_usgs_attributes(inputs[2], inputs[2])
    assert inputs[2].read_bytes() == original


@pytest.mark.parametrize("distance", ["0", "-1", "nan", "inf"])
def test_invalid_snap_distance_is_reported(inputs, tmp_path, distance):
    params = yaml.safe_load(PARAMS.read_text())
    params["water_management"]["snap_meters"] = float(distance)
    bad = tmp_path / "bad_params.yaml"
    bad.write_text(yaml.dump(params))
    with pytest.raises(subprocess.CalledProcessError) as error:
        run_workflow(inputs, tmp_path / "points.gpkg", tmp_path / "extended.gpkg", "--params", bad)
    assert "positive finite distance" in error.value.stderr
    assert not (tmp_path / "points.gpkg").exists()


def test_outputs_cannot_overwrite_inputs(inputs, tmp_path):
    original = inputs[1].read_bytes()
    with pytest.raises(subprocess.CalledProcessError) as error:
        run_workflow(inputs, tmp_path / "points.gpkg", inputs[1])
    assert "distinct" in error.value.stderr
    assert inputs[1].read_bytes() == original


@pytest.mark.parametrize("enabled", ["True", "False"])
def test_shell_wrapper_accepts_dvc_boolean_values(inputs, tmp_path, enabled):
    points, out = tmp_path / "points.gpkg", tmp_path / "extended.gpkg"
    reference, final, attrs, data = inputs
    result = subprocess.run(
        ["bash", str(ROOT / "ngen-workflow/bash/run-water-management.sh"),
         str(reference), str(final), str(attrs), str(data), "14",
         str(tmp_path / "usgs_flowpath_attributes.csv"), str(points), str(out), str(PARAMS), enabled],
        cwd=ROOT / "ngen-workflow",
        env={**os.environ, "PATH": f"{Path(sys.executable).parent}:{os.environ['PATH']}"},
        capture_output=True, text=True, check=True,
    )
    if enabled == "False":
        assert "disabled" in result.stdout
        assert out.read_bytes() == final.read_bytes()
    else:
        assert len(pyogrio.read_dataframe(out, layer="DIVERSION_POINTS")) == 1


@pytest.mark.parametrize("enabled", ["false", "False"])
def test_disabled_corrections_copy_prepared_reference_without_reading_csv(tmp_path, enabled):
    prepared = tmp_path / "reference_hydrofabric.gpkg"
    prepared.write_bytes(b"prepared reference contents")
    corrected = tmp_path / "reference" / "reference_hydrofabric_corrected.gpkg"
    corrected.parent.mkdir()
    corrected.write_bytes(b"previous corrected contents")
    missing_csv = tmp_path / "missing_topology.csv"
    result = subprocess.run(
        ["bash", str(ROOT / "ngen-workflow/bash/run-topology-fix.sh"),
         str(prepared), str(missing_csv), str(corrected), enabled],
        capture_output=True, text=True, check=True,
    )
    assert "disabled" in result.stdout
    assert corrected.read_bytes() == prepared.read_bytes()
    assert not missing_csv.exists()


def test_dvc_corrections_produce_stable_stage_named_reference():
    pipeline = (ROOT / "pipelines/water_management/dvc.yaml").read_text()
    stages = yaml.safe_load(pipeline)["stages"]
    corrections = stages["reference_corrections"]["do"]
    prepared = stages["prepare"]["do"]["outs"][0]
    corrected = corrections["outs"][0]
    assert corrected.endswith("/reference_hydrofabric_corrected.gpkg")
    assert prepared in corrections["deps"]
    assert "reference_corrections.enabled" in corrections["params"]
    assert corrected.removeprefix("../../ngen-workflow/") in corrections["cmd"]
    for name in ("refactor", "reconcile"):
        stage = stages[name]["do"]
        assert corrected in stage["deps"]
        assert corrected.removeprefix("../../ngen-workflow/") in stage["cmd"]
    assert prepared in stages["water_management"]["do"]["deps"]
    assert "reference_hydrofabric_ready.gpkg" not in pipeline
    assert "reference_corrections.topology_csv" in corrections["params"]
    assert "/ngen-workflow/${reference_corrections.topology_csv}" in corrections["cmd"]
    assert "../../ngen-workflow/${reference_corrections.topology_csv}" in corrections["deps"]


def test_dvc_has_one_water_management_stage_with_three_outputs():
    stages = yaml.safe_load((ROOT / "pipelines/water_management/dvc.yaml").read_text())["stages"]
    assert {name for name in stages if name.startswith("water_management")} == {"water_management"}
    stage = stages["water_management"]["do"]
    assert stages["prepare"]["do"]["outs"][0] in stage["deps"]
    assert stages["reconcile"]["do"]["outs"][0] in stage["deps"]
    assert len(stage["outs"]) == 3
    assert not set(stage["outs"]) & set(stage["deps"])
    assert set(stage["params"]) == {
        f"water_management.{key}"
        for key in {"enabled", "usgs_reference_gpkg", *wm.Config.__dataclass_fields__}
    }
    for output in stage["outs"]:
        assert output.removeprefix("../../ngen-workflow/") in stage["cmd"]
    assert "../../ngen-workflow/Python/water_management.py" in stage["deps"]
    assert "../../ngen-workflow/${water_management.usgs_reference_gpkg}" in stage["deps"]
    assert not any(path.endswith(".csv") for path in stage["deps"])


def test_pipeline_keeps_output_names_in_definition():
    params = yaml.safe_load(PARAMS.read_text())
    pipeline = (PARAMS.parent / "dvc.yaml").read_text()
    stages = yaml.safe_load(pipeline)["stages"]
    assert "output_geopackage_name" not in yaml.safe_dump(params)
    assert "output_geopackage_name" not in pipeline
    attributes = stages["minimal_attributes"]["do"]
    vaa = stages["vaa"]["do"]
    out = attributes["outs"][0]
    assert out.endswith("/ngen_hydrofabric_attributes.gpkg")
    assert out.removeprefix("../../ngen-workflow/") in attributes["cmd"]
    assert out in vaa["deps"]
    assert out.removeprefix("../../ngen-workflow/") in vaa["cmd"]
    assert stages["reconcile"]["do"]["outs"][0].endswith("/ngen_hydrofabric_reconciled.gpkg")


def test_water_management_uses_scenario_specific_source_layout():
    params = yaml.safe_load(PARAMS.read_text())
    stages = yaml.safe_load((PARAMS.parent / "dvc.yaml").read_text())["stages"]
    data = ROOT / "ngen-workflow/data/water_management"
    assert params["reference_corrections"]["topology_csv"] == (
        "data/water_management/corrections/topology.csv"
    )
    corrections = pd.read_csv(data / "corrections/topology.csv", comment="#")
    assert corrections.empty
    assert list(corrections.columns) == [
        "flowpath_id", "reverse_flow_direction", "flowpath_toid", "lengthkm",
        "areasqkm", "totdasqkm", "pathlength", "streamorder", "geometry",
    ]
    assert params["water_management"]["usgs_reference_gpkg"] == (
        "data/water_management/reference_data/usgs_reference/reference_CONUS.gpkg"
    )
    deps = stages["water_management"]["do"]["deps"]
    for source in ("feature_sources/diversions", "feature_sources/reservoirs",
                   "feature_sources/wade_data", "reference_data/wbd"):
        assert f"../../ngen-workflow/data/water_management/{source}/" in deps
        pointer = yaml.safe_load((data / f"{source}.dvc").read_text())
        assert pointer["outs"][0]["path"] == Path(source).name
        assert pointer["outs"][0]["md5"].endswith(".dir")
    usgs_pointer = yaml.safe_load(
        (data / "reference_data/usgs_reference/reference_CONUS.gpkg.dvc").read_text()
    )
    assert usgs_pointer["outs"][0]["path"] == "reference_CONUS.gpkg"
    assert usgs_pointer["meta"]["source_layer"] == "reference_flowline"
    # Corrections are Git-tracked configuration, not a DVC-managed dataset.
    assert not (data / "corrections/topology.csv.dvc").exists()
    assert not (data / "corrections/.gitignore").exists()
