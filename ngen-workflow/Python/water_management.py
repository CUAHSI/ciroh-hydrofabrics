"""Extend the NOAA v2.2 hydrofabric with diversions and reservoirs in one DVC stage.

Run after reconciliation. Select USGS attributes by the prepared NOAA reference's COMIDs,
write a compact CSV, then link source points to prepared reference flowpaths
(SOURCE_COMID) using the NOAA method and USGS name/lake-type attributes. Then attach
them to a copy of the reconciled model-ready fabric, leaving its existing layers
unchanged. Write the CSV, reference-linked points, and extended model-ready fabric.

The extract-usgs-attributes command also rebuilds the CSV independently from a
new USGS source; --reference-gpkg selects the same regional subset as the stage.
It requires comid, gnis_id, gnis_name, and wbareatype; newer
references must still share COMIDs with the NOAA fabric for the join to be valid.

Final attachment currently assumes the integer part of network.hf_id is the reference
comid and chooses the lowest hf_hydroseq when several final flowpaths match. This
assumption still needs validation against a real generated fabric. Unmatched points
use the existing nearest-flowpath fallback within snap_meters; this is separate
from the reference method's reservoir search radius. Neither operation moves points.

Every tunable value (snap distance, reservoir search radius, LakePond chain limit, name
normalisation words, ...) comes from the `water_management` section of params.yaml via --params.
"""

import argparse
import glob
import hashlib
import shutil
import sqlite3
import sys
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
try:
    from yaml import safe_load as _yaml_load
except ModuleNotFoundError:  # the hydrofabric image ships ruamel.yaml (via conda) but not pyyaml
    from ruamel.yaml import YAML
    _yaml_load = YAML(typ="safe").load

FLOW_ID = "id"
FLOW_TO = "toid"
LINK_FIELD = "SOURCE_COMID"
USGS_ATTRIBUTE_COLUMNS = ("comid", "gnis_id", "gnis_name", "wbareatype")
USGS_SOURCE_LABEL = "USGS reference_CONUS.gpkg, layer reference_flowline (NHDPlus), via usgs_flowpath_attributes.csv"
FLAG_USED = "USED_USGS_FOR_LINK"       # True when USGS-derived attributes decided the link
FLAG_FIELDS = "USGS_DERIVED_FIELDS"    # output fields whose values come from the USGS reference
FLAG_METHOD = "LINK_METHOD"
POINT_LAYERS = ("DIVERSION_POINTS", "RESERVOIR_POINTS")


# ----------------------------------------------------------------------------- configuration

@dataclass(frozen=True)
class Config:
    """Tunable values, all read from the `water_management` section of the pipeline params.yaml."""
    snap_meters: float
    usgs_reference_layer: str
    source_crs: str
    reservoir_search_radius_m: float
    lakepond_chain_max_steps: int
    diversion_fallback_min_streamorder: int
    lake_wbareatype: str
    name_prefixes: tuple[str, ...]
    name_suffixes: tuple[str, ...]
    reservoir_extra_prefixes: tuple[str, ...]
    reservoir_extra_suffixes: tuple[str, ...]

    @property
    def reservoir_prefixes(self) -> tuple[str, ...]:
        return self.name_prefixes + self.reservoir_extra_prefixes

    @property
    def reservoir_suffixes(self) -> tuple[str, ...]:
        return self.name_suffixes + self.reservoir_extra_suffixes


def load_config(params_file: Path) -> Config:
    """Read the `water_management` section of `params_file`; every key is required."""
    section = (_yaml_load(Path(params_file).read_text()) or {}).get("water_management")
    if not isinstance(section, dict):
        raise ValueError(f"{params_file} has no 'water_management' section")
    required = {f for f in Config.__dataclass_fields__}
    missing = sorted(required - section.keys())
    if missing:
        raise ValueError(f"{params_file} water_management is missing: {', '.join(missing)}")
    values = {k: section[k] for k in required}
    for key in ("name_prefixes", "name_suffixes", "reservoir_extra_prefixes", "reservoir_extra_suffixes"):
        values[key] = tuple(str(v).lower() for v in values[key] or ())
    cfg = Config(**values)
    if not np.isfinite(cfg.snap_meters) or cfg.snap_meters <= 0:
        raise ValueError("water_management.snap_meters must be a positive finite distance")
    if cfg.reservoir_search_radius_m <= 0 or cfg.lakepond_chain_max_steps < 1:
        raise ValueError("reservoir_search_radius_m and lakepond_chain_max_steps must be positive")
    return cfg


# ----------------------------------------------------------------------------- names

