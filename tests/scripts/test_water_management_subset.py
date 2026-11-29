"""Regression tests for the subset test-domain workflow (pipelines/water_management_subset)."""

import importlib.util
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pyogrio
import pytest
import yaml
from shapely.geometry import LineString, box

ROOT = Path(__file__).resolve().parents[2]
PIPELINE = ROOT / "pipelines" / "water_management_subset"


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "ngen-workflow" / "Python" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


subset_ref = load("subset_reference")
subset_inputs = load("subset_water_management_inputs")
CRS = "EPSG:5070"


@pytest.fixture
def reference(tmp_path):
    """Two basins: 1 -> 2 -> 3 (outlet, toid 9 outside) and 4 -> 5 (toid 0), plus a sink divide.

    Divides are unit squares along x; the domain will cover divides 1-3 and half of 4.
    """
    ids = [1.0, 2.0, 3.0, 4.0, 5.0]
    toids = [2.0, 3.0, 9.0, 5.0, 0.0]
    flow = gpd.GeoDataFrame(
        {"id": ids, "toid": toids, "totdasqkm": [1.0, 2.0, 3.0, 1.0, 2.0], "vpuid": "14"},
        geometry=[LineString([(i - 1 + 0.5, 0.1), (i - 1 + 0.5, 0.9)]) for i in range(1, 6)],
        crs=CRS,
    )
    divides = gpd.GeoDataFrame(
        {"divide_id": ids + [-1.0], "id": ids + [None], "has_flowline": [True] * 5 + [False]},
        geometry=[box(i - 1, 0, i, 1) for i in range(1, 6)] + [box(1, 1, 2, 2)],
        crs=CRS,
    )
    network = pd.DataFrame({"id": ids + [3.0], "toid": toids + [9.0], "hf_id": ids + [3.5]})
    hydroloc = gpd.GeoDataFrame(
        {"flowpath_id": [3.0, 5.0], "poi_id": [10, 11], "hl_type": ["nid", "gage"]},
        geometry=gpd.points_from_xy([2.5, 4.5], [0.5, 0.5]),
        crs=CRS,
    )
    path = tmp_path / "reference.gpkg"
    pyogrio.write_dataframe(divides, path, layer="divides", driver="GPKG")
    pyogrio.write_dataframe(flow, path, layer="flowpaths", driver="GPKG", append=True)
    pyogrio.write_dataframe(hydroloc, path, layer="hydrolocations", driver="GPKG", append=True)
    pyogrio.write_dataframe(network, path, layer="network", driver="GPKG", append=True)
    return path


@pytest.fixture
def boundary(tmp_path):
    path = tmp_path / "domain.gpkg"
    gpd.GeoDataFrame(geometry=[box(-0.2, -0.2, 3.2, 1.2)], crs=CRS).to_file(path, driver="GPKG")
    return path


def read(path, layer):
    return pyogrio.read_dataframe(path, layer=layer, read_geometry=False)


def test_subset_keeps_largest_outlet_and_upstream_network(reference, boundary, tmp_path):
    out = tmp_path / "subset.gpkg"
    subset_ref.subset_reference(reference, boundary, out)

    flow = read(out, "flowpaths")
    assert sorted(flow["id"]) == [1.0, 2.0, 3.0]
    assert flow.set_index("id").loc[3.0, "toid"] == 0
    assert set(flow["toid"]) - set(flow["id"]) == {0}
    assert sorted(read(out, "divides")["id"]) == [1.0, 2.0, 3.0]  # sink divide dropped
    network = read(out, "network")
    assert sorted(network["id"]) == [1.0, 2.0, 3.0, 3.0]
    assert set(network.loc[network["id"] == 3.0, "toid"]) == {0}
    assert read(out, "hydrolocations")["poi_id"].tolist() == [10]
    assert [name for name, _ in pyogrio.list_layers(out)] == [name for name, _ in pyogrio.list_layers(reference)]
    assert pyogrio.read_info(out, layer="divides")["crs"] == CRS


def test_subset_explicit_outlet_and_upstream_outside_polygon(reference, tmp_path):
    # A polygon around only flowpath 3 still keeps everything upstream of it.
    small = tmp_path / "small.gpkg"
    gpd.GeoDataFrame(geometry=[box(2.1, 0.1, 2.9, 0.9)], crs=CRS).to_file(small, driver="GPKG")
    out = tmp_path / "subset.gpkg"
    subset_ref.subset_reference(reference, small, out)
    assert sorted(read(out, "flowpaths")["id"]) == [1.0, 2.0, 3.0]

    out2 = tmp_path / "subset2.gpkg"
    subset_ref.subset_reference(reference, small, out2, outlet_id=5.0)
    assert sorted(read(out2, "flowpaths")["id"]) == [4.0, 5.0]


