"""Tests for hydrolocation id allocation (HA-03)."""

import importlib.util
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "ngen-workflow" / "Python" / "hydrolocation_ids.py"
spec = importlib.util.spec_from_file_location("hydrolocation_ids", SCRIPT)
assert spec is not None and spec.loader is not None
ids = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ids)

STRAWBERRY_REFERENCE = (
    ROOT / "ngen-workflow" / "output" / "hydrolocation_addition" / "strawberry_14060004"
    / "reference" / "reference_hydrofabric_corrected.gpkg"
)


@pytest.fixture
def existing():
    """Two upstream flowpaths with POIs; flowpath 10 has two hydrolocations sharing poi 500."""
    return pd.DataFrame({"flowpath_id": [10.0, 10.0, 20.0], "poi_id": [500, 500, 600], "hl_id": [7, 8, 9]})


def test_new_ids_start_at_offset_and_follow_row_order(existing):
    additions = pd.DataFrame({"flowpath_id": [30, 40, 30]})
    out = ids.assign_ids(additions, existing, offset=1000)
    assert out["hl_id"].tolist() == [1000, 1001, 1002]
    # Same flowpath -> same new poi_id; numbered by first appearance.
    assert out["poi_id"].tolist() == [1000, 1001, 1000]
    assert not out["poi_reused"].any()


def test_existing_poi_is_reused_per_flowpath(existing):
    additions = pd.DataFrame({"flowpath_id": [20, 10, 30]})
    out = ids.assign_ids(additions, existing, offset=1000)
    assert out["poi_id"].tolist() == [600, 500, 1000]
    assert out["poi_reused"].tolist() == [True, True, False]


def test_numbering_continues_after_existing_community_ids(existing):
    with_community = pd.concat(
        [existing, pd.DataFrame({"flowpath_id": [50.0], "poi_id": [1004], "hl_id": [1007]})]
    )
    out = ids.assign_ids(pd.DataFrame({"flowpath_id": [60, 50]}), with_community, offset=1000)
    assert out["hl_id"].tolist() == [1008, 1009]
    assert out["poi_id"].tolist() == [1005, 1004]


def test_default_offset_clears_upstream_ids(existing):
    out = ids.assign_ids(pd.DataFrame({"flowpath_id": [30]}), existing)
    assert out["hl_id"].iloc[0] == ids.DEFAULT_ID_OFFSET == out["poi_id"].iloc[0]


def test_one_poi_per_flowpath_is_enforced_on_input():
    bad = pd.DataFrame({"flowpath_id": [10.0, 10.0], "poi_id": [1, 2], "hl_id": [1, 2]})
    with pytest.raises(ValueError, match="more than one poi_id on flowpaths: 10"):
        ids.assign_ids(pd.DataFrame({"flowpath_id": [10]}), bad)


def test_unlinked_rows_are_rejected(existing):
    with pytest.raises(ValueError, match="needs a flowpath_id"):
        ids.assign_ids(pd.DataFrame({"flowpath_id": [30, None]}), existing)


@pytest.mark.parametrize("offset", [0, -1, ids.INT32_MAX + 1])
def test_offset_must_be_a_positive_int32(existing, offset):
    with pytest.raises(ValueError, match="offset"):
        ids.assign_ids(pd.DataFrame({"flowpath_id": [30]}), existing, offset=offset)


def test_ids_must_fit_int32(existing):
    with pytest.raises(ValueError, match="exceed int32"):
        ids.assign_ids(pd.DataFrame({"flowpath_id": [30, 40]}), existing, offset=ids.INT32_MAX)


def test_empty_additions(existing):
    out = ids.assign_ids(pd.DataFrame({"flowpath_id": pd.Series([], dtype="Int64")}), existing)
    assert out.empty and {"hl_id", "poi_id", "poi_reused"} <= set(out.columns)


@pytest.mark.skipif(not STRAWBERRY_REFERENCE.exists(), reason="Strawberry pipeline output not available")
def test_rules_hold_on_noaa_reference_hydrolocations():
    """NOAA hydrolocations already follow one poi per flowpath, and all ids are below the offset."""
    import geopandas as gpd

    existing = gpd.read_file(STRAWBERRY_REFERENCE, layer="hydrolocations", ignore_geometry=True)
    lookup = ids.flowpath_poi_lookup(existing)
    assert lookup.index.is_unique
    assert existing[["hl_id", "poi_id"]].max().max() < ids.DEFAULT_ID_OFFSET

    on_known = int(lookup.index[0])
    out = ids.assign_ids(pd.DataFrame({"flowpath_id": [on_known]}), existing)
    assert out["poi_id"].iloc[0] == lookup.loc[on_known]
