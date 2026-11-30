"""Tests for appending hydrolocation additions to a reference hydrofabric (HA-04, HA-05)."""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pyogrio
import pytest
from shapely.geometry import LineString, Point

ROOT = Path(__file__).resolve().parents[2]
PYTHON_DIR = ROOT / "ngen-workflow" / "Python"
sys.path.insert(0, str(PYTHON_DIR))  # the script imports its sibling modules
spec = importlib.util.spec_from_file_location("hydrolocation_addition", PYTHON_DIR / "hydrolocation_addition.py")
assert spec is not None and spec.loader is not None
ha = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ha)

CRS = "EPSG:5070"
HEADER = "hl_type,hl_link,latitude,longitude,epsg,hl_source,hl_class,flowpath_id,vpuid,link_method,description"


@pytest.fixture
def reference(tmp_path):
    """Two 1 km flowpaths digitized upstream -> downstream (last vertex = outlet).

    Flowpath 10 runs west along y=0 from x=1000 to x=0 and covers reach measures 0..100;
    flowpath 20 runs west along y=5000 and covers reach measures 40..100. Flowpath 10 has an
    upstream hydrolocation with poi_id 7.
    """
    path = tmp_path / "reference.gpkg"
    flowpaths = gpd.GeoDataFrame(
        {"id": [10.0, 20.0], "frommeas": [0.0, 40.0], "tomeas": [100.0, 100.0]},
        geometry=[LineString([(1000, 0), (0, 0)]), LineString([(1000, 5000), (0, 5000)])],
        crs=CRS,
    )
    flowpaths.to_file(path, layer="flowpaths")
    existing = gpd.GeoDataFrame(
        {
            "flowpath_id": [10.0], "poi_id": pd.array([7], dtype="int32"), "hl_id": pd.array([3], dtype="int32"),
            "hl_link": ["09000000"], "hl_type": ["nwis"], "hl_reference": ["nwis-09000000"], "hl_class": ["gage"],
            "hl_source": ["USGS"], "hl_uri": ["https://waterdata.usgs.gov/monitoring-location/USGS-09000000"],
            "pathmeas": [0.0], "reachmeas": [0.0],
        },
        geometry=[Point(0, 0)],
        crs=CRS,
    )
    existing.to_file(path, layer="hydrolocations")
    return path


def write_csv(path, *rows):
    path.write_text("\n".join([HEADER, *rows]) + "\n")
    return path


def test_links_measures_and_ids(reference, tmp_path):
    csv = write_csv(
        tmp_path / "additions.csv",
        "diversion,a,0,250,5070,X,,10,,harmonizer rule,supplied on flowpath 10",  # 25 % from outlet
        "diversion,b,5100,500,5070,X,,,,,nearest is flowpath 20 (100 m)",
        "nwis,09111111,5050,100,5070,X,,,,,also on flowpath 20",
    )
    out = tmp_path / "out.gpkg"
    report = ha.add_hydrolocations(reference, [csv], out, snap_meters=200, id_offset=1000)

    assert list(report["status"]) == ["added"] * 3
    assert list(report["flowpath_id"]) == [10, 20, 20]
    assert list(report["link_method"]) == ["harmonizer rule", "nearest within 200 m", "nearest within 200 m"]
    assert report["link_distance_m"].tolist() == pytest.approx([0, 100, 50])
    assert report["pathmeas"].tolist() == pytest.approx([25, 50, 10])
    # flowpath 20 covers reach measures 40..100.
    assert report["reachmeas"].tolist() == pytest.approx([25, 70, 46])
    # New hl_ids per row; flowpath 10 reuses poi 7, the two rows on flowpath 20 share one new poi.
    assert list(report["hl_id"]) == [1000, 1001, 1002]
    assert list(report["poi_id"]) == [7, 1000, 1000]
    assert list(report["poi_reused"]) == [True, False, False]

    layer = gpd.read_file(out, layer="hydrolocations")
    existing = gpd.read_file(reference, layer="hydrolocations")
    assert len(layer) == 4
    assert list(layer.columns) == list(existing.columns)
    assert dict(layer.dtypes) == dict(existing.dtypes)
    assert layer.loc[0].equals(existing.loc[0])  # existing rows untouched
    added = layer.iloc[1:]
    assert list(added["hl_reference"]) == ["diversion-a", "diversion-b", "nwis-09111111"]
    assert list(added["hl_class"]) == ["diversion", "diversion", "gage"]
    assert added["hl_uri"].isna().tolist()[:2] == [True, True]
    assert added["hl_uri"].iloc[2] == "https://waterdata.usgs.gov/monitoring-location/USGS-09111111"
    # The point keeps its own location; it is not snapped onto the flowpath.
    assert added.geometry.iloc[1].equals(Point(500, 5100))
    assert added.geometry.iloc[2].equals(Point(100, 5050))

    stored = pyogrio.read_dataframe(out, layer=ha.REPORT_LAYER)
    assert list(stored.columns) == ha.REPORT_COLUMNS
    assert len(stored) == 3


