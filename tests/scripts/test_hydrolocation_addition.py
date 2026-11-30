"""Tests for appending hydrolocation additions to a reference hydrofabric (HA-04, HA-05, HA-07)."""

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


def test_header_only_csv_is_zero_submitted(reference, tmp_path):
    """A source with no points in the domain (HA-06) gives a header-only CSV: nothing is added."""
    out = tmp_path / "out.gpkg"
    report = ha.add_hydrolocations(reference, [write_csv(tmp_path / "empty.csv")], out, vpuid="14")
    assert report.empty and list(report.columns) == ha.REPORT_COLUMNS
    assert gpd.read_file(out, layer="hydrolocations").equals(gpd.read_file(reference, layer="hydrolocations"))
    assert pyogrio.read_dataframe(out, layer=ha.REPORT_LAYER).empty
    assert ha.summary_text(report).startswith("Hydrolocation additions: 0 submitted")
    assert ha.summary_text(report).endswith("By hl_type: none")


def test_header_only_csv_combines_with_other_files(reference, tmp_path):
    empty = write_csv(tmp_path / "empty.csv")
    rows = write_csv(tmp_path / "rows.csv", "diversion,a,0,500,5070,X,,10,,,")
    additions = ha.load_all_additions([empty, rows])
    assert list(additions["hl_reference"]) == ["diversion-a"]
    assert list(additions["source_file"]) == ["rows.csv"]


def test_header_only_csv_still_needs_the_required_columns(tmp_path):
    csv = tmp_path / "empty.csv"
    csv.write_text("hl_type,hl_link\n")
    with pytest.raises(ha.AdditionsValidationError, match="missing required columns"):
        ha.load_all_additions([csv])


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
        "diversion,b,5000,800,5070,X,,20,,,",  # flowpath 20 now has the community poi 1000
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
        "  already in the hydrofabric (skipped): 0\n"
        "    by hl_reference: 0 | by mapped id: 0 | by location + class: 0\n"
        "  unlinked to a flowpath (skipped): 1\n"
        "  added: 2 (poi_id reused: 1, new poi_id: 1)\n"
        "By hl_type: diversion 2 submitted, 0 already available, 1 added, 1 unlinked; "
        "nwis 1 submitted, 0 already available, 1 added"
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


WRAPPER_DUPLICATES = (100, "resops=grand")  # duplicate_distance_m, equivalent_hl_types


def run_wrapper(*args):
    env = {**os.environ, "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}"}
    return subprocess.run(["sh", str(WRAPPER), *map(str, args)], cwd=NGEN_WORKFLOW, env=env,
                          capture_output=True, text=True)


def test_wrapper_disabled_copies_the_reference(reference, tmp_path):
    out = tmp_path / "nested" / "out.gpkg"
    result = run_wrapper(reference, out, 14, "CUAHSI", 1000, 1000, *WRAPPER_DUPLICATES, "false", tmp_path / "unused.csv")
    assert result.returncode == 0, result.stderr
    assert out.read_bytes() == reference.read_bytes()


def test_wrapper_enabled_runs_the_script(reference, tmp_path):
    csv = write_csv(tmp_path / "additions.csv", "diversion,a,0,500,5070,,,10,14,,")
    out = tmp_path / "out.gpkg"
    result = run_wrapper(reference, out, 14, "My Org", 1000, 1000, *WRAPPER_DUPLICATES, "true", csv)
    assert result.returncode == 0, result.stderr
    added = gpd.read_file(out, layer="hydrolocations").iloc[-1]
    assert (added["hl_source"], added["hl_id"]) == ("My Org", 1000)


@pytest.mark.parametrize(
    "args",
    [("a", "b", "14"), ("ref", "out", 14, "X", 1000, 1000, *WRAPPER_DUPLICATES, "maybe", "add.csv")],
)
def test_wrapper_rejects_bad_arguments(args):
    assert run_wrapper(*args).returncode == 1


# Real data


