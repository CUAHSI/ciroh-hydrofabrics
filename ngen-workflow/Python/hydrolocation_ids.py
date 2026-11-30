#!/usr/bin/env python3
"""Assign `hl_id` and `poi_id` to hydrolocation additions (HA-03 id rules).

Rules (docs/specs/hydrolocation-addition-spec.md, section 3.6):

- New `hl_id`/`poi_id` values start at `offset` (default 1,000,000,000), far above the NOAA v2.2
  ids (CONUS max hl_id 280,711, poi_id 197,050) and within int32, the type used by NOAA and by
  the R stages. Ids below the offset are upstream; ids at or above it are community additions.
  If the input already holds community ids, numbering continues after the largest one.
- `poi_id` is one per reference flowpath, as in NOAA: an addition on a flowpath that already has
  a `poi_id` reuses it; additions on the same flowpath without one share a single new `poi_id`.
- `hl_id` is new for every added row. Ids follow row order, so appending rows keeps earlier ids.
"""

from __future__ import annotations

import pandas as pd

DEFAULT_ID_OFFSET = 1_000_000_000
INT32_MAX = 2**31 - 1


def _next_id(existing: pd.Series, offset: int) -> int:
    """First free id: the offset, or one past the largest community id already present."""
    community = existing.dropna()
    community = community[community >= offset]
    return int(community.max()) + 1 if len(community) else offset


def flowpath_poi_lookup(existing: pd.DataFrame) -> pd.Series:
    """Map reference `flowpath_id` -> `poi_id` from existing hydrolocations.

    Raises ValueError if a flowpath has more than one `poi_id`, which would break the
    one-POI-per-flowpath rule that aggregation relies on.
    """
    pairs = existing[["flowpath_id", "poi_id"]].dropna().drop_duplicates()
    conflicts = pairs[pairs["flowpath_id"].duplicated(keep=False)]
    if not conflicts.empty:
        flowpaths = ", ".join(str(int(f)) for f in sorted(conflicts["flowpath_id"].unique()))
        raise ValueError(f"existing hydrolocations have more than one poi_id on flowpaths: {flowpaths}")
    return pairs.set_index(pairs["flowpath_id"].astype("int64"))["poi_id"].astype("int64")


def assign_ids(
    additions: pd.DataFrame,
    existing: pd.DataFrame,
    offset: int = DEFAULT_ID_OFFSET,
) -> pd.DataFrame:
    """Return a copy of `additions` with `hl_id`, `poi_id` and `poi_reused` columns.

    `additions` must have a linked `flowpath_id` on every row (rows that could not be linked or
    that duplicate existing hydrolocations are removed before this step, so they use no ids).
    `existing` is the reference `hydrolocations` table (`flowpath_id`, `poi_id`, `hl_id`).
    """
    if not 0 < offset <= INT32_MAX:
        raise ValueError(f"id offset must be between 1 and {INT32_MAX}, got {offset}")
    if additions["flowpath_id"].isna().any():
        raise ValueError("every addition needs a flowpath_id before ids are assigned")

    out = additions.copy()
    flowpaths = out["flowpath_id"].astype("int64")
    existing_poi = flowpath_poi_lookup(existing)

    # One new poi_id per flowpath that has none yet, numbered in order of first appearance.
    new_flowpaths = flowpaths[~flowpaths.isin(existing_poi.index)].drop_duplicates()
    first_poi = _next_id(existing["poi_id"], offset)
    new_poi = pd.Series(range(first_poi, first_poi + len(new_flowpaths)), index=new_flowpaths.values)

    first_hl = _next_id(existing["hl_id"], offset)
    out["hl_id"] = pd.array(range(first_hl, first_hl + len(out)), dtype="Int64")
    out["poi_id"] = flowpaths.map(pd.concat([existing_poi, new_poi])).astype("Int64").values
    out["poi_reused"] = flowpaths.isin(existing_poi.index).values

    largest = max(out["hl_id"].max(), out["poi_id"].max()) if len(out) else 0
    if largest > INT32_MAX:
        raise ValueError(f"assigned ids exceed int32 ({largest} > {INT32_MAX}); lower the offset")
    return out