def test_unlinked_rows_are_reported_and_get_no_ids(reference, tmp_path):
    csv = write_csv(
        tmp_path / "additions.csv",
        "diversion,missing,0,250,5070,X,,99,,,supplied flowpath not in the reference",
        "diversion,far,2500,500,5070,X,,,,,2.5 km from any flowpath",
        "diversion,near,10,500,5070,X,,,,,",
    )
    out = tmp_path / "out.gpkg"
    report = ha.add_hydrolocations(reference, [csv], out, snap_meters=1000, id_offset=1000)

    assert list(report["status"]) == ["unlinked", "unlinked", "added"]
    assert report.loc[0, "reason"] == "flowpath_id 99 is not in the reference flowpaths"
    assert report.loc[1, "reason"] == "no flowpath within 1000 m"
    assert report.loc[:1, ["flowpath_id", "hl_id", "poi_id"]].isna().all().all()
    # Skipped rows use no ids: the only added row gets the first one.
    assert report.loc[2, "hl_id"] == 1000
    assert len(gpd.read_file(out, layer="hydrolocations")) == 2
    assert "unlinked to a flowpath (skipped): 2" in ha.summary_text(report)


def test_geographic_coordinates_are_transformed(reference, tmp_path):
    lon, lat = gpd.GeoSeries([Point(500, 20)], crs=CRS).to_crs(4326).iloc[0].coords[0]
    csv = write_csv(tmp_path / "additions.csv", f"diversion,geo,{lat},{lon},4326,X,,,14,,")
    out = tmp_path / "out.gpkg"
    report = ha.add_hydrolocations(reference, [csv], out, vpuid="14", snap_meters=100)

    assert report.loc[0, "flowpath_id"] == 10
    assert report.loc[0, "pathmeas"] == pytest.approx(50, abs=1e-6)
    point = gpd.read_file(out, layer="hydrolocations").geometry.iloc[-1]
    assert point.distance(Point(500, 20)) < 1e-3


def test_csvs_are_read_in_order_and_type_and_link_must_be_unique_across_them(reference, tmp_path):
    first = write_csv(tmp_path / "first.csv", "diversion,a,0,500,5070,X,,10,,,")
    second = write_csv(tmp_path / "second.csv", "diversion,b,5000,500,5070,X,,20,,,")
    report = ha.add_hydrolocations(reference, [first, second], tmp_path / "out.gpkg", id_offset=1000)
    assert list(report["source_file"]) == ["first.csv", "second.csv"]
    assert list(report["hl_id"]) == [1000, 1001]

    repeat = write_csv(tmp_path / "repeat.csv", "diversion,a,0,600,5070,X,,10,,,")
    with pytest.raises(ha.AdditionsValidationError, match="diversion-a"):
        ha.add_hydrolocations(reference, [first, repeat], tmp_path / "out2.gpkg")


def test_invalid_csv_stops_before_writing(reference, tmp_path):
    csv = write_csv(tmp_path / "bad.csv", "diversion,a,0,500,5070,X,,10,15,,")
    out = tmp_path / "out.gpkg"
    assert ha.main([str(reference), str(out), str(csv), "--vpuid", "14"]) == 1
    assert not out.exists()


# --- HA-05: validation, linking, measures, ids and outputs ------------------------------------

NGEN_WORKFLOW = ROOT / "ngen-workflow"
WRAPPER = NGEN_WORKFLOW / "bash" / "run-hydrolocation-addition.sh"
EXAMPLE_CSV = NGEN_WORKFLOW / "data" / "hydrolocation_addition" / "hydrolocation_additions_example.csv"
STRAWBERRY_REFERENCE = (
    NGEN_WORKFLOW / "output" / "hydrolocation_addition" / "strawberry_14060004"
    / "reference" / "reference_hydrofabric_corrected.gpkg"
)


def points_from(tmp_path, *rows):
    """Validated additions as points in the test CRS, ready for link_flowpaths."""
    additions = ha.load_all_additions([write_csv(tmp_path / "points.csv", *rows)])
    return ha.to_points(additions, CRS)