@pytest.mark.skipif(not STRAWBERRY_REFERENCE.exists(), reason="Strawberry pipeline output not available")
def test_example_csv_on_the_strawberry_reference(tmp_path):
    out = tmp_path / "out.gpkg"
    report = ha.add_hydrolocations(STRAWBERRY_REFERENCE, [EXAMPLE_CSV], out, vpuid="14")
    existing = gpd.read_file(STRAWBERRY_REFERENCE, layer="hydrolocations", ignore_geometry=True)
    flowpaths = gpd.read_file(STRAWBERRY_REFERENCE, layer="flowpaths", ignore_geometry=True).set_index("id")

    # resops-493 is the existing grand-493 (ResOps DAM_ID = GRanD id): skipped, with no ids.
    assert list(report["status"]) == ["duplicate"] + ["added"] * 3
    grand = existing.loc[existing["hl_reference"] == "grand-493"].iloc[0]
    assert (report.loc[0, "duplicate_rule"], report.loc[0, "matched_hl_reference"]) == ("mapped id", "grand-493")
    assert report.loc[0, "matched_hl_id"] == grand["hl_id"]
    assert report.loc[0, ["hl_id", "poi_id"]].isna().all()
    assert list(report["hl_id"][1:]) == list(range(ha.DEFAULT_ID_OFFSET, ha.DEFAULT_ID_OFFSET + 3))
    # Supplied flowpaths are kept.
    assert list(report["flowpath_id"][:2]) == [944060020, 11966111]
    assert report["poi_reused"][1:].tolist() == [False, False, False]
    # Measures stay within the flowpath and its reach range.
    added = report[report["status"] == "added"]
    ranges = flowpaths.loc[added["flowpath_id"].astype(float), ["frommeas", "tomeas"]].to_numpy()
    assert added["pathmeas"].between(0, 100).all()
    assert ((added["reachmeas"] >= ranges[:, 0]) & (added["reachmeas"] <= ranges[:, 1])).all()
    assert len(gpd.read_file(out, layer="hydrolocations")) == len(existing) + 3
    assert "by mapped id (grand): 1" in ha.summary_text(report)


# --- HA-07: duplicate detection against existing hydrolocations --------------------------------


def add_existing(path, *rows):
    """Append (hl_type, hl_link, hl_class, flowpath_id, hl_id, x, y) rows to the reference layer.

    Rows share the poi_id already on their flowpath (one poi per flowpath), else 100 + flowpath_id.
    """
    layer = gpd.read_file(path, layer="hydrolocations")
    pois = dict(zip(layer["flowpath_id"], layer["poi_id"]))
    poi_ids = [pois.setdefault(float(r[3]), 100 + r[3]) for r in rows]
    new = gpd.GeoDataFrame(
        {
            "flowpath_id": [float(r[3]) for r in rows], "poi_id": pd.array(poi_ids, dtype="int32"),
            "hl_id": pd.array([r[4] for r in rows], dtype="int32"), "hl_link": [r[1] for r in rows],
            "hl_type": [r[0] for r in rows], "hl_reference": [f"{r[0]}-{r[1]}" for r in rows],
            "hl_class": [r[2] for r in rows], "hl_source": ["NOAA"] * len(rows), "hl_uri": [None] * len(rows),
            "pathmeas": [0.0] * len(rows), "reachmeas": [0.0] * len(rows),
        },
        geometry=[Point(r[5], r[6]) for r in rows],
        crs=CRS,
    ).astype({c: layer[c].dtype for c in layer.columns if c != "geometry"})
    pd.concat([layer, new], ignore_index=True).to_file(path, layer="hydrolocations")
    return path


def test_same_hl_reference_is_skipped(reference, tmp_path):
    csv = write_csv(
        tmp_path / "additions.csv",
        "nwis,09000000,5000,900,5070,X,,20,,,existing nwis-09000000 even though linked elsewhere",
        "nwis,09111111,0,500,5070,X,,10,,,new gage",
    )
    out = tmp_path / "out.gpkg"
    report = ha.add_hydrolocations(reference, [csv], out, id_offset=1000)

    assert list(report["status"]) == ["duplicate", "added"]
    row = report.loc[0]
    assert (row["duplicate_rule"], row["matched_hl_id"], row["matched_hl_reference"]) == (
        "hl_reference", 3, "nwis-09000000"
    )
    assert row["reason"] == "already in the hydrofabric as nwis-09000000 (hl_id 3), by hl_reference"
    # Skipped rows use no ids, and only the new gage is appended.
    assert pd.isna(row["hl_id"]) and report.loc[1, "hl_id"] == 1000
    assert list(gpd.read_file(out, layer="hydrolocations")["hl_reference"]) == ["nwis-09000000", "nwis-09111111"]
    assert report.loc[1, ["duplicate_rule", "matched_hl_id", "matched_hl_reference"]].isna().all()


