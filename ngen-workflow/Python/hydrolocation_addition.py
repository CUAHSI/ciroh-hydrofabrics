#!/usr/bin/env python3
"""Append hydrolocation additions to a reference hydrofabric (HA-04, generic indexing).

Reads one or more `hydrolocation_additions.csv` tables, links each point to a reference flowpath,
computes its measures and ids, and writes a copy of the reference GeoPackage whose
`hydrolocations` layer has the new rows appended (same schema as the NOAA layer), plus a
`hydrolocation_additions_report` table with one row per submitted addition.

Steps (docs/specs/hydrolocation-addition-spec.md, section 3.4):
1. validate the CSVs (hydrolocation_additions_schema.py) and check that (hl_type, hl_link) is
   unique across all of them;
2. transform the points to the reference CRS;
3. link: keep a supplied `flowpath_id` if it is in the reference `flowpaths`, otherwise report the
   row as unlinked; rows without one go to the nearest flowpath within `snap_meters` or are
   reported as unlinked;
4. compute `pathmeas` (percent of the flowpath length from its outlet) and `reachmeas` (the same
   position on the NHD reach, scaled to `frommeas`..`tomeas`), as in the NOAA layer;
5. duplicate detection against existing hydrolocations is not done yet (HA-07);
6. assign `hl_id`/`poi_id` to the linked rows (hydrolocation_ids.py, section 3.6);
7. print a summary and write the report table.

Usage:
    python hydrolocation_addition.py <reference_gpkg> <out_gpkg> <additions_csv> [<additions_csv> ...]
        [--vpuid 14] [--contributor NAME] [--snap-meters 1000] [--id-offset 1000000000]
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import shapely
from pyproj import Transformer

from hydrolocation_additions_schema import AdditionsValidationError, load_additions
from hydrolocation_ids import DEFAULT_ID_OFFSET, assign_ids

HYDROLOCATIONS_LAYER = "hydrolocations"
FLOWPATHS_LAYER = "flowpaths"
REPORT_LAYER = "hydrolocation_additions_report"
DEFAULT_SNAP_METERS = 1000.0

# hl_uri per hl_type, following the URIs in the NOAA v2.2 hydrolocations layer. Types not listed
# (grand, nbi, diversion, ...) have no hl_uri there either and are left empty.
HL_URI_TEMPLATES = {
    "huc12": "https://api.water.usgs.gov/nldi/linked-data/huc12pp/{hl_link}?f=json",
    "lid": "https://water.noaa.gov/gauges/{hl_link}",
    "nid": "https://nid.sec.usace.army.mil/#/dams/system/{hl_link}",
    "nwis": "https://waterdata.usgs.gov/monitoring-location/USGS-{hl_link}",
    "rfc": "https://water.noaa.gov/gauges/{hl_link}",
}

ADDED = "added"
UNLINKED = "unlinked"

REPORT_COLUMNS = [
    "source_file",
    "source_row",
    "hl_reference",
    "hl_type",
    "hl_link",
    "hl_class",
    "hl_source",
    "status",
    "reason",
    "flowpath_id",
    "link_method",
    "link_distance_m",
    "pathmeas",
    "reachmeas",
    "hl_id",
    "poi_id",
    "poi_reused",
]


def load_all_additions(
    paths: list[Path | str],
    vpuid: str | None = None,
    contributor: str | None = None,
) -> pd.DataFrame:
    """Validate and concatenate additions CSVs, in the order given.

    Adds `source_file` and `source_row` (1-based data row, as in validator messages) so every
    report row points back to its input. Raises AdditionsValidationError listing the problems of
    every file, or the (hl_type, hl_link) pairs repeated across files.
    """
    tables, problems = [], []
    for path in paths:
        try:
            table = load_additions(path, vpuid=vpuid, contributor=contributor)
        except AdditionsValidationError as err:
            problems += [f"{path}: {p}" for p in err.problems]
            continue
        table.insert(0, "source_row", table.index + 1)
        table.insert(0, "source_file", Path(path).name)
        tables.append(table)
    if problems:
        raise AdditionsValidationError(problems)

    # hl_reference is built from (hl_type, hl_link), so a repeat means the same pair in two files.
    additions = pd.concat(tables, ignore_index=True)
    repeated = additions["hl_reference"][additions["hl_reference"].duplicated()].unique()
    if len(repeated):
        raise AdditionsValidationError(
            [f"(hl_type, hl_link) repeated across files: {', '.join(sorted(repeated))}"]
        )
    return additions


def to_points(additions: pd.DataFrame, crs) -> gpd.GeoDataFrame:
    """Build point geometries from each row's coordinates and EPSG, in the reference `crs`.

    `longitude`/`latitude` are x/y (easting/northing for projected EPSG codes), so each EPSG
    group is transformed with axis order x, y.
    """
    x = np.full(len(additions), np.nan)
    y = np.full(len(additions), np.nan)
    for epsg, rows in additions.groupby("epsg").groups.items():
        transformer = Transformer.from_crs(int(epsg), crs, always_xy=True)
        positions = additions.index.get_indexer(rows)
        x[positions], y[positions] = transformer.transform(
            additions.loc[rows, "longitude"].to_numpy(), additions.loc[rows, "latitude"].to_numpy()
        )
    return gpd.GeoDataFrame(additions.copy(), geometry=gpd.points_from_xy(x, y), crs=crs)


def link_flowpaths(points: gpd.GeoDataFrame, flowpaths: gpd.GeoDataFrame, snap_meters: float) -> gpd.GeoDataFrame:
    """Choose a reference flowpath for every point (spec section 3.4, step 3).

    Returns a copy of `points` with `flowpath_id`, `link_method`, `link_distance_m` (point to
    flowpath, in CRS units), `status` (`added` or `unlinked`) and `reason`. A supplied
    `flowpath_id` that is not in `flowpaths` is never replaced: the row is unlinked, so a wrong or
    out-of-domain id cannot silently move the point to another flowpath.
    """
    out = points.copy()
    lines = flowpaths.set_index(flowpaths["id"].astype("int64")).geometry
    supplied = out["flowpath_id"].notna()
    known = supplied & out["flowpath_id"].isin(lines.index)

    out["status"] = ADDED
    out["reason"] = pd.Series(pd.NA, index=out.index, dtype="string")
    out["link_distance_m"] = np.nan

    # Supplied and present: keep it, and the harmonizer's link_method when there is one.
    out.loc[known, "link_method"] = out.loc[known, "link_method"].fillna("supplied")
    if known.any():
        known_lines = lines.loc[out.loc[known, "flowpath_id"].astype("int64")].values
        out.loc[known, "link_distance_m"] = shapely.distance(out.loc[known].geometry.values, known_lines)

    missing = supplied & ~known
    out.loc[missing, "status"] = UNLINKED
    out.loc[missing, "reason"] = "flowpath_id " + out.loc[missing, "flowpath_id"].astype(str) + " is not in the reference flowpaths"
    out.loc[missing, "flowpath_id"] = pd.NA

    # Not supplied: nearest flowpath within snap_meters; ties go to the lowest flowpath id.
    unsupplied = ~supplied
    if unsupplied.any():
        nearest = gpd.sjoin_nearest(
            out.loc[unsupplied, ["geometry"]],
            gpd.GeoDataFrame({"nearest_id": lines.index}, geometry=lines.values, crs=flowpaths.crs),
            how="left",
            max_distance=snap_meters,
            distance_col="distance",
        )
        nearest = nearest.sort_values(["distance", "nearest_id"]).loc[lambda d: ~d.index.duplicated()]
        nearest = nearest.reindex(out.index[unsupplied])
        found = nearest["nearest_id"].notna()
        snapped = found[found].index
        unfound = found[~found].index
        out.loc[snapped, "flowpath_id"] = nearest.loc[snapped, "nearest_id"].astype("int64").values
        out.loc[snapped, "link_method"] = f"nearest within {snap_meters:g} m"
        out.loc[snapped, "link_distance_m"] = nearest.loc[snapped, "distance"].values
        out.loc[unfound, "status"] = UNLINKED
        out.loc[unfound, "reason"] = f"no flowpath within {snap_meters:g} m"
    return out


def compute_measures(points: gpd.GeoDataFrame, flowpaths: gpd.GeoDataFrame) -> pd.DataFrame:
    """Return `pathmeas` and `reachmeas` for points with a linked `flowpath_id` (spec step 4).

    As in the NOAA layer: the point is projected onto its flowpath, whose last vertex is the
    outlet; `pathmeas` is its distance from the outlet in percent of the flowpath length (0 =
    outlet) and `reachmeas` is that position on the NHD reach, `frommeas + (tomeas - frommeas) *
    pathmeas / 100`.
    """
    fp = flowpaths.set_index(flowpaths["id"].astype("int64"))
    ids = points["flowpath_id"].astype("int64")
    lines = fp.geometry.loc[ids].values
    from_outlet = 100.0 * (1.0 - shapely.line_locate_point(lines, points.geometry.values, normalized=True))
    frommeas = fp["frommeas"].loc[ids].to_numpy(dtype=float)
    tomeas = fp["tomeas"].loc[ids].to_numpy(dtype=float)
    return pd.DataFrame(
        {"pathmeas": from_outlet, "reachmeas": frommeas + (tomeas - frommeas) * from_outlet / 100.0},
        index=points.index,
    )


def hydrolocation_rows(added: gpd.GeoDataFrame, layer: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Shape the added rows like the existing `hydrolocations` layer (same columns and dtypes)."""
    uri_template = added["hl_type"].map(HL_URI_TEMPLATES)
    rows = added.assign(
        hl_uri=[t.format(hl_link=link) if isinstance(t, str) else None for t, link in zip(uri_template, added["hl_link"])]
    )
    rows = gpd.GeoDataFrame(rows[list(layer.columns)], geometry="geometry", crs=layer.crs)
    return rows.astype({c: layer[c].dtype for c in layer.columns if c != "geometry"})


