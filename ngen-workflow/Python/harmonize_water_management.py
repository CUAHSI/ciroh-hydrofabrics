#!/usr/bin/env python3
"""Turn the water-management sources into hydrolocation additions (HA-06, spec section 3.3).

The first source harmonizer of the hydrolocation-addition pipeline. It reuses the tested functions
of water_management.py (imported, not edited) on the corrected domain reference:

1. extract the USGS attributes (gnis_id, gnis_name, wbareatype) of the reference COMIDs and load
   the reference flowpaths with them;
2. clip the Lopez/WaDE diversions and the ResOps/GRanD reservoirs to the union of the reference
   `divides` (in memory; no clipped copy of the sources is written);
3. link each point to a reference flowpath (`link_diversions`, `link_reservoirs`);
4. write the rows as a `hydrolocation_additions.csv` table (validated with
   hydrolocation_additions_schema.py): diversions as `diversion-<WDID>`, reservoirs as
   `resops-<DAM_ID>`, with the linked flowpath in `flowpath_id` and the rule in `link_method`;
5. write the source attributes to a GeoPackage of non-spatial tables keyed by `hl_reference`
   (`diversion_attributes`, `reservoir_attributes`), plus `usgs_flowpath_attributes` and
   `provenance`, for the `hydrolocation_attributes` stage (HA-10).

With --skip (water_management.enabled: false) it writes a header-only additions CSV, which the
`hydrolocation_addition` stage accepts as 0 submitted, and empty attribute tables.

Usage:
    python harmonize_water_management.py <reference_gpkg> <usgs_reference_gpkg> <data_dir> <vpuid>
        <additions_csv> <attributes_gpkg> <attrs_csv> --params params.yaml [--skip]
"""

from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pyogrio
from pyproj import CRS

import water_management as wm
from hydrolocation_additions_schema import ALL_COLUMNS, NO_ROWS, find_problems, read_additions

DIVERSION_TYPE = "diversion"
RESERVOIR_TYPE = "resops"  # official NextGen v2.2 hl_type for ResOpsUS dams (spec decisions)
DIVERSION_SOURCE = "WaDE"
RESERVOIR_SOURCE = "ResOpsUS"
DIVERSION_LAYER = "diversion_attributes"
RESERVOIR_LAYER = "reservoir_attributes"
USGS_LAYER = "usgs_flowpath_attributes"
PROVENANCE_LAYER = "provenance"


def domain_region(reference_gpkg: Path) -> gpd.GeoDataFrame:
    """One polygon covering the reference `divides`: the area the sources are clipped to."""
    divides = pyogrio.read_dataframe(reference_gpkg, layer="divides", columns=[])
    return gpd.GeoDataFrame(geometry=[divides.union_all()], crs=divides.crs)


def source_epsg(cfg: wm.Config) -> int:
    """EPSG code of the source coordinates (`water_management.source_crs`)."""
    epsg = CRS.from_user_input(cfg.source_crs).to_epsg()
    if epsg is None:
        raise ValueError(f"water_management.source_crs {cfg.source_crs!r} has no EPSG code")
    return epsg


def link_points(pods: gpd.GeoDataFrame, res: gpd.GeoDataFrame, flow: gpd.GeoDataFrame, cfg: wm.Config):
    """Link diversions and reservoirs to reference flowpaths; empty inputs stay empty."""
    if len(pods):
        pods = wm.link_diversions(pods, flow, cfg)
    else:
        pods = pods.assign(**{wm.LINK_FIELD: pd.Series(dtype="float64"), wm.FLAG_METHOD: pd.Series(dtype=object)})
    if len(res):
        res, _ = wm.link_reservoirs(res, flow, cfg)
    else:
        res = res.assign(**{wm.LINK_FIELD: pd.Series(dtype="float64"), wm.FLAG_METHOD: pd.Series(dtype=object)})
    return pods, res


def _additions_rows(points: pd.DataFrame, hl_type: str, hl_link: pd.Series, hl_source: str,
                    description: pd.Series, epsg: int, vpuid: str) -> pd.DataFrame:
    """Rows of the additions table for one source, in ALL_COLUMNS order and as text."""
    flowpath = pd.to_numeric(points[wm.LINK_FIELD], errors="coerce").astype("Int64")
    # Without a linked flowpath the generic linker chooses one, so no harmonizer rule is recorded.
    method = points[wm.FLAG_METHOD].where(flowpath.notna())
    rows = pd.DataFrame({
        "hl_type": hl_type,
        "hl_link": hl_link.astype(str).str.strip(),
        "latitude": pd.to_numeric(points["LATITUDE"]),
        "longitude": pd.to_numeric(points["LONGITUDE"]),
        "epsg": epsg,
        "hl_source": hl_source,
        "hl_class": pd.NA,  # defaults from hl_type (diversion -> diversion, resops -> reservoir)
        "flowpath_id": flowpath,
        "vpuid": str(vpuid),
        "link_method": method,
        "description": description,
    }, index=points.index)
    return rows[ALL_COLUMNS]