def test_mapped_id_matches_an_equivalent_hl_type(reference, tmp_path):
    add_existing(reference, ("grand", "493", "dam", 20, 50, 500, 5000), ("lakeparm", "777", "waterbody", 20, 51, 0, 5000))
    csv = write_csv(
        tmp_path / "additions.csv",
        "resops,493,5000,800,5070,X,,20,,,ResOps DAM_ID = GRanD id",
        "lake,777,5000,400,5070,X,,20,,,NWS lake = lakeparm COMID",
        "resops,494,5000,500,5070,X,,20,,,no grand-494",
    )
    report = ha.add_hydrolocations(reference, [csv], tmp_path / "out.gpkg", id_offset=1000)
    assert list(report["status"]) == ["duplicate", "duplicate", "added"]
    assert list(report["duplicate_rule"][:2]) == ["mapped id", "mapped id"]
    assert list(report["matched_hl_reference"][:2]) == ["grand-493", "lakeparm-777"]
    assert list(report["matched_hl_id"][:2]) == [50, 51]
    assert "by mapped id (grand, lakeparm): 2" in ha.summary_text(report)

    # Without the mapping, ids of different types are different features.
    report = ha.add_hydrolocations(reference, [csv], tmp_path / "out2.gpkg", equivalent_hl_types="")
    assert list(report["status"]) == ["added"] * 3


@pytest.mark.parametrize(
    "row, status",
    [
        ("nid,UT1,0,60,5070,X,dam,10,,,", "duplicate"),           # 60 m from the dam, same class
        ("nid,UT1,0,140,5070,X,dam,10,,,", "added"),              # beyond 100 m
        ("nid,UT1,0,60,5070,X,bridge,10,,,", "added"),            # other class
        ("nid,UT1,5000,60,5070,X,dam,20,,,", "added"),            # other flowpath
    ],
)
def test_location_and_class_within_the_duplicate_distance(reference, tmp_path, row, status):
    add_existing(reference, ("grand", "1", "dam", 10, 50, 0, 0))
    report = ha.add_hydrolocations(reference, [write_csv(tmp_path / "a.csv", row)], tmp_path / "out.gpkg",
                                   duplicate_distance_m=100)
    assert report.loc[0, "status"] == status
    if status == "duplicate":
        assert (report.loc[0, "duplicate_rule"], report.loc[0, "matched_hl_id"]) == ("location + class", 50)
        assert report.loc[0, "reason"].endswith("by location + class (60 m apart)")


def test_location_rule_picks_the_nearest_match(reference, tmp_path):
    add_existing(reference, ("grand", "1", "dam", 10, 50, 0, 0), ("grand", "2", "dam", 10, 51, 100, 0))
    csv = write_csv(tmp_path / "a.csv", "nid,UT1,0,70,5070,X,,10,,,")
    report = ha.add_hydrolocations(reference, [csv], tmp_path / "out.gpkg", duplicate_distance_m=100)
    assert report.loc[0, "matched_hl_id"] == 51


def test_rules_are_applied_in_order(reference, tmp_path):
    """A row matching several rules is reported under the strongest one."""
    add_existing(reference, ("grand", "493", "reservoir", 10, 50, 0, 10), ("resops", "493", "reservoir", 20, 60, 0, 5000))
    csv = write_csv(tmp_path / "a.csv", "resops,493,0,10,5070,X,,10,,,")
    report = ha.add_hydrolocations(reference, [csv], tmp_path / "out.gpkg")
    assert (report.loc[0, "duplicate_rule"], report.loc[0, "matched_hl_id"]) == ("hl_reference", 60)


def test_id_rules_also_catch_unlinked_rows(reference, tmp_path):
    """A feature that is already present is reported as such, not as unlinked; the location rule
    needs a flowpath, so it does not apply to unlinked rows."""
    csv = write_csv(
        tmp_path / "a.csv",
        "nwis,09000000,2500,500,5070,X,,,,,far from any flowpath",
        "nwis,09222222,2500,500,5070,X,,,,,",
    )
    report = ha.add_hydrolocations(reference, [csv], tmp_path / "out.gpkg", snap_meters=100)
    assert list(report["status"]) == ["duplicate", "unlinked"]


