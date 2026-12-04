#!/usr/bin/env python3

"""
This script performs topology fixing on a given input hydrofabric geodatabase
using a CSV file that describes the corrections to apply.
"""

import heapq
import shutil
from collections.abc import Iterable
from pathlib import Path

import geopandas as gpd
import pandas as pd
import shapely
import sqlite3
import typer


app = typer.Typer()


# dnhydroseq of a flowpath that drains to no other flowpath (a terminal).
TERMINAL_DNHYDROSEQ = 0


def resequence_flowpaths(
    flowpaths: pd.DataFrame, corrected_ids: Iterable
) -> pd.DataFrame:
    """
    Re-derive hydroseq and dnhydroseq after corrections changed the routing.

    The corrections rewrite toid but not the sequence numbers, so a corrected
    flowpath can sit upstream of a flowpath with a larger hydroseq. The
    affected flowpaths are the corrected ones and everything upstream of them.
    They are given new values, taken from the set of values they already hold,
    so that every affected flowpath has a larger hydroseq than the flowpath it
    drains to. Flowpaths outside the affected set are untouched.

    Args:
        flowpaths: Table with id, toid, hydroseq and dnhydroseq columns,
            holding the already-corrected toid values.
        corrected_ids: Ids of the flowpaths the corrections changed.

    Returns:
        A copy of the table with the affected sequence values replaced.

    Raises:
        ValueError: If the corrected routing contains a cycle, or if an
            affected flowpath cannot be given a hydroseq larger than an
            unaffected flowpath it drains to.
    """
    result = flowpaths.copy()
    toid = dict(zip(result["id"], result["toid"]))
    old_hydroseq = dict(zip(result["id"], result["hydroseq"]))

    # Everything draining into a corrected flowpath is affected too: it must
    # stay above that flowpath, which may now have a larger value.
    drains_into = {}
    for fid, down in toid.items():
        drains_into.setdefault(down, []).append(fid)
    affected = set()
    to_visit = list(corrected_ids)
    while to_visit:
        fid = to_visit.pop()
        if fid not in affected:
            affected.add(fid)
            to_visit.extend(drains_into.get(fid, []))

    # Within the affected set, the flowpaths that drain into each one. Once a
    # flowpath has its value, these become ready to receive theirs.
    feeders = {fid: [] for fid in affected}
    for fid in affected:
        if toid[fid] in affected:
            feeders[toid[fid]].append(fid)

    # Hand out the existing values smallest first, starting at the outlets
    # of the affected set. Among ready flowpaths the one with the smallest
    # old value goes first, so the original relative order is kept where the
    # routing allows it.
    values = iter(sorted(old_hydroseq[fid] for fid in affected))
    ready = [(old_hydroseq[fid], fid) for fid in affected if toid[fid] not in affected]
    heapq.heapify(ready)
    new_hydroseq = dict(old_hydroseq)
    assigned = 0
    while ready:
        _, fid = heapq.heappop(ready)
        new_hydroseq[fid] = next(values)
        assigned += 1
        for feeder in feeders[fid]:
            heapq.heappush(ready, (old_hydroseq[feeder], feeder))

    # A cycle has no outlet, so its flowpaths are never reached above.
    if assigned < len(affected):
        raise ValueError(
            f"The corrections create a cycle: {len(affected) - assigned} "
            "flowpaths never reach an outlet."
        )

    # The values come from the affected set alone, so an affected outlet that
    # drains to an unaffected flowpath may not be able to rise above it.
    for fid in affected:
        down = toid[fid]
        if down not in affected and down in old_hydroseq:
            if new_hydroseq[fid] <= old_hydroseq[down]:
                raise ValueError(
                    f"Flowpath {fid} cannot take a hydroseq larger than its new "
                    f"downstream flowpath {down} ({old_hydroseq[down]})."
                )

    result["hydroseq"] = result["id"].map(new_hydroseq)

    # dnhydroseq is the hydroseq of the flowpath that toid points to.
    in_affected = result["id"].isin(affected)
    result.loc[in_affected, "dnhydroseq"] = result.loc[in_affected, "toid"].map(
        lambda down: new_hydroseq.get(down, TERMINAL_DNHYDROSEQ)
    )
    return result