def _strip_affixes(name, prefixes, suffixes) -> str:
    if not isinstance(name, str):
        return ""
    original = name.lower().strip()
    out = original
    for p in prefixes:
        if out.startswith(p):
            out = out[len(p):]
    for s in suffixes:
        if out.endswith(s):
            out = out[: -len(s)]
    out = out.strip()
    return out or original


def normalize_name(name, cfg: Config) -> str:
    """Lower-case, drop one leading direction word and one trailing hydrologic word ('' if missing)."""
    return _strip_affixes(name, cfg.name_prefixes, cfg.name_suffixes)


def normalize_name_res(name, cfg: Config) -> str:
    """Like normalize_name with the extra prefixes/suffixes used for reservoir river names."""
    return _strip_affixes(name, cfg.reservoir_prefixes, cfg.reservoir_suffixes)


# ----------------------------------------------------------------------------- USGS attribute extraction

def read_usgs_attribute_subset(
    source_gpkg: Path, source_layer: str, reference_gpkg: Path,
) -> tuple[pd.DataFrame, int]:
    """Select attributes by NOAA COMID without loading CONUS geometry or attributes.

    A temporary indexed ID table supports one source scan even when the CONUS
    layer has no COMID index. The source GeoPackage is opened read-only.
    """
    reference = pyogrio.read_dataframe(
        reference_gpkg, layer="flowpaths", columns=[FLOW_ID], read_geometry=False,
    )
    if FLOW_ID not in reference.columns:
        raise ValueError(f"NOAA reference flowpaths is missing {FLOW_ID!r}")
    comids = pd.to_numeric(reference[FLOW_ID], errors="raise")
    if comids.isna().any() or (comids % 1 != 0).any():
        raise ValueError("NOAA reference COMIDs must be non-null integers")
    comids = comids.astype("int64").drop_duplicates()
    if comids.empty:
        raise ValueError("NOAA reference contains no flowpath COMIDs")

    layer = '"' + source_layer.replace('"', '""') + '"'
    with closing(sqlite3.connect(source_gpkg.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
        columns = {row[1] for row in connection.execute(f"PRAGMA table_info({layer})")}
        missing = set(USGS_ATTRIBUTE_COLUMNS) - columns
        if missing:
            raise ValueError(
                f"USGS layer {source_layer!r} is missing required columns: {', '.join(sorted(missing))}"
            )
        if connection.execute(f"SELECT 1 FROM {layer} LIMIT 1").fetchone() is None:
            raise ValueError(f"USGS layer {source_layer!r} contains no reference reaches")
        connection.execute("CREATE TEMP TABLE requested_comids (comid INTEGER PRIMARY KEY)")
        connection.executemany(
            "INSERT INTO requested_comids VALUES (?)", ((int(comid),) for comid in comids),
        )
        selected_columns = ", ".join(f'source."{column}"' for column in USGS_ATTRIBUTE_COLUMNS)
        attrs = pd.read_sql_query(
            f"SELECT {selected_columns} FROM {layer} AS source "
            "WHERE EXISTS (SELECT 1 FROM requested_comids WHERE comid = source.comid) "
            "ORDER BY source.rowid",
            connection,
        )
    if attrs.empty:
        raise ValueError("No USGS COMIDs match the prepared NOAA reference")
    return attrs, len(comids)


def extract_usgs_attributes(
    source_gpkg: Path, out_csv: Path, source_layer: str = "reference_flowline",
    *, reference_gpkg: Path | None = None,
) -> str:
    """Extract the four-column CSV and return its source label with a SHA256 checksum.

    Read no geometry, preserve source names and lake-type values, and retain the
    first record per COMID, matching the existing reference-linking method.
    Missing columns, an empty source, or non-integer/null COMIDs are errors.
    With reference_gpkg, select only COMIDs in its prepared NOAA flowpaths.
    Partial matches are reported; zero matches are an error. Without it, the
    standalone command retains its full-layer extraction behavior.
    """
    if source_gpkg.resolve() == out_csv.resolve():
        raise ValueError("The attribute CSV must not overwrite its source geopackage")
    if reference_gpkg is not None and reference_gpkg.resolve() == out_csv.resolve():
        raise ValueError("The attribute CSV must not overwrite its NOAA reference geopackage")
    requested_count = None
    if reference_gpkg is None:
        attrs = pyogrio.read_dataframe(
            source_gpkg, layer=source_layer, columns=list(USGS_ATTRIBUTE_COLUMNS), read_geometry=False,
        )
    else:
        attrs, requested_count = read_usgs_attribute_subset(source_gpkg, source_layer, reference_gpkg)
    missing = set(USGS_ATTRIBUTE_COLUMNS) - set(attrs.columns)
    if missing:
        raise ValueError(f"USGS layer {source_layer!r} is missing required columns: {', '.join(sorted(missing))}")
    if attrs.empty:
        raise ValueError(f"USGS layer {source_layer!r} contains no reference reaches")
    attrs = attrs[list(USGS_ATTRIBUTE_COLUMNS)].copy()
    comids = pd.to_numeric(attrs["comid"], errors="raise")
    if comids.isna().any() or (comids % 1 != 0).any():
        raise ValueError("USGS reference COMIDs must be non-null integers")
    attrs["comid"] = comids.astype("int64")
    attrs = attrs.drop_duplicates("comid")
    selection_label = ""
    if requested_count is not None:
        missing_count = requested_count - len(attrs)
        selection_label = (
            f"; {len(attrs):,} of {requested_count:,} NOAA COMIDs matched; {missing_count:,} missing"
        )
        print(f"USGS attribute selection{selection_label}")
        if missing_count:
            print(
                f"Warning: {missing_count:,} NOAA COMIDs have no USGS attributes; "
                "their names and lake types remain missing",
                file=sys.stderr,
            )

    with source_gpkg.open("rb") as source:
        checksum = hashlib.file_digest(source, "sha256").hexdigest()
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    attrs.to_csv(out_csv, index=False)
    label = (
        f"USGS {source_gpkg.name}, layer {source_layer}; SHA256 {checksum}; "
        f"{len(attrs):,} unique COMIDs{selection_label}; via {out_csv.name}"
    )
    print(f"Extracted {len(attrs):,} USGS reference attributes to {out_csv}")
    return label


# ----------------------------------------------------------------------------- NOAA flowpaths

def load_flowpaths(noaa_gpkg: Path, attrs_table: Path, cfg: Config) -> gpd.GeoDataFrame:
    """NOAA `flowpaths` (id, toid, streamorde, totdasqkm) plus gnis_id, gnis_name, wbareatype.

    The three added attributes are looked up by `flowpaths.id == attrs.comid`. Blank names are
    treated as missing; `gnis_name_norm` is '' for unnamed reaches so they never match a name.
    """
    flow = pyogrio.read_dataframe(noaa_gpkg, layer="flowpaths", columns=[FLOW_ID, FLOW_TO, "streamorde", "totdasqkm"])
    flow[FLOW_ID] = flow[FLOW_ID].astype("int64")

    # Preserve blank lake types and literal names such as "NA"; only blank GNIS IDs are numeric nulls.
    attrs = pd.read_csv(
        attrs_table, usecols=list(USGS_ATTRIBUTE_COLUMNS),
        dtype={"comid": "int64", "gnis_name": "string", "wbareatype": str},
        keep_default_na=False, na_values={"gnis_id": [""]},
    )
    attrs["comid"] = attrs["comid"].astype("int64")
    attrs = attrs.drop_duplicates("comid").rename(columns={"comid": FLOW_ID})

    flow = flow.merge(attrs.assign(usgs_match=True), on=FLOW_ID, how="left")
    flow["usgs_match"] = flow["usgs_match"].fillna(False).astype(bool)
    flow["gnis_id"] = pd.to_numeric(flow["gnis_id"], errors="coerce")
    flow["streamorde"] = pd.to_numeric(flow["streamorde"], errors="coerce")
    flow["gnis_name"] = flow["gnis_name"].astype("string").str.strip().replace("", pd.NA)
    flow["gnis_name_norm"] = flow["gnis_name"].map(lambda n: normalize_name(n, cfg))
    return flow


def usgs_attribute_table(flow: gpd.GeoDataFrame, source_label: str = USGS_SOURCE_LABEL) -> pd.DataFrame:
    """Non-spatial table of every USGS-derived value attached to a NOAA flowpath, with its source."""
    out = flow[[FLOW_ID, "gnis_id", "gnis_name", "wbareatype", "usgs_match"]].copy()
    out["usgs_source"] = source_label
    return out


def provenance_table(rows: list[tuple[str, str, str]]) -> pd.DataFrame:
    """rows of (item, source, note) -> table written to the output geopackage."""
    return pd.DataFrame(rows, columns=["item", "source", "note"])


# ----------------------------------------------------------------------------- source data

def vcat(pattern: str, subset_dedup=None) -> pd.DataFrame:
    """Read every CSV matching `pattern`, concatenate, optionally de-duplicate on `subset_dedup`."""
    files = glob.glob(pattern)
    if not files:
        raise FileNotFoundError(f"No files matched: {pattern}")
    out = pd.concat([pd.read_csv(f, low_memory=False) for f in files], ignore_index=True)
    return out.drop_duplicates(subset=subset_dedup) if subset_dedup else out


def harmonise_wade(data_dir: Path) -> pd.DataFrame:
    """One row per WDID with SiteName, WaterSourceName and BeneficialUseCategory (WaDE CO/NM/UT/WY)."""
    sites = vcat(str(data_dir / "feature_sources/wade_data/*/sites.csv"), subset_dedup=["SiteUUID"])
    alloc = vcat(str(data_dir / "feature_sources/wade_data/*/waterallocations.csv"))
    sources = vcat(str(data_dir / "feature_sources/wade_data/*/watersources.csv"), subset_dedup=["WaterSourceUUID"])

    alloc["SiteUUID"] = alloc["SiteUUID"].astype(str).str.split(",")
    alloc = alloc.explode("SiteUUID").assign(SiteUUID=lambda d: d["SiteUUID"].str.strip())
    alloc = alloc[alloc["SiteUUID"].notna() & (alloc["SiteUUID"] != "")]

    wade = alloc.merge(sites, on="SiteUUID", how="inner")
    if "WaterSourceUUIDs" in wade.columns:
        wade["WaterSourceUUIDs"] = wade["WaterSourceUUIDs"].astype(str).str.split(",")
        wade = wade.explode("WaterSourceUUIDs").assign(
            WaterSourceUUID=lambda d: d["WaterSourceUUIDs"].str.strip()
        ).drop(columns="WaterSourceUUIDs")
    wade = wade.rename(columns={"SiteNativeID": "WDID"}).merge(sources, on="WaterSourceUUID", how="left")
    wade["WDID"] = wade["WDID"].astype(str).str.strip()
    return wade[["WDID", "SiteName", "WaterSourceName", "BeneficialUseCategory"]].drop_duplicates("WDID")


def build_diversion_points(data_dir: Path, region: gpd.GeoDataFrame, crs, cfg: Config) -> gpd.GeoDataFrame:
    """Lopez diversion points inside `region` that have a WaDE record, in `crs`.

    SOURCE_GNIS_ID starts as 'TBD'; `link_diversions` fills it from the linked reach.
    """
    lopez = pd.read_csv(data_dir / "feature_sources/diversions" / "diversion_points_lopez.csv")
    lopez = gpd.GeoDataFrame(lopez, geometry=gpd.points_from_xy(lopez["X"], lopez["Y"]), crs=cfg.source_crs)
    lopez = gpd.clip(lopez.to_crs(region.crs), region)

    pods = lopez.drop(columns=["geometry", "index_right", "ID", "State"], errors="ignore").copy()
    pods.columns = ["WDID", "LATITUDE", "LONGITUDE", "POI_NATIVE_ID"]
    pods["WDID"] = pods["WDID"].astype(str).str.strip()
    pods = pods.merge(harmonise_wade(data_dir), on="WDID", how="left")
    pods = pods[pods["SiteName"].notna()].copy()  # keep only points with a WaDE record

    pods = pods.assign(
        TYPE="Physical",
        SITE_NAME=pods["SiteName"],
        WATER_SOURCE=pods["WaterSourceName"],
        BENEFICIAL_CATEGORY_USE=pods["BeneficialUseCategory"],
        SOURCE_GNIS_ID="TBD",
    ).drop(columns=["SiteName", "WaterSourceName", "BeneficialUseCategory"])

    pods = gpd.GeoDataFrame(pods, geometry=gpd.points_from_xy(pods["LONGITUDE"], pods["LATITUDE"]), crs=cfg.source_crs).to_crs(crs)
    return pods[pods.within(region.to_crs(crs).union_all())].reset_index(drop=True)


def build_reservoir_points(data_dir: Path, region: gpd.GeoDataFrame, crs, cfg: Config) -> gpd.GeoDataFrame:
    """ResOps reservoirs enriched with GRanD attributes, inside `region`, in `crs`."""
    resops = pd.read_csv(data_dir / "feature_sources/reservoirs" / "updated_reservoir_attributes.csv")
    grand = pd.read_csv(data_dir / "feature_sources/reservoirs" / "GRAND.csv").rename(columns={"GRAND_ID": "DAM_ID"})
    resops = resops.merge(grand[["DAM_ID", "RIVER", "CAP_MCM", "DAM_HGT_M", "AREA_SKM", "MAIN_USE"]], on="DAM_ID", how="left")

    res = gpd.GeoDataFrame(resops, geometry=gpd.points_from_xy(resops["LONGITUDE"], resops["LATITUDE"]), crs=cfg.source_crs).to_crs(crs)
    return res[res.within(region.to_crs(crs).union_all())].reset_index(drop=True)


# ----------------------------------------------------------------------------- linking: diversions

def link_diversions(pods: gpd.GeoDataFrame, flow: gpd.GeoDataFrame, cfg: Config) -> gpd.GeoDataFrame:
    """Add SOURCE_COMID (a NOAA flowpaths.id) to each diversion.

    1. name match: normalised WATER_SOURCE equals a reach's normalised GNIS name; closest such reach.
    2. fallback: closest reach with streamorde >= `diversion_fallback_min_streamorder`.
    WATER_SOURCE and SOURCE_GNIS_ID are replaced by the linked reach's GNIS name and id.
    """
    pods = pods.copy()
    ws = pods["WATER_SOURCE"].astype("string").str.strip()
    pods["ws_norm"] = [normalize_name(w, cfg) if pd.notna(w) and w.lower() != "tbd" else "" for w in ws]

    named = flow.loc[flow["gnis_name_norm"] != "", [FLOW_ID, "gnis_id", "gnis_name", "gnis_name_norm", "geometry"]]
    cand = pods.loc[pods["ws_norm"] != "", ["WDID", "ws_norm", "geometry"]].merge(
        named.rename(columns={"geometry": "seg_geom"}), left_on="ws_norm", right_on="gnis_name_norm"
    )
    cand["dist"] = gpd.GeoSeries(cand["seg_geom"], crs=flow.crs).distance(gpd.GeoSeries(cand["geometry"], crs=flow.crs))
    best = cand.loc[cand.groupby("WDID")["dist"].idxmin()].set_index("WDID")

    out = pd.DataFrame(index=pods.index, columns=["reach", "name", "gnis", "tier"], dtype=object)
    hit = pods["WDID"].isin(best.index)
    for col, src in [("reach", FLOW_ID), ("name", "gnis_name"), ("gnis", "gnis_id")]:
        out.loc[hit, col] = pods.loc[hit, "WDID"].map(best[src]).to_numpy()
    out.loc[hit, "tier"] = "name match"

    big = flow.loc[flow["streamorde"].fillna(0) >= cfg.diversion_fallback_min_streamorder, [FLOW_ID, "gnis_id", "gnis_name", "geometry"]]
    near = gpd.sjoin_nearest(pods.loc[~hit, ["WDID", "geometry"]], big, how="left", distance_col="dist")
    near = near[~near.index.duplicated()]
    for col, src in [("reach", FLOW_ID), ("name", "gnis_name"), ("gnis", "gnis_id")]:
        out.loc[near.index, col] = near[src].to_numpy()
    out.loc[near.index, "tier"] = f"nearest order>={cfg.diversion_fallback_min_streamorder}"

    pods[LINK_FIELD] = pd.to_numeric(out["reach"]).astype("float64")
    pods["WATER_SOURCE"] = out["name"]
    pods["SOURCE_GNIS_ID"] = pd.to_numeric(out["gnis"]).astype("float64")
    pods[FLAG_METHOD] = out["tier"]
    # name matching needs USGS names; the fallback does not, but still reports the reach's USGS name/id
    pods[FLAG_USED] = out["tier"] == "name match"
    pods[FLAG_FIELDS] = "WATER_SOURCE,SOURCE_GNIS_ID"
    return pods.drop(columns="ws_norm")


# ----------------------------------------------------------------------------- linking: reservoirs

def closest_flowpath_for_reservoir(point, flow: gpd.GeoDataFrame, cfg: Config):
    """Pick the flowpath a reservoir sits on; returns (row, method).

    method is 'lakepond name match', 'lakepond nearest', 'nearest reach within radius' or
    'nearest reach anywhere'; the last two are distance fallbacks. LakePond status and GNIS names
    come from the USGS reference.

    Within `cfg.reservoir_search_radius_m`: the closest LakePond reach, preferring one whose name matches the reservoir's
    RIVER (equality, then substring); with no LakePond, the closest reach of any type.
    With nothing within the radius: the closest reach anywhere.
    """
    geom = point.geometry
    near_idx = flow.sindex.query(geom.buffer(cfg.reservoir_search_radius_m), predicate="intersects")
    local = flow.iloc[near_idx]

    if local.empty:
        return flow.loc[flow.distance(geom).idxmin()], "nearest reach anywhere"

    lake = local[local["wbareatype"] == cfg.lake_wbareatype]
    if not lake.empty:
        river = normalize_name(point.get("RIVER", ""), cfg)
        named = lake[lake["gnis_name"].notna()]
        if river and not named.empty:
            norm = named["gnis_name"].map(lambda n: normalize_name_res(n, cfg))
            matched = named[norm == river]
            if matched.empty:
                matched = named[norm.str.contains(river, regex=False, na=False)]
            if not matched.empty:
                return matched.loc[matched.distance(geom).idxmin()], "lakepond name match"
        return lake.loc[lake.distance(geom).idxmin()], "lakepond nearest"

    return local.loc[local.distance(geom).idxmin()], "nearest reach within radius"


def walk_lakepond_chain(start, flow: gpd.GeoDataFrame, cfg: Config):
    """Follow `toid` (up to `cfg.lakepond_chain_max_steps`) while the next reach is also a LakePond; return the last LakePond reach.

    Same behaviour as the original helper: a non-LakePond start is returned unchanged, and the walk
    stops at a missing/zero `toid`, an unknown id, a cycle, or the step limit.
    """
    if start is None:
        return None
    by_id = flow.set_index(FLOW_ID, drop=False)
    cur, seen = start, set()
    for _ in range(cfg.lakepond_chain_max_steps):
        if cur["wbareatype"] != cfg.lake_wbareatype or cur[FLOW_ID] in seen:
            return cur
        seen.add(cur[FLOW_ID])
        nxt = cur[FLOW_TO]
        if pd.isna(nxt) or int(nxt) == 0 or int(nxt) not in by_id.index:
            return cur
        nxt_row = by_id.loc[int(nxt)]
        if nxt_row["wbareatype"] != cfg.lake_wbareatype:
            return cur
        cur = nxt_row
    return cur


def link_reservoirs(res: gpd.GeoDataFrame, flow: gpd.GeoDataFrame, cfg: Config, progress=None) -> tuple[gpd.GeoDataFrame, int]:
    """Add SOURCE_COMID (a NOAA flowpaths.id) and POI_NATIVE_ID; return (reservoirs, n distance fallbacks)."""
    res = res.copy()
    ids, methods = [], []
    rows = res.iterrows() if progress is None else progress(res.iterrows(), total=len(res), desc="Linking reservoirs")
    for _, point in rows:
        seg, method = closest_flowpath_for_reservoir(point, flow, cfg)
        seg = walk_lakepond_chain(seg, flow, cfg)
        methods.append(method)
        ids.append(seg[FLOW_ID] if seg is not None else np.nan)
    res[LINK_FIELD] = pd.Series(ids, index=res.index).astype("float64")
    res["POI_NATIVE_ID"] = res["NID_ID"]
    res[FLAG_METHOD] = methods
    res[FLAG_USED] = True  # the LakePond flag (and names) come from the USGS reference for every reservoir
    res[FLAG_FIELDS] = LINK_FIELD
    fallbacks = sum(m.startswith("nearest reach") for m in methods)
    return res, fallbacks


# ----------------------------------------------------------------------------- reference product

def huc2_for_vpu(vpuid: str) -> str:
    """VPU ids are the HUC2 plus an optional letter suffix (03N, 10L)."""
    return vpuid[:2]


def vpu_region(wbd_shp: Path, vpuid: str, reference_gpkg: Path) -> gpd.GeoDataFrame:
    wbd = gpd.read_file(wbd_shp)
    region = wbd[wbd["huc2"] == huc2_for_vpu(vpuid)]
    if region.empty:
        raise ValueError(f"No HUC2 {huc2_for_vpu(vpuid)} in {wbd_shp}")
    if vpuid != huc2_for_vpu(vpuid):
        # Letter-suffixed VPUs occupy only part of their HUC2.
        divides = pyogrio.read_dataframe(reference_gpkg, layer="divides", columns=[])
        footprint = gpd.GeoSeries([divides.union_all()], crs=divides.crs).to_crs(region.crs)
        region = gpd.GeoDataFrame(geometry=[region.union_all().intersection(footprint.iloc[0])], crs=region.crs)
    return region


def write_layer(df: pd.DataFrame, out: Path, layer: str) -> None:
    pyogrio.write_dataframe(df, out, layer=layer, driver="GPKG", append=out.exists())


def build_reference_links(
    reference: Path, usgs_attrs: Path, data_dir: Path, vpuid: str, out: Path, cfg: Config,
    source_label: str = USGS_SOURCE_LABEL,
) -> None:
    """Build the inspectable reference-linked point product using the existing method."""
    flow = load_flowpaths(reference, usgs_attrs, cfg)
    print(f"{len(flow):,} reference flowpaths, CRS {flow.crs}")

    region = vpu_region(data_dir / "reference_data/wbd" / "WBDHU2.shp", vpuid, reference)
    pods = build_diversion_points(data_dir, region, flow.crs, cfg)
    res = build_reservoir_points(data_dir, region, flow.crs, cfg)
    print(f"{len(pods):,} diversion points, {len(res):,} reservoirs inside VPU {vpuid}")

    pods = link_diversions(pods, flow, cfg)
    res, n_fallback = link_reservoirs(res, flow, cfg)
    print(pods[FLAG_METHOD].value_counts().to_string())
    print(res[FLAG_METHOD].value_counts().to_string())
    print(f"{n_fallback} of {len(res)} reservoirs needed a distance fallback")

    provenance = provenance_table([
        ("flowpaths", f"NOAA reference fabric ({reference.name}, VPU {vpuid})", "read only; not copied"),
        ("gnis_id, gnis_name, wbareatype", source_label, "table usgs_flowpath_attributes, joined on flowpaths.id == comid; not in NOAA"),
        ("DIVERSION_POINTS", "WaDE + Lopez et al. (USGS) diversion points", "ngen-workflow/data/water_management"),
        ("RESERVOIR_POINTS", "ResOps + GRanD", "ngen-workflow/data/water_management"),
        ("DIVERSION_POINTS.SOURCE_COMID", "NOAA reference flowpaths.id", "name match uses USGS names (USED_USGS_FOR_LINK = True); fallback is NOAA-only"),
        ("RESERVOIR_POINTS.SOURCE_COMID", "NOAA reference flowpaths.id", "LakePond flag and names from USGS decide the reach (USED_USGS_FOR_LINK = True)"),
        (usgs_attrs.name, source_label, "comid, gnis_id, gnis_name, wbareatype extracted without geometry; first row per comid"),
    ])
    write_layer(pods, out, "DIVERSION_POINTS")
    write_layer(res, out, "RESERVOIR_POINTS")
    write_layer(usgs_attribute_table(flow, source_label), out, "usgs_flowpath_attributes")
    write_layer(provenance, out, "provenance")
    print(f"Wrote {out}")


# ----------------------------------------------------------------------------- model-ready attachment

def comid_crosswalk(final_gpkg: Path) -> pd.DataFrame:
    """Map each reference comid to a final flowpath, retaining the candidate count."""
    net = pyogrio.read_dataframe(final_gpkg, layer="network", read_geometry=False)
    net = net[net["hf_id"].notna() & net["id"].astype(str).str.startswith("wb-")].copy()
    net["comid"] = np.floor(pd.to_numeric(net["hf_id"], errors="coerce")).astype("Int64")
    net = net.dropna(subset=["comid"])
    net["hf_hydroseq"] = pd.to_numeric(net.get("hf_hydroseq"), errors="coerce")
    counts = net.groupby("comid")["id"].nunique().rename("N_CANDIDATE_FLOWPATHS")
    best = net.sort_values(["comid", "hf_hydroseq"], na_position="last").drop_duplicates("comid")
    return best[["comid", "id"]].merge(counts, on="comid").rename(columns={"id": "FLOWPATH_ID"})


def attach_layer(
    points: gpd.GeoDataFrame, xwalk: pd.DataFrame,
    flowpaths: gpd.GeoDataFrame, snap_meters: float
) -> gpd.GeoDataFrame:
    points = points.to_crs(flowpaths.crs)
    points["_comid"] = pd.to_numeric(points[LINK_FIELD], errors="coerce").astype("Int64")
    out = points.merge(xwalk, left_on="_comid", right_on="comid", how="left").drop(columns=["comid"])
    out["FINAL_LINK"] = np.where(out["FLOWPATH_ID"].notna(), "crosswalk", "unlinked")

    miss = out["FLOWPATH_ID"].isna()
    if miss.any():
        near = gpd.sjoin_nearest(
            out.loc[miss, ["geometry"]], flowpaths[["id", "geometry"]], how="left", max_distance=snap_meters
        )
        near = near[~near.index.duplicated()]
        hit = near["id"].notna()
        idx = near.index[hit]
        out.loc[idx, "FLOWPATH_ID"] = near.loc[idx, "id"]
        out.loc[idx, "FINAL_LINK"] = "nearest_flowpath"

    out = out.merge(flowpaths[["id", "toid"]].rename(columns={"id": "FLOWPATH_ID", "toid": "NEXUS_ID"}), on="FLOWPATH_ID", how="left")
    return out.drop(columns=["_comid"])


def attach_to_hydrofabric(final: Path, extension: Path, out: Path, snap_meters: float) -> None:
    """Copy the reconciled fabric and add points with final-network associations."""
    shutil.copyfile(final, out)
    flowpaths = pyogrio.read_dataframe(final, layer="flowpaths", columns=["id", "toid"])
    xwalk = comid_crosswalk(final)
    print(f"{len(xwalk):,} reference comids map to final flowpaths")

    for layer in POINT_LAYERS:
        points = attach_layer(pyogrio.read_dataframe(extension, layer=layer), xwalk, flowpaths, snap_meters)
        print(f"{layer}: {len(points):,} points\n{points['FINAL_LINK'].value_counts().to_string()}")
        write_layer(points, out, layer)

    provenance = pyogrio.read_dataframe(extension, layer="provenance", read_geometry=False)
    provenance.loc[len(provenance)] = [
        "FLOWPATH_ID, NEXUS_ID",
        f"{final.name} network.hf_id crosswalk",
        f"SOURCE_COMID -> wb-/nex- id; nearest-flowpath fallback within {snap_meters:g} m",
    ]
    write_layer(provenance, out, "water_management_provenance")
    print(f"Wrote {out}")


# ----------------------------------------------------------------------------- single-stage CLI

def run(args: argparse.Namespace, cfg: Config) -> None:
    points_out = args.points_gpkg
    final_out = args.out_gpkg
    points_out.parent.mkdir(parents=True, exist_ok=True)
    final_out.parent.mkdir(parents=True, exist_ok=True)
    points_out.unlink(missing_ok=True)

    if args.skip:
        args.attrs_csv.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(columns=list(USGS_ATTRIBUTE_COLUMNS)).to_csv(args.attrs_csv, index=False)
        write_layer(
            provenance_table([("water_management", "skipped", "water_management.enabled is false")]),
            points_out, "provenance",
        )
        shutil.copyfile(args.final_gpkg, final_out)
        print(f"Water management disabled; wrote {points_out} and copied {args.final_gpkg} to {final_out}")
        return

    source_label = extract_usgs_attributes(
        args.usgs_reference_gpkg, args.attrs_csv, cfg.usgs_reference_layer,
        reference_gpkg=args.reference_gpkg,
    )
    build_reference_links(
        args.reference_gpkg, args.attrs_csv, args.data_dir, args.vpuid, points_out, cfg, source_label,
    )
    attach_to_hydrofabric(args.final_gpkg, points_out, final_out, cfg.snap_meters)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    extract_parser = commands.add_parser(
        "extract-usgs-attributes", help="rebuild the compact CSV from a USGS reference geopackage",
    )
    extract_parser.add_argument("usgs_reference_gpkg", type=Path)
    extract_parser.add_argument("attrs_csv", type=Path)
    extract_parser.add_argument("--usgs-layer", default="reference_flowline")
    extract_parser.add_argument(
        "--reference-gpkg", type=Path,
        help="select only COMIDs in this prepared NOAA reference; otherwise extract the full layer",
    )
    run_parser = commands.add_parser("run", help="extract attributes, link points, and extend the reconciled fabric")
    run_parser.add_argument("reference_gpkg", type=Path, help="prepared NOAA reference (flowpaths, divides)")
    run_parser.add_argument("final_gpkg", type=Path, help="reconciled model-ready fabric (flowpaths, network)")
    run_parser.add_argument("usgs_reference_gpkg", type=Path, help="source USGS reference geopackage")
    run_parser.add_argument("data_dir", type=Path, help="water-management source directory")
    run_parser.add_argument("vpuid")
    run_parser.add_argument("attrs_csv", type=Path, help="output compact USGS attribute CSV")
    run_parser.add_argument("points_gpkg", type=Path, help="output reference-linked points for inspection")
    run_parser.add_argument("out_gpkg", type=Path, help="output extended model-ready fabric")
    run_parser.add_argument("--params", type=Path, required=True, help="params.yaml with a water_management section")
    run_parser.add_argument("--skip", action="store_true", help="write an empty CSV and skip provenance, and copy the reconciled fabric")
    args = parser.parse_args(argv)
    if args.command == "extract-usgs-attributes":
        print(extract_usgs_attributes(
            args.usgs_reference_gpkg, args.attrs_csv, args.usgs_layer,
            reference_gpkg=args.reference_gpkg,
        ))
        return 0
    inputs = {path.resolve() for path in (args.reference_gpkg, args.final_gpkg, args.usgs_reference_gpkg)}
    outputs = {args.attrs_csv.resolve(), args.points_gpkg.resolve(), args.out_gpkg.resolve()}
    if len(outputs) != 3 or inputs & outputs:
        parser.error("Output files must be distinct from each other and all input geopackages")
    try:
        cfg = load_config(args.params)
    except (OSError, ValueError, TypeError) as error:
        parser.error(str(error))
    run(args, cfg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