def test_rerun_on_own_output_skips_the_previous_additions(reference, tmp_path):
    csv = write_csv(tmp_path / "a.csv", "diversion,a,5000,500,5070,X,,20,,,")
    run1, run2 = tmp_path / "run1.gpkg", tmp_path / "run2.gpkg"
    ha.add_hydrolocations(reference, [csv], run1, id_offset=1000)
    report = ha.add_hydrolocations(run1, [csv], run2, id_offset=1000)
    assert (report.loc[0, "status"], report.loc[0, "matched_hl_id"]) == ("duplicate", 1000)
    assert len(gpd.read_file(run2, layer="hydrolocations")) == len(gpd.read_file(run1, layer="hydrolocations"))


def test_summary_counts_duplicates_by_rule_and_type(reference, tmp_path):
    add_existing(reference, ("grand", "493", "dam", 20, 50, 500, 5000))
    csv = write_csv(
        tmp_path / "a.csv",
        "nwis,09000000,0,0,5070,X,,10,,,",
        "resops,493,5000,500,5070,X,,20,,,",
        "nid,UT1,5000,520,5070,X,,20,,,",
        "diversion,a,0,500,5070,X,,10,,,",
        "diversion,far,2500,500,5070,X,,,,,",
    )
    report = ha.add_hydrolocations(reference, [csv], tmp_path / "out.gpkg", snap_meters=100)
    assert ha.summary_text(report) == (
        "Hydrolocation additions: 5 submitted\n"
        "  already in the hydrofabric (skipped): 3\n"
        "    by hl_reference: 1 | by mapped id (grand): 1 | by location + class: 1\n"
        "  unlinked to a flowpath (skipped): 1\n"
        "  added: 1 (poi_id reused: 1, new poi_id: 0)\n"
        "By hl_type: diversion 2 submitted, 0 already available, 1 added, 1 unlinked; "
        "nid 1 submitted, 1 already available, 0 added; "
        "nwis 1 submitted, 1 already available, 0 added; "
        "resops 1 submitted, 1 already available, 0 added"
    )


def test_report_layer_stores_the_match(reference, tmp_path):
    csv = write_csv(tmp_path / "a.csv", "nwis,09000000,0,0,5070,X,,10,,,")
    out = tmp_path / "out.gpkg"
    ha.add_hydrolocations(reference, [csv], out)
    stored = pyogrio.read_dataframe(out, layer=ha.REPORT_LAYER)
    assert list(stored.columns) == ha.REPORT_COLUMNS
    assert (stored.loc[0, "status"], stored.loc[0, "matched_hl_id"], stored.loc[0, "duplicate_rule"]) == (
        "duplicate", 3, "hl_reference"
    )


def test_cli_prints_duplicates_and_accepts_the_settings(reference, tmp_path, capsys):
    add_existing(reference, ("grand", "493", "dam", 20, 50, 500, 5000))
    csv = write_csv(tmp_path / "a.csv", "resops,493,5000,500,5070,X,,20,,,")
    args = [str(reference), str(tmp_path / "out.gpkg"), str(csv)]
    assert ha.main([*args, "--equivalent-hl-types", "resops=grand"]) == 0
    printed = capsys.readouterr().out
    assert "already available: resops-493 (a.csv row 1): already in the hydrofabric as grand-493" in printed
    assert ha.main([*args, "--equivalent-hl-types", "", "--duplicate-distance-m", "0"]) == 0
    assert "added: 1" in capsys.readouterr().out


@pytest.mark.parametrize(
    "text, expected",
    [
        ("resops=grand,lake=lakeparm", {"resops": {"grand"}, "grand": {"resops"}, "lake": {"lakeparm"}, "lakeparm": {"lake"}}),
        (" a = b , b=c ", {"a": {"b"}, "b": {"a", "c"}, "c": {"b"}}),
        ("", {}),
        (None, {}),
    ],
)
def test_parse_equivalent_hl_types(text, expected):
    assert ha.parse_equivalent_hl_types(text) == expected


def test_parse_equivalent_hl_types_rejects_single_types():
    with pytest.raises(ValueError, match="at least two"):
        ha.parse_equivalent_hl_types("resops")
