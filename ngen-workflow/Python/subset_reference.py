"""Subset a prepared NOAA reference geopackage to the network draining a domain polygon.

The domain polygon selects candidate catchments (divides whose interior point lies inside it).
The subset keeps one outlet, by default the candidate flowpath with the largest upstream area
whose downstream neighbour lies outside the selection, and then every flowpath upstream of it,
so the result is a closed, dendritic network even where the polygon and the NOAA divides
disagree near the boundary. The outlet's `toid` is set to 0, the terminal convention used by
the DevCon subset reference.

Layers written (same names and schemas as the input): divides, flowpaths, network,
hydrolocations. Divides without a flowline (sinks) are not part of the network and are dropped.
"""

import argparse
import sys
from collections import defaultdict
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pyogrio

FLOW_ID = "id"
FLOW_TOID = "toid"
LAYER_KEYS = {
    # layer -> column holding the flowpath id
    "divides": "id",
    "flowpaths": "id",
    "network": "id",
    "hydrolocations": "flowpath_id",
}


def read_domain(boundary: Path, crs) -> object:
    """Union of the domain polygon(s), in `crs`."""
    domain = gpd.read_file(boundary)
    if domain.empty:
        raise ValueError(f"{boundary} contains no features")
    return domain.to_crs(crs).union_all()


def candidate_flowpaths(divides: gpd.GeoDataFrame, domain) -> set:
    """Flowpath ids whose divide's interior point lies inside the domain."""
    inside = divides[divides.representative_point().within(domain)]
    return set(inside[FLOW_ID].dropna())


def choose_outlet(flowpaths: pd.DataFrame, candidates: set, outlet_id=None) -> float:
    """Return the outlet flowpath id: `outlet_id` if given, else the largest candidate outlet.

    A candidate outlet is a selected flowpath whose `toid` is not itself selected.
    """
    if outlet_id is not None:
        if outlet_id not in set(flowpaths[FLOW_ID]):
            raise ValueError(f"Outlet {outlet_id} is not a flowpath in the reference")
        return outlet_id
    selected = flowpaths[flowpaths[FLOW_ID].isin(candidates)]
    outlets = selected[~selected[FLOW_TOID].isin(candidates)]
    if outlets.empty:
        raise ValueError("No flowpaths found inside the domain polygon")
    outlets = outlets.sort_values("totdasqkm", ascending=False)
    print(f"{len(outlets)} candidate outlets; keeping the largest:")
    print(outlets[[FLOW_ID, FLOW_TOID, "totdasqkm"]].head(5).to_string(index=False))
    return outlets.iloc[0][FLOW_ID]


def upstream_of(flowpaths: pd.DataFrame, outlet) -> set:
    """All flowpath ids draining to `outlet`, including the outlet itself."""
    upstream = defaultdict(list)
    for fid, toid in zip(flowpaths[FLOW_ID], flowpaths[FLOW_TOID]):
        upstream[toid].append(fid)
    keep, stack = set(), [outlet]
    while stack:
        fid = stack.pop()
        if fid in keep:
            continue
        keep.add(fid)
        stack.extend(upstream.get(fid, []))
    return keep


def subset_layer(df: pd.DataFrame, layer: str, keep: set, outlet) -> pd.DataFrame:
    """Rows of `layer` on kept flowpaths; the outlet becomes a terminal (toid 0)."""
    out = df[df[LAYER_KEYS[layer]].isin(keep)].copy()
    if FLOW_TOID in out.columns:
        out.loc[out[FLOW_ID] == outlet, FLOW_TOID] = 0
    return out


def subset_reference(reference: Path, boundary: Path, out: Path, outlet_id=None) -> None:
    layers = [name for name, _ in pyogrio.list_layers(reference)]
    unknown = sorted(set(layers) - LAYER_KEYS.keys())
    if unknown:
        raise ValueError(f"{reference} has layers this script does not know how to subset: {', '.join(unknown)}")

    divides = pyogrio.read_dataframe(reference, layer="divides")
    flowpaths = pyogrio.read_dataframe(reference, layer="flowpaths", read_geometry=False)
    domain = read_domain(boundary, divides.crs)

    candidates = candidate_flowpaths(divides, domain)
    outlet = choose_outlet(flowpaths, candidates, outlet_id)
    keep = upstream_of(flowpaths, outlet)
    area = flowpaths.loc[flowpaths[FLOW_ID] == outlet, "totdasqkm"].iloc[0]
    print(
        f"Outlet {outlet:.0f} ({area:,.1f} km2): {len(keep):,} flowpaths kept; "
        f"{len(candidates - keep):,} in the polygon but not upstream of the outlet; "
        f"{len(keep - candidates):,} upstream but outside the polygon"
    )

    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)
    for layer in layers:
        df = pyogrio.read_dataframe(reference, layer=layer)
        sub = subset_layer(df, layer, keep, outlet)
        pyogrio.write_dataframe(sub, out, layer=layer, driver="GPKG", append=out.exists())
        print(f"{layer}: {len(sub):,} of {len(df):,} rows")
    print(f"Wrote {out}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("reference_gpkg", type=Path, help="prepared NOAA reference geopackage")
    parser.add_argument("boundary", type=Path, help="domain polygon (any OGR format)")
    parser.add_argument("out_gpkg", type=Path)
    parser.add_argument("--outlet-id", type=float, help="use this flowpath as the outlet instead of the largest")
    args = parser.parse_args(argv)
    subset_reference(args.reference_gpkg, args.boundary, args.out_gpkg, args.outlet_id)
    return 0


if __name__ == "__main__":
    sys.exit(main())