def flowpath_frame(ids, lines, frommeas=None, tomeas=None):
    return gpd.GeoDataFrame(
        {
            "id": [float(i) for i in ids],
            "frommeas": frommeas or [0.0] * len(ids),
            "tomeas": tomeas or [100.0] * len(ids),
        },
        geometry=lines,
        crs=CRS,
    )


# Validation


def test_problems_of_every_file_are_reported_together(tmp_path, reference):
    bad_vpu = write_csv(tmp_path / "bad_vpu.csv", "diversion,a,0,500,5070,X,,10,15,,")
    bad_epsg = write_csv(tmp_path / "bad_epsg.csv", "diversion,b,0,500,999999,X,,10,,,")
    with pytest.raises(ha.AdditionsValidationError) as err:
        ha.add_hydrolocations(reference, [bad_vpu, bad_epsg], tmp_path / "out.gpkg", vpuid="14")
    assert len(err.value.problems) == 2
    assert err.value.problems[0].startswith(f"{bad_vpu}: vpuid differs")
    assert err.value.problems[1].startswith(f"{bad_epsg}: unknown EPSG")
    assert not (tmp_path / "out.gpkg").exists()


def test_defaults_reach_the_layer(reference, tmp_path):
    """Empty hl_source takes the contributor; empty hl_class comes from the hl_type map."""
    csv = write_csv(tmp_path / "additions.csv", "nid,UT00001,0,500,5070,,,10,,,")
    out = tmp_path / "out.gpkg"
    ha.add_hydrolocations(reference, [csv], out, contributor="CUAHSI")
    added = gpd.read_file(out, layer="hydrolocations").iloc[-1]
    assert (added["hl_source"], added["hl_class"], added["hl_reference"]) == ("CUAHSI", "dam", "nid-UT00001")


# Linking


def test_nearest_tie_goes_to_lowest_flowpath_id(tmp_path):
    flowpaths = flowpath_frame([30, 5], [LineString([(100, 0), (0, 0)]), LineString([(100, 100), (0, 100)])])
    linked = ha.link_flowpaths(points_from(tmp_path, "diversion,a,50,50,5070,X,,,,,"), flowpaths, 1000)
    assert linked.loc[0, "flowpath_id"] == 5
    assert linked.loc[0, "link_distance_m"] == pytest.approx(50)


@pytest.mark.parametrize("y, status", [(999, "added"), (1001, "unlinked")])
def test_snap_distance_limits_nearest_linking(reference, tmp_path, y, status):
    flowpaths = gpd.read_file(reference, layer="flowpaths")
    linked = ha.link_flowpaths(points_from(tmp_path, f"diversion,a,{y},500,5070,X,,,,,"), flowpaths, 1000)
    assert linked.loc[0, "status"] == status
    assert pd.isna(linked.loc[0, "flowpath_id"]) == (status == "unlinked")


def test_supplied_flowpath_is_kept_even_when_another_is_nearer(reference, tmp_path):
    """A supplied id wins over distance; snap_meters only applies to rows without one."""
    flowpaths = gpd.read_file(reference, layer="flowpaths")
    points = points_from(tmp_path, "diversion,a,4900,500,5070,X,,10,,,")
    linked = ha.link_flowpaths(points, flowpaths, snap_meters=10)
    assert (linked.loc[0, "status"], linked.loc[0, "flowpath_id"]) == ("added", 10)
    assert linked.loc[0, "link_method"] == "supplied"
    assert linked.loc[0, "link_distance_m"] == pytest.approx(4900)


def test_link_method_records_how_the_flowpath_was_chosen(reference, tmp_path):
    """Kept for supplied ids; replaced for nearest links, since the harmonizer chose no flowpath."""
    flowpaths = gpd.read_file(reference, layer="flowpaths")
    points = points_from(
        tmp_path,
        "diversion,a,0,500,5070,X,,10,,name match,",
        "diversion,b,0,500,5070,X,,10,,,",
        "diversion,c,10,500,5070,X,,,,name match,",
    )
    linked = ha.link_flowpaths(points, flowpaths, snap_meters=100)
    assert list(linked["link_method"]) == ["name match", "supplied", "nearest within 100 m"]


def test_supplied_flowpath_outside_the_reference_is_not_replaced(reference, tmp_path):
    """Even a point lying on a reference flowpath stays unlinked when its supplied id is unknown."""
    flowpaths = gpd.read_file(reference, layer="flowpaths")
    linked = ha.link_flowpaths(points_from(tmp_path, "diversion,a,0,500,5070,X,,99,,,"), flowpaths, 1000)
    assert linked.loc[0, "status"] == "unlinked"
    assert pd.isna(linked.loc[0, "flowpath_id"])
    assert linked.loc[0, "reason"] == "flowpath_id 99 is not in the reference flowpaths"


