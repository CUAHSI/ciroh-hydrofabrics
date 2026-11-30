"""Tests for the hydrolocation_attributes stage script (HA-10, hydrolocation_attributes.py)."""

import importlib.util
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pyogrio
import pytest
from shapely.geometry import Point

ROOT = Path(__file__).resolve().parents[2]
PYTHON_DIR = ROOT / "ngen-workflow" / "Python"
sys.path.insert(0, str(PYTHON_DIR))  # the script imports water_management


def _load(name):
    spec = importlib.util.spec_from_file_location(name, PYTHON_DIR / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


hattr = _load("hydrolocation_attributes")

CRS = "EPSG:5070"


def write(df, path, layer):
    pyogrio.write_dataframe(df, path, layer=layer, driver="GPKG", append=path.exists())


def points(refs):
    return gpd.GeoDataFrame(
        {"hl_reference": refs}, geometry=[Point(i, i) for i in range(len(refs))], crs=CRS
    )


@pytest.fixture
def inputs(tmp_path):
    """A reconciled base (no hl_class), a reference with classes and an additions report, and a
    water-management attributes gpkg with an added diversion, a duplicate reservoir, an unlinked
    diversion, the USGS table and provenance."""
    base = tmp_path / "ngen_hydrofabric_reconciled_base.gpkg"
    final_hl = points(["grand-1", "diversion-a", "nwis-2"])
    final_hl["nex_id"] = ["nex-1", None, "nex-2"]
    write(final_hl, base, "hydrolocations")
    write(pd.DataFrame({"id": ["nex-1", "nex-2"], "poi_id": [1, 2]}), base, "nexus")

    reference = tmp_path / "reference_hydrofabric_hydrolocations.gpkg"
    ref_hl = points(["grand-1", "diversion-a", "nwis-2", "outside-9"])
    ref_hl["hl_class"] = ["dam", "diversion", "gage", "bridge"]
    write(ref_hl, reference, "hydrolocations")
    write(pd.DataFrame({
        "hl_reference": ["diversion-a", "resops-1", "diversion-b"],
        "status": ["added", "duplicate", "unlinked"],
        "matched_hl_reference": [None, "grand-1", None],
    }), reference, "hydrolocation_additions_report")

    attributes = tmp_path / "water_management_attributes.gpkg"
    write(pd.DataFrame({"hl_reference": ["diversion-a", "diversion-b"], "WDID": ["a", "b"]}),
          attributes, "diversion_attributes")
    write(pd.DataFrame({"hl_reference": ["resops-1"], "DAM_ID": [1]}), attributes, "reservoir_attributes")
    write(pd.DataFrame({"id": [11], "gnis_name": ["Creek"]}), attributes, "usgs_flowpath_attributes")
    write(pd.DataFrame({"item": ["diversion_attributes"], "source": ["WaDE"], "note": ["n"]}),
          attributes, "provenance")
    return base, reference, attributes, tmp_path / "ngen_hydrofabric_reconciled.gpkg"


def layers(path):
    return {name for name, _ in pyogrio.list_layers(path)}


def read(path, layer):
    return pyogrio.read_dataframe(path, layer=layer, read_geometry=False)


def test_output_is_the_base_plus_attribute_tables(inputs):
    base, reference, attributes, out = inputs
    assert hattr.main([str(base), str(reference), str(out), str(attributes)]) == 0
    assert layers(out) == layers(base) | {
        "diversion_attributes", "reservoir_attributes", "hydrolocation_classes", "hydrolocation_provenance",
    }
    # usgs_flowpath_attributes is keyed by reference COMID, not ngen ids, so it is left out.
    for layer in layers(base):
        pd.testing.assert_frame_equal(read(out, layer), read(base, layer))


def test_rows_link_to_the_hydrolocation_that_represents_them(inputs):
    """Added rows link to themselves, duplicates to the matched existing hydrolocation, and rows
    without a hydrolocation in the fabric get no link."""
    base, reference, attributes, out = inputs
    hattr.main([str(base), str(reference), str(out), str(attributes)])
    diversions = read(out, "diversion_attributes")
    assert list(diversions.columns[:2]) == ["hl_reference", "fabric_hl_reference"]
    links = dict(zip(diversions["hl_reference"], diversions["fabric_hl_reference"]))
    assert links["diversion-a"] == "diversion-a"
    assert pd.isna(links["diversion-b"])  # NULL in the gpkg
    assert read(out, "reservoir_attributes")["fabric_hl_reference"].tolist() == ["grand-1"]
    assert read(out, "diversion_attributes")["WDID"].tolist() == ["a", "b"]


def test_classes_cover_the_final_hydrolocations(inputs):
    base, reference, attributes, out = inputs
    hattr.main([str(base), str(reference), str(out), str(attributes)])
    classes = read(out, "hydrolocation_classes")
    assert list(classes.columns) == ["hl_reference", "hl_class"]
    assert dict(zip(classes["hl_reference"], classes["hl_class"])) == {
        "grand-1": "dam", "diversion-a": "diversion", "nwis-2": "gage",
    }


def test_provenance_names_the_harmonizer_and_the_stage(inputs):
    base, reference, attributes, out = inputs
    hattr.main([str(base), str(reference), str(out), str(attributes)])
    provenance = read(out, "hydrolocation_provenance")
    assert list(provenance.columns) == ["harmonizer", "item", "source", "note"]
    assert set(provenance["harmonizer"]) == {"water_management", "hydrolocation_attributes"}
    assert {"fabric_hl_reference", "hydrolocation_classes"} <= set(provenance["item"])
    # tables left out are named, with the file that still holds them
    usgs = provenance[provenance["item"] == "usgs_flowpath_attributes"]
    assert usgs["source"].tolist() == ["water_management_attributes.gpkg"]


def test_skipped_harmonizer_and_no_report_still_write_the_tables(tmp_path, inputs):
    """water_management.enabled: false gives tables with only hl_reference; hydrolocation_addition
    disabled gives a reference without a report. The same layers are written, empty."""
    base, _, _, out = inputs
    reference = tmp_path / "plain_reference.gpkg"
    ref_hl = points(["grand-1", "diversion-a", "nwis-2"])
    ref_hl["hl_class"] = ["dam", "diversion", "gage"]
    write(ref_hl, reference, "hydrolocations")
    skipped = tmp_path / "skipped" / "water_management_attributes.gpkg"
    skipped.parent.mkdir()
    empty = pd.DataFrame({"hl_reference": pd.Series(dtype=str)})
    write(empty, skipped, "diversion_attributes")
    write(empty, skipped, "reservoir_attributes")
    write(pd.DataFrame({"item": ["water_management"], "source": ["skipped"], "note": ["off"]}),
          skipped, "provenance")

    assert hattr.main([str(base), str(reference), str(out), str(skipped)]) == 0
    for layer in ("diversion_attributes", "reservoir_attributes"):
        table = read(out, layer)
        assert table.empty and list(table.columns) == ["hl_reference", "fabric_hl_reference"]
    assert "skipped" in read(out, "hydrolocation_provenance")["source"].tolist()


def test_rejects_bad_arguments(tmp_path, inputs):
    base, reference, attributes, out = inputs
    with pytest.raises(SystemExit):
        hattr.main([str(base), str(reference), str(base), str(attributes)])  # output == input
    renamed = tmp_path / "attrs.gpkg"
    renamed.write_bytes(attributes.read_bytes())
    with pytest.raises(SystemExit):
        hattr.main([str(base), str(reference), str(out), str(renamed)])  # not <harmonizer>_attributes.gpkg
    other = tmp_path / "other"
    other.mkdir()
    clash = other / "other_attributes.gpkg"
    clash.write_bytes(attributes.read_bytes())
    with pytest.raises(SystemExit):
        hattr.main([str(base), str(reference), str(out), str(attributes), str(clash)])  # same table names