def summary_text(report: pd.DataFrame) -> str:
    """Human-readable summary of the report, for the pipeline log (spec step 7)."""
    added = report[report["status"] == ADDED]
    lines = [
        f"Hydrolocation additions: {len(report):,} submitted",
        f"  unlinked to a flowpath (skipped): {(report['status'] == UNLINKED).sum():,}",
        f"  added: {len(added):,} (poi_id reused: {int(added['poi_reused'].sum()):,}, "
        f"new poi_id: {added.loc[~added['poi_reused'].astype(bool), 'poi_id'].nunique():,})",
    ]
    by_type = []
    for hl_type, group in report.groupby("hl_type", sort=True):
        counts = group["status"].value_counts()
        part = f"{hl_type} {len(group):,} submitted, {counts.get(ADDED, 0):,} added"
        if counts.get(UNLINKED, 0):
            part += f", {counts[UNLINKED]:,} unlinked"
        by_type.append(part)
    lines.append("By hl_type: " + "; ".join(by_type))
    return "\n".join(lines)


def add_hydrolocations(
    reference_gpkg: Path | str,
    additions_csvs: list[Path | str],
    out_gpkg: Path | str,
    vpuid: str | None = None,
    contributor: str | None = None,
    snap_meters: float = DEFAULT_SNAP_METERS,
    id_offset: int = DEFAULT_ID_OFFSET,
) -> pd.DataFrame:
    """Write `out_gpkg` (a copy of `reference_gpkg` with additions appended) and return the report."""
    flowpaths = gpd.read_file(reference_gpkg, layer=FLOWPATHS_LAYER, columns=["id", "frommeas", "tomeas"])
    existing = gpd.read_file(reference_gpkg, layer=HYDROLOCATIONS_LAYER)

    additions = load_all_additions(additions_csvs, vpuid=vpuid, contributor=contributor)
    linked = link_flowpaths(to_points(additions, flowpaths.crs), flowpaths, snap_meters)

    # Measures and ids only for the rows that will be added, so skipped rows use no ids.
    keep = linked["status"] == ADDED
    added = linked[keep].copy()
    added = added.join(compute_measures(added, flowpaths)) if len(added) else added.assign(pathmeas=np.nan, reachmeas=np.nan)
    added = assign_ids(added, existing, offset=id_offset)

    report = linked.drop(columns="geometry").join(added[["pathmeas", "reachmeas", "hl_id", "poi_id", "poi_reused"]])
    report["poi_reused"] = report["poi_reused"].astype("boolean")
    report = pd.DataFrame(report[REPORT_COLUMNS])
    report["flowpath_id"] = report["flowpath_id"].astype("Int64")

    out_gpkg = Path(out_gpkg)
    out_gpkg.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(reference_gpkg, out_gpkg)
    if len(added):
        pyogrio.write_dataframe(hydrolocation_rows(added, existing), out_gpkg, layer=HYDROLOCATIONS_LAYER, append=True)
    pyogrio.write_dataframe(report, out_gpkg, layer=REPORT_LAYER)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("reference_gpkg", type=Path, help="reference hydrofabric (flowpaths, hydrolocations)")
    parser.add_argument("out_gpkg", type=Path, help="output copy with the additions appended")
    parser.add_argument("additions_csvs", type=Path, nargs="+", help="hydrolocation_additions.csv file(s), in order")
    parser.add_argument("--vpuid", help="pipeline VPU; rows with another vpuid are rejected")
    parser.add_argument("--contributor", help="default hl_source for rows that leave it empty")
    parser.add_argument("--snap-meters", type=float, default=DEFAULT_SNAP_METERS,
                        help="max distance to the nearest flowpath for rows without flowpath_id")
    parser.add_argument("--id-offset", type=int, default=DEFAULT_ID_OFFSET, help="first hl_id/poi_id for additions")
    args = parser.parse_args(argv)

    try:
        report = add_hydrolocations(
            args.reference_gpkg, args.additions_csvs, args.out_gpkg,
            vpuid=args.vpuid, contributor=args.contributor,
            snap_meters=args.snap_meters, id_offset=args.id_offset,
        )
    except AdditionsValidationError as err:
        print(f"Invalid hydrolocation additions: {len(err.problems)} problem(s)", file=sys.stderr)
        for problem in err.problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1

    print(summary_text(report))
    for row in report[report["status"] == UNLINKED].itertuples():
        print(f"  unlinked: {row.hl_reference} ({row.source_file} row {row.source_row}): {row.reason}")
    print(f"Wrote {args.out_gpkg} (layers {HYDROLOCATIONS_LAYER}, {REPORT_LAYER})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
