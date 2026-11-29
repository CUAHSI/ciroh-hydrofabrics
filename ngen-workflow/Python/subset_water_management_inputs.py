"""Clip the water-management source data to a subset reference's catchments.

`water_management.py` selects diversion and reservoir points with the HUC2 boundary and links
every selected point to the nearest suitable reach, with no distance limit. On a subset
reference, points outside the subset would therefore be linked to its edge reaches. This
script writes a copy of the source-data directory in which the two point sources keep only
points inside the subset's divides:

- feature_sources/diversions/diversion_points_lopez.csv  (X, Y)
- feature_sources/reservoirs/updated_reservoir_attributes.csv  (LONGITUDE, LATITUDE)

Lookup tables (WaDE, GRanD) and the WBD boundary are copied unchanged, so the kept points are
processed exactly as in a full-VPU run. Kept rows are written byte-for-byte as read.
"""

import argparse
import shutil
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pyogrio

# CSVs are read and written as latin-1 text so every kept row round-trips unchanged.
CSV_ENCODING = "latin-1"
POINT_SOURCES = {
    "feature_sources/diversions/diversion_points_lopez.csv": ("X", "Y"),
    "feature_sources/reservoirs/updated_reservoir_attributes.csv": ("LONGITUDE", "LATITUDE"),
}
COPIED_UNCHANGED = (
    "feature_sources/wade_data",
    "feature_sources/reservoirs/GRAND.csv",
    "reference_data/wbd",
)


def subset_footprint(reference: Path):
    """Union of the subset reference's divides, with its CRS."""
    divides = pyogrio.read_dataframe(reference, layer="divides", columns=[])
    if divides.empty:
        raise ValueError(f"{reference} has no divides")
    return divides.union_all(), divides.crs


def clip_points_csv(src: Path, dst: Path, x_col: str, y_col: str, footprint, crs, source_crs: str) -> tuple[int, int]:
    """Write the rows of `src` whose point lies inside `footprint`; returns (kept, total)."""
    table = pd.read_csv(src, dtype=str, keep_default_na=False, encoding=CSV_ENCODING)
    xy = table[[x_col, y_col]].apply(pd.to_numeric, errors="coerce")
    points = gpd.GeoSeries(gpd.points_from_xy(xy[x_col], xy[y_col]), crs=source_crs).to_crs(crs)
    kept = table[points.within(footprint).to_numpy()]
    dst.parent.mkdir(parents=True, exist_ok=True)
    kept.to_csv(dst, index=False, encoding=CSV_ENCODING)
    return len(kept), len(table)


def copy_unchanged(src_root: Path, dst_root: Path, relative: str) -> None:
    src, dst = src_root / relative, dst_root / relative
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.is_dir():
        shutil.copytree(src, dst)
    else:
        shutil.copy2(src, dst)


def subset_inputs(data_dir: Path, reference: Path, out_dir: Path, source_crs: str) -> None:
    footprint, crs = subset_footprint(reference)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    for relative, (x_col, y_col) in POINT_SOURCES.items():
        kept, total = clip_points_csv(data_dir / relative, out_dir / relative, x_col, y_col, footprint, crs, source_crs)
        print(f"{relative}: kept {kept:,} of {total:,} rows")
    for relative in COPIED_UNCHANGED:
        copy_unchanged(data_dir, out_dir, relative)
        print(f"{relative}: copied unchanged")
    print(f"Wrote {out_dir}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("data_dir", type=Path, help="water-management source data directory")
    parser.add_argument("reference_gpkg", type=Path, help="subset reference geopackage")
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--source-crs", default="EPSG:4326", help="CRS of the point coordinates")
    args = parser.parse_args(argv)
    subset_inputs(args.data_dir, args.reference_gpkg, args.out_dir, args.source_crs)
    return 0


if __name__ == "__main__":
    sys.exit(main())