def apply_flowpath_topology_fixes(
    gdf: gpd.GeoDataFrame, corrections: pd.DataFrame
) -> gpd.GeoDataFrame:
    """
    Apply topological corrections to the GeoDataFrame.

    Args:
        gdf: Input GeoDataFrame loaded from the geodatabase.
        corrections: DataFrame containing topology fix instructions.

    Returns:
        Corrected GeoDataFrame.
    """

    # Always skip the first column in the input corrections dataset.
    # This is expected to be the identifier used to match rows in the gdf
    lookup_col = corrections.columns[0]

    # the corrections CSV uses "flowpath_"-prefixed names for the join key and
    # the corrected downstream id, but the gdf itself just uses "id"/"toid"
    # for those same concepts. Map between the two so corrections are applied
    # to the columns that actually exist on the gdf.
    csv_to_gdf_column = {"flowpath_id": "id", "flowpath_toid": "toid"}

    for idx, row in corrections.iterrows():
        fpid = row[lookup_col]

        # get the row in the gdf corresponding to this flowpath_id
        match = gdf[gdf[csv_to_gdf_column.get(lookup_col, lookup_col)] == fpid]

        # loop over the columns in the corrections dataset,
        # skipping the first one (the identifier). Apply
        # changes to the gdf where the value in the corrections
        # dataset is not NaN.
        for col in corrections.columns[1:]:
            gdf_col = csv_to_gdf_column.get(col, col)

            # some error handling for missing columns and matches
            if (gdf_col not in gdf.columns) or (len(match) == 0) or (len(match) > 1):
                continue
            # apply correction if the value in the corrections dataset is not NaN
            if pd.notna(row[col]):
                gdf.loc[match.index, gdf_col] = row[col]

        # if requested, reverse the direction of the flowpath's geometry
        # (i.e. flip the order of its vertices) in place. Otherwise, leave
        # the geometry untouched.
        if (
            "reverse_flow_direction" in corrections.columns
            and pd.notna(row["reverse_flow_direction"])
            and bool(row["reverse_flow_direction"])
            and "geometry" in gdf.columns
            and len(match) == 1
        ):
            gdf.loc[match.index, "geometry"] = gdf.loc[match.index, "geometry"].apply(
                shapely.reverse
            )

    return gdf


def update_changed_rows(
    conn: sqlite3.Connection,
    table: str,
    before: pd.DataFrame,
    after: pd.DataFrame,
) -> None:
    """
    Write the rows that differ between two versions of a table back in place.

    Both tables are indexed by the table's fid. Updating rows, rather than
    replacing the table, keeps its fid primary key, column types and triggers.
    """
    columns = [c for c in after.columns if c != "geometry"]
    # A cell differs when its values differ, treating two missing values as equal.
    both_missing = before[columns].isna() & after[columns].isna()
    differs = (before[columns].ne(after[columns]) & ~both_missing).any(axis=1)
    assignments = ", ".join(f'"{c}" = ?' for c in columns)
    sql = f'UPDATE "{table}" SET {assignments} WHERE fid = ?'
    for fid, row in after.loc[differs, columns].iterrows():
        values = [None if pd.isna(v) else v for v in row.astype(object)]
        conn.execute(sql, [*values, int(fid)])


@app.command()
def fix_topology(
    gdb: Path = typer.Argument(
        ...,
        help="Path to the input geodatabase (.gpkg or .gdb).",
    ),
    csv: Path = typer.Argument(
        ...,
        help="Path to the CSV file describing topology corrections.",
    ),
    output: Path = typer.Argument(
        ...,
        help="Path to write the corrected geodatabase. Defaults to <gdb>_fixed.gpkg.",
    ),
) -> None:
    """Apply topological fixes to a hydrofabric geodatabase using a corrections CSV."""

    typer.echo(f"Loading geodatabase: {gdb}")
    flowpaths = gpd.read_file(gdb, layer="flowpaths")

    typer.echo(f"Loading corrections: {csv}")
    corrections = pd.read_csv(
        csv,
        comment="#",
        dtype={
            "flowpath_id": "Int32",
            "flowpath_toid": "Int32",
            "streamorder": "Int32",
        },
    )

    typer.echo(f"  {len(flowpaths)} features loaded")
    typer.echo(f"  {len(corrections)} corrections will be applied")

    typer.echo("Applying topology fixes to flowpaths...")
    corrected_flowpaths = apply_flowpath_topology_fixes(flowpaths, corrections)

    typer.echo("Applying topology fixes to network...")
    network = gpd.read_file(gdb, layer="network", fid_as_index=True)
    corrected_network = apply_flowpath_topology_fixes(network.copy(), corrections)

    # The corrections change routing (toid) but not the sequence numbers that
    # depend on it, so re-derive those. Rows in the corrections that match no
    # flowpath are skipped.
    typer.echo("Re-deriving hydroseq and dnhydroseq...")
    present = set(corrected_flowpaths["id"])
    corrected_ids = [fid for fid in corrections["flowpath_id"] if fid in present]
    resequenced = resequence_flowpaths(corrected_flowpaths, corrected_ids)
    changed = resequenced[
        (resequenced["hydroseq"] != corrected_flowpaths["hydroseq"])
        | (resequenced["dnhydroseq"] != corrected_flowpaths["dnhydroseq"])
    ]
    corrected_flowpaths[["hydroseq", "dnhydroseq"]] = resequenced[
        ["hydroseq", "dnhydroseq"]
    ]
    for column in ["hydroseq", "dnhydroseq"]:
        new_values = dict(zip(changed["id"], changed[column]))
        in_changed = corrected_network["id"].isin(new_values)
        corrected_network.loc[in_changed, column] = corrected_network.loc[
            in_changed, "id"
        ].map(new_values)

    # Copy the input to the output location, then overwrite the flowpaths
    # layer. The network table is updated row by row instead of being
    # replaced, so its fid primary key and triggers survive.
    typer.echo(f"Writing output: {output}")
    shutil.copy(gdb, output)
    corrected_flowpaths.to_file(output, driver="GPKG", layer="flowpaths")
    with sqlite3.connect(output) as conn:
        update_changed_rows(conn, "network", network, corrected_network)

    typer.echo("Done.")


if __name__ == "__main__":
    app()