def test_subset_rejects_unknown_layers_and_empty_domain(reference, tmp_path):
    pyogrio.write_dataframe(pd.DataFrame({"x": [1]}), reference, layer="lakes", driver="GPKG", append=True)
    with pytest.raises(ValueError, match="lakes"):
        subset_ref.subset_reference(reference, reference, tmp_path / "x.gpkg")

    nowhere = tmp_path / "nowhere.gpkg"
    gpd.GeoDataFrame(geometry=[box(100, 100, 101, 101)], crs=CRS).to_file(nowhere, driver="GPKG")
    clean = tmp_path / "clean.gpkg"
    for layer in ("divides", "flowpaths", "network", "hydrolocations"):
        pyogrio.write_dataframe(pyogrio.read_dataframe(reference, layer=layer), clean, layer=layer,
                                driver="GPKG", append=clean.exists())
    with pytest.raises(ValueError, match="No flowpaths"):
        subset_ref.subset_reference(clean, nowhere, tmp_path / "y.gpkg")


def test_subset_inputs_clips_points_and_copies_lookups(reference, boundary, tmp_path):
    subset = tmp_path / "subset.gpkg"
    subset_ref.subset_reference(reference, boundary, subset)

    data = tmp_path / "data"
    for folder in ("feature_sources/diversions", "feature_sources/reservoirs",
                   "feature_sources/wade_data/Utah", "reference_data/wbd"):
        (data / folder).mkdir(parents=True)
    # Coordinates are in EPSG:5070 here; one row inside the subset, one in basin 4-5, one far away.
    lopez = "\ufeffID,X,Y,WDID\nd1,0.5,0.5,001.50\nd2,4.5,0.5,2\nd3,50,50,3\n"
    (data / "feature_sources/diversions/diversion_points_lopez.csv").write_text(lopez, encoding="utf-8")
    (data / "feature_sources/reservoirs/updated_reservoir_attributes.csv").write_text(
        "DAM_ID,DAM_NAME,LONGITUDE,LATITUDE\n1,Caf\u00e9,2.5,0.5\n2,Out,4.5,0.5\n", encoding="latin-1"
    )
    (data / "feature_sources/reservoirs/GRAND.csv").write_text("GRAND_ID\n1\n")
    (data / "feature_sources/wade_data/Utah/sites.csv").write_text("SiteUUID\nu1\n")
    (data / "reference_data/wbd/WBDHU2.shp").write_bytes(b"shp")

    out = tmp_path / "inputs"
    (out / "stale").mkdir(parents=True)
    subset_inputs.subset_inputs(data, subset, out, source_crs=CRS)

    lopez_lines = (out / "feature_sources/diversions/diversion_points_lopez.csv").read_bytes().splitlines()
    assert lopez_lines == lopez.encode("utf-8").splitlines()[:2]  # header (with BOM) and d1, byte-identical
    res = (out / "feature_sources/reservoirs/updated_reservoir_attributes.csv").read_bytes().splitlines()
    assert res == "DAM_ID,DAM_NAME,LONGITUDE,LATITUDE\n1,Caf\u00e9,2.5,0.5".encode("latin-1").splitlines()
    assert (out / "feature_sources/reservoirs/GRAND.csv").read_text() == "GRAND_ID\n1\n"
    assert (out / "feature_sources/wade_data/Utah/sites.csv").read_text() == "SiteUUID\nu1\n"
    assert (out / "reference_data/wbd/WBDHU2.shp").read_bytes() == b"shp"
    assert not (out / "stale").exists()


def test_subset_pipeline_matches_vpu_pipeline_settings():
    """The test pipeline must use the same processing settings as the VPU pipeline."""
    subset = yaml.safe_load((PIPELINE / "params.yaml").read_text())
    vpu = yaml.safe_load((ROOT / "pipelines/water_management/params.yaml").read_text())
    for section in ("reference_corrections", "refactor", "aggregate", "water_management"):
        assert subset[section] == vpu[section], section
    assert (ROOT / "ngen-workflow" / subset["domain"]["boundary"]).exists()
    assert Path(subset["domain"]["boundary"]).parent.name == subset["domain"]["name"]

    stages = yaml.safe_load((PIPELINE / "dvc.yaml").read_text())["stages"]
    root = "output/water_management_subset/${domain.name}"
    wm_stage = stages["water_management"]
    assert f"/ngen-workflow/{root}/water_management_inputs" in wm_stage["cmd"]
    assert f"../../ngen-workflow/{root}/water_management_inputs" in wm_stage["deps"]
    assert f"../../ngen-workflow/{root}/water_management_inputs" in stages["subset_inputs"]["outs"]
    assert f"/ngen-workflow/{root}/reference/reference_hydrofabric_subset.gpkg" in stages["reference_corrections"]["cmd"]
    assert f"../../ngen-workflow/{root}/reference/reference_hydrofabric_subset.gpkg" in stages["subset"]["outs"]
    for stage in stages.values():
        for path in stage.get("outs", []):
            assert path.startswith(f"../../ngen-workflow/{root}/"), path