# Measures


@pytest.mark.parametrize(
    "x, y, pathmeas",
    [
        (1000, 0, 0),      # outlet (last vertex)
        (0, 1000, 100),    # upstream end
        (0, 0, 50),        # the bend, halfway along the 2 km line
        (500, -30, 25),    # off the line: projected onto it
        (0, 1500, 100),    # beyond the upstream end: clamped
    ],
)
def test_measures_follow_the_noaa_convention(x, y, pathmeas):
    """pathmeas is percent from the outlet; reachmeas rescales it to frommeas..tomeas (20..60)."""
    flowpaths = flowpath_frame([1], [LineString([(0, 1000), (0, 0), (1000, 0)])], frommeas=[20.0], tomeas=[60.0])
    points = gpd.GeoDataFrame({"flowpath_id": [1]}, geometry=[Point(x, y)], crs=CRS)
    measures = ha.compute_measures(points, flowpaths)
    assert measures.loc[0, "pathmeas"] == pytest.approx(pathmeas)
    assert measures.loc[0, "reachmeas"] == pytest.approx(20 + 40 * pathmeas / 100)


# Ids


def test_rerun_on_own_output_continues_ids_and_reuses_pois(reference, tmp_path):
    first = write_csv(tmp_path / "first.csv", "diversion,a,5000,500,5070,X,,20,,,")
    run1 = tmp_path / "run1.gpkg"
    ha.add_hydrolocations(reference, [first], run1, id_offset=1000)

    second = write_csv(
        tmp_path / "second.csv",
        "diversion,b,5000,600,5070,X,,20,,,",  # flowpath 20 now has the community poi 1000
        "diversion,c,0,600,5070,X,,10,,,",     # flowpath 10 has the upstream poi 7
    )
    report = ha.add_hydrolocations(run1, [second], tmp_path / "run2.gpkg", id_offset=1000)
    assert list(report["hl_id"]) == [1001, 1002]
    assert list(report["poi_id"]) == [1000, 7]
    assert list(report["poi_reused"]) == [True, True]


def test_new_flowpath_shares_one_poi_across_files(reference, tmp_path):
    first = write_csv(tmp_path / "first.csv", "diversion,a,5000,500,5070,X,,20,,,")
    second = write_csv(tmp_path / "second.csv", "diversion,b,5000,600,5070,X,,20,,,")
    report = ha.add_hydrolocations(reference, [first, second], tmp_path / "out.gpkg", id_offset=1000)
    assert list(report["poi_id"]) == [1000, 1000]
    assert list(report["poi_reused"]) == [False, False]


# Outputs


@pytest.mark.parametrize(
    "hl_type, hl_link, hl_uri",
    [
        ("nwis", "09111111", "https://waterdata.usgs.gov/monitoring-location/USGS-09111111"),
        ("lid", "MBWC2", "https://water.noaa.gov/gauges/MBWC2"),
        ("rfc", "WFRC2", "https://water.noaa.gov/gauges/WFRC2"),
        ("nid", "UT10136", "https://nid.sec.usace.army.mil/#/dams/system/UT10136"),
        ("huc12", "140600040104", "https://api.water.usgs.gov/nldi/linked-data/huc12pp/140600040104?f=json"),
        ("grand", "493", None),
        ("diversion", "d1", None),
    ],
)
def test_hl_uri_follows_noaa_patterns(reference, tmp_path, hl_type, hl_link, hl_uri):
    csv = write_csv(tmp_path / "additions.csv", f"{hl_type},{hl_link},0,500,5070,X,,10,,,")
    out = tmp_path / "out.gpkg"
    ha.add_hydrolocations(reference, [csv], out)
    value = gpd.read_file(out, layer="hydrolocations")["hl_uri"].iloc[-1]
    assert value == hl_uri if hl_uri else pd.isna(value)


def test_all_unlinked_leaves_the_reference_unchanged(reference, tmp_path):
    csv = write_csv(tmp_path / "additions.csv", "diversion,far,2500,500,5070,X,,,,,")
    out = tmp_path / "out.gpkg"
    report = ha.add_hydrolocations(reference, [csv], out, snap_meters=100)

    for layer in ("flowpaths", "hydrolocations"):
        assert gpd.read_file(out, layer=layer).equals(gpd.read_file(reference, layer=layer)), layer
    assert list(pyogrio.read_dataframe(out, layer=ha.REPORT_LAYER)["status"]) == ["unlinked"]
    assert "added: 0" in ha.summary_text(report)


