#!/usr/bin/env python3
"""Validate and normalize a hydrolocation_additions.csv contribution table.

The table lists user-supplied points of interest that the hydrolocation-addition pipeline appends
to the NOAA reference `hydrolocations` layer. Its columns mirror the community
`06-hydrolocations` issue template (see ngen-workflow/data/hydrolocation_addition/README.md and
docs/specs/hydrolocation-addition-spec.md, section 3.2).

Usage:
    python hydrolocation_additions_schema.py <csv> [--vpuid 14] [--contributor NAME] [--output OUT]
"""

from __future__ import annotations

import argparse
import numbers
import re
import sys
from pathlib import Path

import pandas as pd
from pyproj import CRS
from pyproj.exceptions import CRSError

REQUIRED_COLUMNS = ["hl_type", "hl_link", "latitude", "longitude", "epsg"]
OPTIONAL_COLUMNS = [
    "hl_source",
    "hl_class",
    "flowpath_id",
    "vpuid",
    "link_method",
    "description",
]
ALL_COLUMNS = REQUIRED_COLUMNS + OPTIONAL_COLUMNS

# Column order of the normalized table; hl_reference is derived from hl_type and hl_link.
NORMALIZED_COLUMNS = ["hl_type", "hl_link", "hl_reference"] + ALL_COLUMNS[2:]

# Problem reported for a table with valid columns but no data rows. The pipeline loader
# (hydrolocation_addition.load_all_additions) accepts such a table as 0 submitted.
NO_ROWS = "no rows"

# hl_type is the prefix of NOAA hl_reference (`<hl_type>-<hl_link>`), so it must not contain "-".
TOKEN_PATTERN = re.compile(r"^[a-z0-9_]+$")

# hl_type -> hl_class pairs used by the NOAA v2.2 hydrolocations layer (VPU 14), plus `resops`
# (official NextGen v2.2 type for ResOpsUS dams) and the water-management `diversion` type. Rows whose hl_type is not listed here must
# give hl_class explicitly.
DEFAULT_HL_CLASS = {
    "grand": "dam",
    "hilarri": "power",
    "huc12": "watershed",
    "lake": "waterbody",
    "lakeparm": "waterbody",
    "lid": "gage",
    "nbi": "bridge",
    "nid": "dam",
    "nwis": "gage",
    "reservoir": "reservoir",
    "rfc": "gage",
    "te": "power",
    "term": "model",
    "wbout": "waterbody",
    "resops": "reservoir",
    "diversion": "diversion",
}


class AdditionsValidationError(ValueError):
    """Raised when an additions table has one or more problems; `problems` lists them all."""

    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("\n".join(problems))


def read_additions(path: Path | str) -> pd.DataFrame:
    """Read an additions CSV with every value as text, so ids such as `09287000` keep leading zeros.

    Lines starting with `#` are comments; surrounding whitespace is stripped and empty cells
    become missing values.
    """
    df = pd.read_csv(path, comment="#", dtype=str, keep_default_na=False, skipinitialspace=True)
    df.columns = [c.strip() for c in df.columns]
    return df.apply(lambda col: col.str.strip()).replace("", pd.NA)


def _row_label(index) -> str:
    """1-based data-row number, not counting the header or `#` comment lines."""
    return f"row {index + 1}" if isinstance(index, numbers.Integral) else f"row {index}"


def _invalid_rows(mask: pd.Series) -> str:
    return ", ".join(_row_label(i) for i in mask[mask].index)


def find_problems(df: pd.DataFrame, vpuid: str | None = None) -> list[str]:
    """Return every schema problem in `df` (empty list when valid).

    Checks column names, required values, value formats, uniqueness of (hl_type, hl_link),
    EPSG codes and coordinate ranges, and that `vpuid` (when given) matches the pipeline VPU.
    """
    problems = []

    unknown = [c for c in df.columns if c not in ALL_COLUMNS]
    if unknown:
        problems.append(f"unknown columns: {', '.join(unknown)} (allowed: {', '.join(ALL_COLUMNS)})")
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        # Value checks below need the required columns, so stop here.
        problems.append(f"missing required columns: {', '.join(missing)}")
        return problems
    if df.empty:
        return problems + [NO_ROWS]

    for col in REQUIRED_COLUMNS:
        empty = df[col].isna()
        if empty.any():
            problems.append(f"{col} is empty in {_invalid_rows(empty)}")

    for col in ("hl_type", "hl_class"):
        if col in df.columns:
            bad = df[col].notna() & ~df[col].fillna("").str.fullmatch(TOKEN_PATTERN)
            if bad.any():
                problems.append(
                    f"{col} must be lowercase letters, digits or '_' (no '-') in {_invalid_rows(bad)}"
                )

    keys = df[["hl_type", "hl_link"]].dropna()
    duplicated = keys.duplicated(keep=False)
    if duplicated.any():
        pairs = sorted({f"{t}-{l}" for t, l in keys[duplicated].itertuples(index=False)})
        problems.append(f"(hl_type, hl_link) is not unique: {', '.join(pairs)}")

    coords = df[["latitude", "longitude"]].apply(pd.to_numeric, errors="coerce")
    for col in ("latitude", "longitude"):
        bad = df[col].notna() & coords[col].isna()
        if bad.any():
            problems.append(f"{col} is not a number in {_invalid_rows(bad)}")

    problems += _check_epsg_and_ranges(df, coords)

    if "flowpath_id" in df.columns:
        bad = df["flowpath_id"].notna() & ~df["flowpath_id"].fillna("").str.fullmatch(r"0*[1-9]\d*(\.0+)?")
        if bad.any():
            problems.append(f"flowpath_id must be a positive integer in {_invalid_rows(bad)}")

    if vpuid is not None and "vpuid" in df.columns:
        bad = df["vpuid"].notna() & (df["vpuid"] != str(vpuid))
        if bad.any():
            problems.append(f"vpuid differs from the pipeline VPU {vpuid} in {_invalid_rows(bad)}")

    return problems


