"""Tests for the hydrolocation_additions.csv schema validator (HA-02)."""

import importlib.util
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "ngen-workflow" / "Python" / "hydrolocation_additions_schema.py"
EXAMPLE = ROOT / "ngen-workflow" / "data" / "hydrolocation_addition" / "hydrolocation_additions_example.csv"
spec = importlib.util.spec_from_file_location("hydrolocation_additions_schema", SCRIPT)
assert spec is not None and spec.loader is not None
schema = importlib.util.module_from_spec(spec)
spec.loader.exec_module(schema)

HEADER = "hl_type,hl_link,latitude,longitude,epsg"


def write(tmp_path, text, name="additions.csv"):
    path = tmp_path / name
    path.write_text(text)
    return path


def problems_for(tmp_path, text, vpuid=None):
    return schema.find_problems(schema.read_additions(write(tmp_path, text)), vpuid=vpuid)


def test_example_csv_is_valid():
    table = schema.load_additions(EXAMPLE, vpuid="14", contributor="CUAHSI")
    assert list(table.columns) == schema.NORMALIZED_COLUMNS
    assert len(table) == 4
    assert set(table["hl_type"]) == {"resops", "diversion"}


def test_minimal_row_is_normalized(tmp_path):
    path = write(tmp_path, f"# comment line\n{HEADER}\nnwis, 09287000 ,40.3,-111.0,4326\n")
    table = schema.load_additions(path, contributor="Me")
    row = table.iloc[0]
    assert row["hl_link"] == "09287000"  # leading zero kept, whitespace trimmed
    assert row["hl_reference"] == "nwis-09287000"
    assert row["hl_class"] == "gage"
    assert row["hl_source"] == "Me"
    assert row["epsg"] == 4326
    assert pd.isna(row["flowpath_id"])


def test_given_values_override_defaults(tmp_path):
    path = write(
        tmp_path,
        f"{HEADER},hl_source,hl_class,flowpath_id\nnwis,1,40,-111,4326,USGS,dam,11964737\n",
    )
    row = schema.load_additions(path, contributor="Me").iloc[0]
    assert (row["hl_source"], row["hl_class"], row["flowpath_id"]) == ("USGS", "dam", 11964737)


def test_missing_required_columns(tmp_path):
    problems = problems_for(tmp_path, "hl_type,hl_link,lat,longitude,epsg\nnwis,1,40,-111,4326\n")
    assert any("unknown columns: lat" in p for p in problems)
    assert any("missing required columns: latitude" in p for p in problems)


def test_unknown_optional_column_is_an_error(tmp_path):
    problems = problems_for(tmp_path, f"{HEADER},flowpathid\nnwis,1,40,-111,4326,123\n")
    assert problems == [f"unknown columns: flowpathid (allowed: {', '.join(schema.ALL_COLUMNS)})"]


def test_empty_required_value(tmp_path):
    problems = problems_for(tmp_path, f"{HEADER}\nnwis,1,40,-111,4326\nnwis,,40,-111,4326\n")
    assert problems == ["hl_link is empty in row 2"]


def test_no_rows(tmp_path):
    assert problems_for(tmp_path, f"{HEADER}\n") == ["no rows"]


@pytest.mark.parametrize("hl_type", ["usgs-gage", "NWIS", "my type"])
def test_hl_type_token_rule(tmp_path, hl_type):
    problems = problems_for(tmp_path, f"{HEADER}\n{hl_type},1,40,-111,4326\n")
    assert len(problems) == 1 and problems[0].startswith("hl_type must be lowercase")


def test_hl_class_token_rule(tmp_path):
    problems = problems_for(tmp_path, f"{HEADER},hl_class\nnwis,1,40,-111,4326,Gage\n")
    assert len(problems) == 1 and problems[0].startswith("hl_class must be lowercase")


def test_duplicate_type_and_link(tmp_path):
    text = f"{HEADER}\nnwis,1,40,-111,4326\nnwis,1,41,-111,4326\nnid,1,40,-111,4326\n"
    assert problems_for(tmp_path, text) == ["(hl_type, hl_link) is not unique: nwis-1"]


def test_non_numeric_coordinates(tmp_path):
    problems = problems_for(tmp_path, f"{HEADER}\nnwis,1,north,-111,4326\n")
    assert problems == ["latitude is not a number in row 1"]


def test_unknown_epsg(tmp_path):
    problems = problems_for(tmp_path, f"{HEADER}\nnwis,1,40,-111,999999\nnwis,2,40,-111,abc\n")
    assert problems == ["unknown EPSG codes: 999999, abc"]


def test_geographic_range_checked_only_for_geographic_crs(tmp_path):
    text = f"{HEADER}\nnwis,1,95,-111,4326\nnwis,2,2001160.9,-1213837.6,5070\n"
    assert problems_for(tmp_path, text) == ["latitude/longitude out of range in row 1"]


@pytest.mark.parametrize("value, ok", [("11964737", True), ("11964737.0", True), ("0", False), ("-5", False), ("abc", False)])
def test_flowpath_id_must_be_positive_integer(tmp_path, value, ok):
    problems = problems_for(tmp_path, f"{HEADER},flowpath_id\nnwis,1,40,-111,4326,{value}\n")
    assert (problems == []) is ok


def test_vpuid_must_match_pipeline(tmp_path):
    text = f"{HEADER},vpuid\nnwis,1,40,-111,4326,14\nnwis,2,40,-111,4326,15\nnwis,3,40,-111,4326,\n"
    assert problems_for(tmp_path, text, vpuid="14") == ["vpuid differs from the pipeline VPU 14 in row 2"]
    assert problems_for(tmp_path, text) == []


def test_unmapped_hl_type_requires_hl_class(tmp_path):
    path = write(tmp_path, f"{HEADER}\nmytype,493,40,-111,4326\n")
    with pytest.raises(schema.AdditionsValidationError, match="no default class \\(mytype\\)"):
        schema.load_additions(path)
    table = schema.load_additions(path, hl_class_map={"mytype": "reservoir"})
    assert table.iloc[0]["hl_class"] == "reservoir"


def test_load_reports_all_problems(tmp_path):
    path = write(tmp_path, f"{HEADER}\nUSGS,1,95,-111,4326\nUSGS,1,40,-111,4326\n")
    with pytest.raises(schema.AdditionsValidationError) as err:
        schema.load_additions(path)
    assert len(err.value.problems) == 3


def test_cli_exit_codes_and_output(tmp_path, capsys):
    out = tmp_path / "normalized.csv"
    assert schema.main([str(EXAMPLE), "--vpuid", "14", "--output", str(out)]) == 0
    assert "4 valid rows (diversion 3, resops 1)" in capsys.readouterr().out
    assert list(pd.read_csv(out).columns) == schema.NORMALIZED_COLUMNS

    assert schema.main([str(EXAMPLE), "--vpuid", "15"]) == 1
    assert "vpuid differs" in capsys.readouterr().err