def test_summary_text(reference, tmp_path):
    csv = write_csv(
        tmp_path / "additions.csv",
        "diversion,a,0,500,5070,X,,10,,,",
        "diversion,far,2500,500,5070,X,,,,,",
        "nwis,09111111,5000,500,5070,X,,20,,,",
    )
    report = ha.add_hydrolocations(reference, [csv], tmp_path / "out.gpkg", snap_meters=100)
    assert ha.summary_text(report) == (
        "Hydrolocation additions: 3 submitted\n"
        "  unlinked to a flowpath (skipped): 1\n"
        "  added: 2 (poi_id reused: 1, new poi_id: 1)\n"
        "By hl_type: diversion 2 submitted, 1 added, 1 unlinked; nwis 1 submitted, 1 added"
    )


def test_cli_prints_summary_and_unlinked_rows(reference, tmp_path, capsys):
    csv = write_csv(
        tmp_path / "additions.csv",
        "diversion,a,0,500,5070,X,,10,,,",
        "diversion,far,2500,500,5070,X,,,,,",
    )
    out = tmp_path / "out.gpkg"
    assert ha.main([str(reference), str(out), str(csv), "--snap-meters", "100", "--id-offset", "1000"]) == 0
    printed = capsys.readouterr().out
    assert "Hydrolocation additions: 2 submitted" in printed
    assert "unlinked: diversion-far (additions.csv row 2): no flowpath within 100 m" in printed
    assert f"Wrote {out}" in printed


# Bash wrapper (POSIX sh, as in the container)


def run_wrapper(*args):
    env = {**os.environ, "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}"}
    return subprocess.run(["sh", str(WRAPPER), *map(str, args)], cwd=NGEN_WORKFLOW, env=env,
                          capture_output=True, text=True)


def test_wrapper_disabled_copies_the_reference(reference, tmp_path):
    out = tmp_path / "nested" / "out.gpkg"
    result = run_wrapper(reference, out, 14, "CUAHSI", 1000, 1000, "false", tmp_path / "unused.csv")
    assert result.returncode == 0, result.stderr
    assert out.read_bytes() == reference.read_bytes()


def test_wrapper_enabled_runs_the_script(reference, tmp_path):
    csv = write_csv(tmp_path / "additions.csv", "diversion,a,0,500,5070,,,10,14,,")
    out = tmp_path / "out.gpkg"
    result = run_wrapper(reference, out, 14, "My Org", 1000, 1000, "true", csv)
    assert result.returncode == 0, result.stderr
    added = gpd.read_file(out, layer="hydrolocations").iloc[-1]
    assert (added["hl_source"], added["hl_id"]) == ("My Org", 1000)


@pytest.mark.parametrize("args", [("a", "b", "14"), ("ref", "out", 14, "X", 1000, 1000, "maybe", "add.csv")])
def test_wrapper_rejects_bad_arguments(args):
    assert run_wrapper(*args).returncode == 1


# Real data


@pytest.mark.skipif(not STRAWBERRY_REFERENCE.exists(), reason="Strawberry pipeline output not available")
def test_example_csv_on_the_strawberry_reference(tmp_path):
    out = tmp_path / "out.gpkg"
    report = ha.add_hydrolocations(STRAWBERRY_REFERENCE, [EXAMPLE_CSV], out, vpuid="14")
    existing = gpd.read_file(STRAWBERRY_REFERENCE, layer="hydrolocations", ignore_geometry=True)
    flowpaths = gpd.read_file(STRAWBERRY_REFERENCE, layer="flowpaths", ignore_geometry=True).set_index("id")

    assert list(report["status"]) == ["added"] * 4
    assert list(report["hl_id"]) == list(range(ha.DEFAULT_ID_OFFSET, ha.DEFAULT_ID_OFFSET + 4))
    # Supplied flowpaths are kept; resops-493 shares the poi of the existing grand-493 on its flowpath.
    assert list(report["flowpath_id"][:2]) == [944060020, 11966111]
    grand = existing.loc[existing["hl_reference"] == "grand-493"]
    assert report.loc[0, "poi_id"] in set(grand["poi_id"])
    assert report["poi_reused"].tolist() == [True, False, False, False]
    # Measures stay within the flowpath and its reach range.
    ranges = flowpaths.loc[report["flowpath_id"].astype(float), ["frommeas", "tomeas"]].to_numpy()
    assert report["pathmeas"].between(0, 100).all()
    assert ((report["reachmeas"] >= ranges[:, 0]) & (report["reachmeas"] <= ranges[:, 1])).all()
    assert len(gpd.read_file(out, layer="hydrolocations")) == len(existing) + 4