def _check_epsg_and_ranges(df: pd.DataFrame, coords: pd.DataFrame) -> list[str]:
    """Check that each EPSG code exists and that geographic coordinates are within range.

    For projected CRSs, `latitude` holds the y (northing) and `longitude` the x (easting)
    coordinate, as in the community template; only finiteness is checked for them.
    """
    problems = []
    bad_codes = []
    beyond_limits = (coords["latitude"].abs() > 90) | (coords["longitude"].abs() > 180)
    out_of_range = pd.Series(False, index=df.index)
    for code in df["epsg"].dropna().unique():
        try:
            crs = CRS.from_epsg(int(code))
        except (ValueError, CRSError):
            bad_codes.append(code)
            continue
        if crs.is_geographic:
            out_of_range |= (df["epsg"] == code) & beyond_limits
    if bad_codes:
        problems.append(f"unknown EPSG codes: {', '.join(sorted(bad_codes))}")
    if out_of_range.any():
        problems.append(f"latitude/longitude out of range in {_invalid_rows(out_of_range)}")
    return problems


def normalize(
    df: pd.DataFrame,
    contributor: str | None = None,
    hl_class_map: dict[str, str] | None = None,
) -> pd.DataFrame:
    """Return a typed copy of a valid table with all columns present and defaults filled.

    - `hl_source` defaults to `contributor`;
    - `hl_class` defaults to `hl_class_map[hl_type]` (DEFAULT_HL_CLASS when not given);
    - `hl_reference` is added as `<hl_type>-<hl_link>`, the NOAA convention.

    Raises AdditionsValidationError if a row has no hl_class and its hl_type is not in the map.
    """
    class_map = DEFAULT_HL_CLASS if hl_class_map is None else hl_class_map
    out = df.reindex(columns=ALL_COLUMNS).copy()

    if contributor is not None:
        out["hl_source"] = out["hl_source"].fillna(contributor)
    out["hl_class"] = out["hl_class"].fillna(out["hl_type"].map(class_map))
    unmapped = out["hl_class"].isna()
    if unmapped.any():
        types = ", ".join(sorted(out.loc[unmapped, "hl_type"].unique()))
        raise AdditionsValidationError(
            [f"hl_class is empty and hl_type has no default class ({types}) in {_invalid_rows(unmapped)}"]
        )

    out["hl_reference"] = out["hl_type"] + "-" + out["hl_link"]
    out["latitude"] = out["latitude"].astype(float)
    out["longitude"] = out["longitude"].astype(float)
    out["epsg"] = out["epsg"].astype(int).astype("Int64")
    out["flowpath_id"] = pd.to_numeric(out["flowpath_id"]).astype("Int64")
    return out[NORMALIZED_COLUMNS]


def load_additions(
    path: Path | str,
    vpuid: str | None = None,
    contributor: str | None = None,
    hl_class_map: dict[str, str] | None = None,
) -> pd.DataFrame:
    """Read, validate and normalize an additions CSV; raise AdditionsValidationError on problems."""
    df = read_additions(path)
    problems = find_problems(df, vpuid=vpuid)
    if problems:
        raise AdditionsValidationError(problems)
    return normalize(df, contributor=contributor, hl_class_map=hl_class_map)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("csv", type=Path, help="hydrolocation_additions.csv to validate")
    parser.add_argument("--vpuid", help="pipeline VPU; rows with another vpuid are rejected")
    parser.add_argument("--contributor", help="default hl_source for rows that leave it empty")
    parser.add_argument("--output", type=Path, help="optional path to write the normalized CSV")
    args = parser.parse_args(argv)

    try:
        table = load_additions(args.csv, vpuid=args.vpuid, contributor=args.contributor)
    except AdditionsValidationError as err:
        print(f"{args.csv}: {len(err.problems)} problem(s)", file=sys.stderr)
        for problem in err.problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1

    counts = ", ".join(f"{t} {n}" for t, n in table["hl_type"].value_counts().sort_index().items())
    print(f"{args.csv}: {len(table)} valid rows ({counts})")
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        table.to_csv(args.output, index=False)
        print(f"Wrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