def additions_table(pods: pd.DataFrame, res: pd.DataFrame, cfg: wm.Config, vpuid: str) -> pd.DataFrame:
    """The linked diversions and reservoirs as one `hydrolocation_additions.csv` table.

    Diversions: `diversion-<WDID>`, described by SITE_NAME. Reservoirs: `resops-<DAM_ID>` (the
    GRanD id), described by DAM_NAME.
    """
    epsg = source_epsg(cfg)
    dam_ids = pd.to_numeric(res["DAM_ID"]).astype("Int64").astype(str)
    tables = [
        _additions_rows(pods, DIVERSION_TYPE, pods["WDID"], DIVERSION_SOURCE, pods["SITE_NAME"], epsg, vpuid),
        _additions_rows(res, RESERVOIR_TYPE, dam_ids, RESERVOIR_SOURCE, res["DAM_NAME"], epsg, vpuid),
    ]
    return pd.concat(tables, ignore_index=True)


def drop_repeated(table: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    """Keep the first row of each (hl_type, hl_link); return the table and the dropped references."""
    repeated = table.duplicated(["hl_type", "hl_link"])
    dropped = sorted(set(table.loc[repeated, "hl_type"] + "-" + table.loc[repeated, "hl_link"]))
    return table[~repeated].reset_index(drop=True), dropped


def to_csv_text(table: pd.DataFrame) -> str:
    """CSV text of the additions table, checked with the pipeline's schema rules.

    The text is read back the way `hydrolocation_addition` reads it, so what is validated is exactly
    what is written. A table with no rows is valid here (the pipeline accepts it as 0 submitted).
    """
    text = table.to_csv(index=False)
    problems = [p for p in find_problems(read_additions(io.StringIO(text)), vpuid=None) if p != NO_ROWS]
    if problems:
        raise ValueError("Harmonized additions fail the schema:\n" + "\n".join(f"  - {p}" for p in problems))
    return text


def attribute_table(points: pd.DataFrame, hl_type: str, hl_link: pd.Series) -> pd.DataFrame:
    """Source attributes of each point without geometry, keyed by `hl_reference` (first column)."""
    table = pd.DataFrame(points.drop(columns="geometry", errors="ignore"))
    table.insert(0, "hl_reference", hl_type + "-" + hl_link.astype(str).str.strip())
    return table.drop_duplicates("hl_reference").reset_index(drop=True)


def write_tables(out_gpkg: Path, tables: dict[str, pd.DataFrame]) -> None:
    """Write non-spatial tables to a new GeoPackage (any previous file is replaced)."""
    out_gpkg.parent.mkdir(parents=True, exist_ok=True)
    out_gpkg.unlink(missing_ok=True)
    for layer, table in tables.items():
        wm.write_layer(table, out_gpkg, layer)


def write_skipped(additions_csv: Path, attributes_gpkg: Path, attrs_csv: Path) -> None:
    """Outputs when water_management.enabled is false: no rows, empty tables."""
    for path in (additions_csv, attrs_csv):
        path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(columns=ALL_COLUMNS).to_csv(additions_csv, index=False)
    pd.DataFrame(columns=list(wm.USGS_ATTRIBUTE_COLUMNS)).to_csv(attrs_csv, index=False)
    empty = pd.DataFrame({"hl_reference": pd.Series(dtype=str)})
    write_tables(attributes_gpkg, {
        DIVERSION_LAYER: empty,
        RESERVOIR_LAYER: empty,
        PROVENANCE_LAYER: wm.provenance_table([("water_management", "skipped", "water_management.enabled is false")]),
    })


def harmonize(
    reference_gpkg: Path, usgs_reference_gpkg: Path, data_dir: Path, vpuid: str,
    additions_csv: Path, attributes_gpkg: Path, attrs_csv: Path, cfg: wm.Config,
) -> pd.DataFrame:
    """Write the three outputs (module docstring, steps 1-5) and return the additions table."""
    source_label = wm.extract_usgs_attributes(
        usgs_reference_gpkg, attrs_csv, cfg.usgs_reference_layer, reference_gpkg=reference_gpkg,
    )
    flow = wm.load_flowpaths(reference_gpkg, attrs_csv, cfg)

    region = domain_region(reference_gpkg)
    pods = wm.build_diversion_points(data_dir, region, flow.crs, cfg)
    res = wm.build_reservoir_points(data_dir, region, flow.crs, cfg)
    print(f"{len(pods):,} diversion points and {len(res):,} reservoirs inside the reference divides")
    pods, res = link_points(pods, res, flow, cfg)
    for name, points in (("Diversions", pods), ("Reservoirs", res)):
        if len(points):
            print(f"{name} by link method:\n{points[wm.FLAG_METHOD].value_counts().to_string()}")

    table, dropped = drop_repeated(additions_table(pods, res, cfg, vpuid))
    if dropped:
        print(f"Dropped {len(dropped)} repeated (hl_type, hl_link), keeping the first row: {', '.join(dropped)}")
    text = to_csv_text(table)
    additions_csv.parent.mkdir(parents=True, exist_ok=True)
    additions_csv.write_text(text)

    dam_ids = pd.to_numeric(res["DAM_ID"]).astype("Int64").astype(str)
    write_tables(attributes_gpkg, {
        DIVERSION_LAYER: attribute_table(pods, DIVERSION_TYPE, pods["WDID"]),
        RESERVOIR_LAYER: attribute_table(res, RESERVOIR_TYPE, dam_ids),
        USGS_LAYER: wm.usgs_attribute_table(flow, source_label),
        PROVENANCE_LAYER: wm.provenance_table([
            ("flowpaths, divides", f"corrected domain reference ({reference_gpkg.name}, VPU {vpuid})",
             "read only; sources clipped to the union of divides"),
            ("gnis_id, gnis_name, wbareatype", source_label, f"table {USGS_LAYER}, joined on flowpaths.id == comid"),
            (DIVERSION_LAYER, "WaDE + Lopez et al. (USGS) diversion points",
             f"hl_type {DIVERSION_TYPE}, hl_link WDID; {data_dir}"),
            (RESERVOIR_LAYER, "ResOps + GRanD", f"hl_type {RESERVOIR_TYPE}, hl_link DAM_ID (GRanD id); {data_dir}"),
            ("flowpath_id, link_method", "water_management.link_diversions / link_reservoirs",
             "SOURCE_COMID and LINK_METHOD of each point"),
        ]),
    })
    counts = table["hl_type"].value_counts()
    print(f"Wrote {len(table):,} additions ({DIVERSION_TYPE} {counts.get(DIVERSION_TYPE, 0):,}, "
          f"{RESERVOIR_TYPE} {counts.get(RESERVOIR_TYPE, 0):,}) to {additions_csv}")
    print(f"Wrote {attributes_gpkg} and {attrs_csv}")
    return table


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("reference_gpkg", type=Path, help="corrected domain reference (flowpaths, divides)")
    parser.add_argument("usgs_reference_gpkg", type=Path, help="source USGS reference geopackage")
    parser.add_argument("data_dir", type=Path, help="water-management source directory (feature_sources/...)")
    parser.add_argument("vpuid", help="pipeline VPU, written to the vpuid column")
    parser.add_argument("additions_csv", type=Path, help="output hydrolocation_additions table")
    parser.add_argument("attributes_gpkg", type=Path, help="output attribute tables keyed by hl_reference")
    parser.add_argument("attrs_csv", type=Path, help="output compact USGS attribute CSV")
    parser.add_argument("--params", type=Path, required=True, help="params.yaml with a water_management section")
    parser.add_argument("--skip", action="store_true", help="write a header-only CSV and empty tables")
    args = parser.parse_args(argv)

    inputs = {p.resolve() for p in (args.reference_gpkg, args.usgs_reference_gpkg)}
    outputs = {p.resolve() for p in (args.additions_csv, args.attributes_gpkg, args.attrs_csv)}
    if len(outputs) != 3 or inputs & outputs:
        parser.error("Output files must be distinct from each other and from the input geopackages")
    try:
        cfg = wm.load_config(args.params)
    except (OSError, ValueError, TypeError) as error:
        parser.error(str(error))

    if args.skip:
        write_skipped(args.additions_csv, args.attributes_gpkg, args.attrs_csv)
        print(f"Water management disabled; wrote a header-only {args.additions_csv}")
        return 0
    harmonize(
        args.reference_gpkg, args.usgs_reference_gpkg, args.data_dir, args.vpuid,
        args.additions_csv, args.attributes_gpkg, args.attrs_csv, cfg,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
