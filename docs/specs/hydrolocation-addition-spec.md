# Hydrolocation Addition: Specification and Task Tracker

**Branch:** `hydrolocation-addition` (from `water-management-feature-addition`)
**Pipeline:** `pipelines/hydrolocation_addition/` (new; existing pipelines are not changed)
**Status:** in progress (Phase 0 done; Phase 1 done; Phase 2 done; Phase 3 done; Phase 4 done; Phase 5: HA-11, HA-12 done, HA-13 deferred)
**Last updated:** 2026-11-30

## 1. Goal

Revise the "water management addition" into a generic **hydrolocation addition**: any
user-supplied point of interest (reservoirs, diversions, or anything else a modeller needs)
is added to the NOAA reference hydrofabric as a `hydrolocation`, *before* `refactor`, so that it
flows through refactor → aggregate → hfngen → reconcile and ends up as a nexus in the ngen
hydrofabric when its class is configured to do so.

Water management data becomes the first *source* of hydrolocation additions, not a special
stage bolted on after `reconcile`.

Out of scope: changing `pipelines/water_management_subset/` (the full-VPU `pipelines/water_management/`
was removed on 2026-11-30),
`pipelines/v2.2/`, `pipelines/v2.3/`, or the existing stage scripts they call. New behavior goes
into new scripts (or new copies) used only by `pipelines/hydrolocation_addition/`.

## 2. Background findings

Evidence gathered on 2026-11-29 from the Strawberry (`strawberry_14060004`) outputs of
`pipelines/water_management_subset` and from the package sources installed by
`ngen-workflow/Dockerfile` (CUAHSI/hfrefactor, CUAHSI/hfaggregate, lynker-spatial/hfngen).
The exploration notebook
[`notebooks/exploration/water_management_as_final_stage.ipynb`](../../notebooks/exploration/water_management_as_final_stage.ipynb)
covers the data-model side (USGS `event`/`poi`, NOAA `hydrolocations`, ngen `nexus`).

| # | Question | Finding |
|---|---|---|
| F1 | Are NOAA v2.2 reference flowpath ids COMIDs? | Yes. All 1,166 `flowpaths.id` in the subset reference exist as `comid` in USGS `reference_flowline`. Linking a point to a COMID at the reference level is valid. |
| F2 | Why did the COMID crosswalk in `water_management.py` never match? | `R/reconcile.Rmd` rewrites `network.hf_id` to the internal `flowline_id`. The COMID is still available before reconcile (`aggregate_distribution.gpkg` `network.hf_id`, `ngen_hydrofabric.gpkg` `network.reference_id`), but with the new design no post-hoc crosswalk is needed (F3). |
| F3 | Does refactor carry hydrolocations? | Yes. `hfrefactor:::.clean` reads the input `hydrolocations` layer, treats `flowpath_id` as the NHDPlusV2 COMID, and re-indexes it to the refactored `flowpath_id` through the `member_COMID` lookup. A point written to the reference `hydrolocations` with `flowpath_id = COMID` is carried automatically. |
| F4 | Does refactor split flowlines at hydrolocations? | Only if passed as `events` (argument or a gpkg layer named `events`) with `flowpath_id, REACHCODE, FromMeas, ToMeas, REACH_meas` (+ optional `identifier`). This is the USGS *event* concept. `R/refactor.r` has this commented out, so today a POI sits at the outlet of the whole reference flowpath it is on. |
| F5 | Does aggregation honor POIs? | `hfaggregate::aggregate_to_distribution(pois = )` accepts `flowpath_id, poi_id` and does not aggregate across them. `R/aggregate.Rmd` only passes `pois` to `aggregate_to_outlets`, whose output `hfngen` does not use. Hence `poi_id` is null in `aggregate_distribution.gpkg` and in ngen, and `nexus.poi_id` / `hydrolocations.nex_id` are empty (notebook Q3). |
| F6 | Will hfngen/reconcile carry POIs once aggregation has them? | `hfngen::build_nextgen` keeps `flowpaths.poi_id` and joins `hydrolocations` by `poi_id`; `reconcile.Rmd` builds `poi_id → id, nex_id, hf_id` from `network`. Expected to work once F5 is fixed; to be verified (HA-09). HA-08 run: `poi_id` reaches the reconciled layers (17 nexuses with `poi_id`, 17 `pois`, all 32 POI-class hydrolocations with a `nex_id`), but hfngen names nexus `nex-X` after the flowpath it drains *into* (`fp-4 → nex-3 → fp-3`), so reconcile's `nex_id = nex-<own flowpath>` is the POI flowpath's inlet nexus (e.g. `grand-488` on `wb-5`: `nex_id = nex-5 → wb-5`; outlet is `wb-5 → nex-4`). HA-09 must use the flowpath's `toid`. **HA-09 done:** `R/reconcile_pois.Rmd` (pipeline-only copy) uses the flowpath's `toid` for `pois.nex_id`, `hydrolocations.nex_id`, and the `nexus.poi_id` join (`grand-488` → `nex-4`). Water-management setting: 17/17 `pois` and 32/32 POI-class hydrolocations have `nex_id` = `flowpaths.toid` of their `id`, all in `nexus`; one nexus (`nex-1`) receives two POI flowpaths (gage `nwis-09288500` on the mainstem, dam `nid-UT50499` on a tributary), so 16 nexuses carry a `poi_id` (decision log). Default `""`: output identical to `reconcile.Rmd`'s. |
| F7 | Community template fit | The `06-hydrolocations` template fields (version, VPU, `hl_reference`, `hl_link`, `hl_source`, target flowpath id, lat, lon, EPSG) map onto the NOAA `hydrolocations` schema. The template is still in flux: issue [#2](https://github.com/lynker-spatial/community.fabric/issues/2) reported the validator asking for a "Target Flowpath ID" that the template lacked; as of 2026-11-29 the template has a required "Target Flowpath ID(s)" field. The template's `hl_reference` holds a *type* (`usgs-gage`) while NOAA's `hl_reference` is `<hl_type>-<hl_link>`. |
| F8 | Possible duplicates with existing hydrolocations | ResOps `DAM_ID` is a GRanD id; VPU 14 already has 59 `grand` hydrolocations (`hl_link` = GRanD id). NID, wbout and NWS `reservoir`/`lake` types may also overlap. |
| F9 | Upstream id ranges and POI structure | NOAA v2.2 `hydrolocations`, all 21 VPUs (280,711 rows; v2.3 pipelines read the same files): `hl_id` = 1..280,711, contiguous and unique nationally; `poi_id` = 1..197,050, exactly one per reference flowpath (no flowpath has two, no `poi_id` spans two flowpaths); 1.26 hydrolocations per `poi_id` on average (VPU 14, up to 10). `hl_reference` is not unique (`grand-448` sits on two VPU 14 flowpaths). Both ids are int32 in the gpkg, and `reconcile.Rmd` casts `poi_id` with `as.integer`. |
| F10 | One POI per flowpath after refactor? | No. `hfrefactor:::.clean` keeps `poi_id`/`hl_id` unchanged and re-indexes `flowpath_id`, so when refactor collapses several reference flowpaths into one, that flowpath carries several `poi_id`s (Strawberry: 4 of 52 refactored flowpaths, e.g. flowpath 6 has 100763 `nwis-09288400` and 100785 `grand-488`/`nid-UT10136`/...). `aggregate_to_distribution` `left_join`s `(flowpath_id, poi_id)` onto flowpaths, so passing such pairs unchanged would duplicate flowpath rows. |
| F11 | How do the official NOAA v2.2 NextGen hydrofabric and ours treat hydrolocations? | Compared on the Strawberry domain: NOAA reference (`water_management_subset/.../reference/vpu/reference_hydrofabric.gpkg`), official `conus_nextgen.gpkg` (Lynker v2.2), ours (`.../ngen/ngen_hydrofabric_reconciled.gpkg`). **Official:** `hydrolocations` is an attribute table (`hl_x`/`hl_y`, no geometry); all 14 bridges (`nbi`) are dropped; every remaining row (87/87) has a `nex_id` (gages often sit upstream of their nexus point, at the flowpath outlet); `lake`/`lakeparm`/`reservoir`/`rfc` points are in the `lakes` layer (linked by `poi_id`); vocabulary differs (`gages`, `resops`, `wbin`, `ar`; `hl_reference` = type, `hl_uri` = `<type>-<link>`). VPU 14: 3,546 nexuses carry POIs and only 1 nexus has two. **Ours:** keeps a `hydrolocations` point layer with all types, bridges included (83 rows), no `lakes` layer, and `nex_id` empty everywhere because no POIs reach aggregation (F5). The community process (`community.fabric` issue → `export_hydrofabric_issues.py` CSV) assigns no `hl_id`/`poi_id`; there is no published rule for how official builds index or number new hydrolocations. |
| F12 | Where do points sit on their flowpath? | VPU 14 reference `reachmeas` (0 = outlet): dams median 0 (NHD breaks flowlines at dams), bridges median 48. Strawberry water-management points: the two ResOps reservoirs are on 0.1/0.8 km flowpaths and already exist as `grand`/`nid` hydrolocations; the 5 diversions are 0.3-5.3 km from their linked flowpath (water-right locations linked by name/stream order), so a split position on the channel is not meaningful. `hfrefactor::refactor(avoid = )` keeps listed flowpaths from collapsing without splitting them. |

### 2.1 Relation to the earlier placement decision

[`docs/research/water-management-stage-placement.md`](../research/water-management-stage-placement.md)
(2026-11-28) recommended keeping water management after `reconcile`, mainly to avoid ~1,318
diversion points splitting catchments and changing ids that downstream tools depend on.
This spec keeps that concern but separates two things that the earlier design coupled:

- **Data model:** every addition becomes a `hydrolocation` in the reference (always).
- **Network effect:** which `hl_class` values force a nexus is a parameter
  (`aggregate.poi_classes`). Diversions can be carried as hydrolocations without forcing nexus
  locations until a modelling need exists.

## 3. Design

### 3.1 Stage flow (`pipelines/hydrolocation_addition/dvc.yaml`)

Stages marked *new* are added; all others are copied unchanged from
`pipelines/water_management_subset/dvc.yaml` with outputs redirected to
`ngen-workflow/output/hydrolocation_addition/<domain.name>/`.

```
prepare
  → subset
  → reference_corrections                (topology.csv; unchanged)
  → harmonize_sources          [new]     source data → hydrolocation_additions rows + attribute tables
  → hydrolocation_addition     [new]     additions CSV(s) → reference `hydrolocations` (generic)
  → build_fac_vrt / build_fdr_vrt
  → refactor                   [changed]  carries hydrolocations (F3); POI flowpaths kept from collapse (`avoid`, HA-08)
  → aggregate                  [changed]  pass hydrolocations of `aggregate.poi_classes` as `pois` (F5, HA-08)
  → hfngen → minimal_attributes → vaa
  → reconcile                  [changed]  POI nex_id = flowpath outlet (`toid`); shared nexuses reported (HA-09);
                                          writes ngen_hydrofabric_reconciled_base.gpkg (HA-10)
  → hydrolocation_attributes   [new]     join source attribute tables to the final gpkg by hl_reference;
                                          writes the final ngen_hydrofabric_reconciled.gpkg (HA-10)
  → hydrolocation_checks       [new]     checks in §3.5 (HA-11)
```

`harmonize_sources` runs after `reference_corrections` because linking depends on the
corrected topology. The removed stages are `subset_inputs` (folded into `harmonize_sources`) and
`water_management` (replaced by `hydrolocation_addition` + `hydrolocation_attributes`).

### 3.2 Contribution table: `hydrolocation_additions.csv`

One row per feature. Mirrors the community `06-hydrolocations-additions` template so a row can
be submitted upstream unchanged (export helper HA-13, deferred). Users can hand-write it, like `topology.csv`; source
harmonizers (§3.3) generate it.

| Column | Required | Community template field | Notes |
|---|---|---|---|
| `hl_type` | yes | `HL Reference(s)` (type part) | e.g. `reservoir`, `diversion`, `nwis`. Combined with `hl_link` into NOAA `hl_reference = <hl_type>-<hl_link>`. |
| `hl_link` | yes | `HL Link (Internal ID / Unique Identifier)(s)` | Id in the source system (GRanD id, WDID, ...). `(hl_type, hl_link)` must be unique. |
| `latitude`, `longitude` | yes | `Latitude(s)`, `Longitude(s)` | Point location. |
| `epsg` | yes | `EPSG Code(s)` | CRS of the coordinates. |
| `hl_source` | no | `HL Source (Optional)` | Data provider; defaults to the `contributor` param. |
| `hl_class` | no | – | NOAA class (`dam`, `reservoir`, `waterbody`, `gage`, `diversion`, ...). Defaults from a `hl_type → hl_class` map in params. Drives `aggregate.poi_classes`. |
| `flowpath_id` | no | `Target Flowpath ID(s)` | Reference flowpath id (COMID). When given it is used as-is (validated to exist); otherwise the generic linker chooses it. Required by the template, so fill it from the linker output (`hydrolocation_additions_report.flowpath_id`) before submitting. |
| `vpuid` | no | `VPU(s)` | Checked against the pipeline VPU. |
| `link_method` | no | – | Filled by harmonizers to record how `flowpath_id` was chosen. |
| `description` | no | `Describe the new hydrolocation(s) / Additional Details` | Free text. |

`hl_uri`, `hl_id`, `poi_id`, `pathmeas`, `reachmeas` are computed by `hydrolocation_addition`.

Implemented in HA-02: validator `ngen-workflow/Python/hydrolocation_additions_schema.py`
(`load_additions` for the pipeline, CLI for users), example and full rules plus the template mapping in
[`ngen-workflow/data/hydrolocation_addition/`](../../ngen-workflow/data/hydrolocation_addition/README.md),
tests in `tests/scripts/test_hydrolocation_additions_schema.py`. Rules beyond the table above:
unknown columns are errors; `hl_type`/`hl_class` are `[a-z0-9_]+` (no `-`, so `hl_reference` splits
cleanly); a row with no `hl_class` and an `hl_type` without a default class is an error; for a
projected EPSG, `latitude`/`longitude` hold y/x.

### 3.3 Source harmonizers

A harmonizer turns one source dataset into (a) rows of `hydrolocation_additions.csv` and (b) an
attribute table keyed by `hl_reference` with the source-specific fields. Water management is the
first harmonizer, built from the tested functions in `ngen-workflow/Python/water_management.py`
(imported, not edited):

- Diversions: Lopez points + WaDE (`build_diversion_points`, `harmonise_wade`), linked with
  `link_diversions` (USGS GNIS name match, stream-order fallback). `hl_type = diversion`,
  `hl_link = WDID`.
- Reservoirs: ResOps + GRanD (`build_reservoir_points`), linked with `link_reservoirs`
  (LakePond name match, chain walk, distance fallback). `hl_type = resops`, `hl_link = DAM_ID`
  (the GRanD id; HA-07 skips it when `grand-<DAM_ID>` already exists).
- USGS attributes (`gnis_id`, `gnis_name`, `wbareatype`) are still joined by COMID from
  `reference_CONUS.gpkg` (`extract_usgs_attributes`); this is valid at the reference level (F1).
- The chosen reference flowpath goes into `flowpath_id`, the rule into `link_method`.

Implemented in HA-06: `ngen-workflow/Python/harmonize_water_management.py`, wrapper
`ngen-workflow/bash/run-harmonize-sources.sh`, DVC stage `harmonize_sources` (after
`reference_corrections`), tests in `tests/scripts/test_harmonize_water_management.py`. Details:

- Settings: the `water_management` section of the pipeline `params.yaml`, copied unchanged from
  `water_management_subset` and read with `water_management.load_config` (the stage mounts
  `params.yaml` into the container, as the baseline `water_management` stage does).
  `water_management.snap_meters` is unused here (it only applies to the baseline's attachment to
  the reconciled fabric). `enabled: false` writes a header-only additions CSV, empty attribute
  tables and a `skipped` provenance row.
- Clipping replaces `subset_inputs`: the sources are clipped in memory to the union of the
  corrected reference's `divides` (`build_diversion_points`/`build_reservoir_points` with that
  region), so no clipped copy of `data/water_management` is written and `reference_data/wbd/` is
  not needed.
- Additions columns: `latitude`/`longitude` are the source coordinates, `epsg` comes from
  `water_management.source_crs`, `hl_source` is `WaDE` / `ResOpsUS`, `hl_class` is left to the
  defaults, `vpuid` is the pipeline VPU, `description` is the WaDE site name / dam name. A point
  without a linked flowpath gets empty `flowpath_id` and `link_method` (the generic linker then
  chooses). The table is checked with `hydrolocation_additions_schema.find_problems` before it is
  written, and repeated `(hl_type, hl_link)` are dropped (first kept) and reported.
- Outputs under `output/hydrolocation_addition/<domain>/harmonized/`:
  `water_management_additions.csv` (read by `hydrolocation_addition`),
  `water_management_attributes.gpkg` (non-spatial tables `diversion_attributes`,
  `reservoir_attributes` keyed by `hl_reference`, plus `usgs_flowpath_attributes` and
  `provenance`, for HA-10) and `usgs_flowpath_attributes.csv`.

### 3.4 Generic indexing (`hydrolocation_addition`)

Input: corrected reference gpkg + one or more additions CSVs. Output: a copy of the reference
gpkg with rows appended to `hydrolocations` (same schema as the NOAA layer) and an
`hydrolocation_additions_report` table.

1. Validate the CSV (required columns, unique `(hl_type, hl_link)`, valid EPSG, VPU).
2. Transform points to the reference CRS.
3. `flowpath_id`: keep a supplied value if it exists in `flowpaths.id`; otherwise nearest
   flowpath within `hydrolocation_addition.snap_meters`; otherwise report as unlinked and skip.
4. Compute `reachmeas` (point projected onto the flowpath, scaled to `frommeas`..`tomeas`) and
   `pathmeas`, so the rows can be used as refactor events later (HA-14).
5. Detect rows that already exist in the hydrofabric and skip them (HA-07), so duplicates are
   never added. A row is "already available" when any of these match an existing hydrolocation:
   1. same `hl_reference` (`<hl_type>-<hl_link>`);
   2. same `hl_link` and a mapped equivalent `hl_type` (e.g. ResOps `DAM_ID` = GRanD id vs.
      existing `grand`; NID id vs. `nid`), configured in params;
   3. same `flowpath_id` and same `hl_class` within `hydrolocation_addition.duplicate_distance_m`
      (spatial check, reported separately because it is weaker evidence).
6. Assign `hl_id` and `poi_id` to the remaining rows (§3.6), so skipped rows use no ids.
7. Print a clear summary to the pipeline log and write it to the report table, for example:

   ```
   Hydrolocation additions: 1,355 submitted
     already in the hydrofabric (skipped): 59
       by hl_reference: 12 | by mapped id (grand, nid): 47 | by location + class: 0
     unlinked to a flowpath (skipped): 3
     added: 1,293
   By hl_type: reservoir 35 submitted, 33 already available, 2 added; diversion 1,318 submitted, 0 already available, 1,290 added, 3 unlinked
   ```

   Each skipped row is listed in `hydrolocation_additions_report` with the existing `hl_id` it
   matched and the matching rule, so the decision can be audited.

Implemented in HA-04: `ngen-workflow/Python/hydrolocation_addition.py` (`add_hydrolocations`; CLI
for one or more CSVs), wrapper `ngen-workflow/bash/run-hydrolocation-addition.sh`, DVC stage
`hydrolocation_addition` with params `hydrolocation_addition.{enabled, contributor, snap_meters,
id_offset}` (HA-06 removed `additions_csv`: the stage always reads the `harmonize_sources` CSV, whose
path `dvc.yaml` builds from `domain.name`), tests in `tests/scripts/test_hydrolocation_addition.py`. Output:
`reference/reference_hydrofabric_hydrolocations.gpkg`, read by `refactor`; `reconcile` keeps
reading the corrected reference (it uses only `flowpaths` and `network`, which are unchanged).
Details:

- A header-only CSV (valid columns, no rows) is accepted as 0 submitted (HA-06): the reference
  is copied, the report is empty. Missing columns are still errors, and the standalone validator
  CLI still reports `no rows`.
- `(hl_type, hl_link)` must be unique across all CSVs, not only within one file (checked on the
  derived `hl_reference = <hl_type>-<hl_link>`; the CSV has no `hl_reference` column).
- Step 3: a supplied `flowpath_id` missing from the (domain) reference is reported as unlinked,
  never replaced by the nearest flowpath; nearest-flowpath ties go to the lowest id.
  `link_method` keeps the harmonizer's value, else `supplied` or `nearest within <snap> m`.
- Step 4 follows the NOAA layer (checked on VPU 14): flowpath geometry ends at the outlet,
  `pathmeas` = percent of the flowpath length from the outlet, `reachmeas = frommeas + (tomeas -
  frommeas) * pathmeas / 100`. The point keeps its own location (not snapped), as in NOAA.
- `hl_uri` is filled for types with a NOAA URI pattern (`nwis`, `lid`, `rfc`, `nid`, `huc12`),
  empty otherwise.
- Report columns: `source_file`, `source_row`, `status` (`added`, `unlinked`, `duplicate`),
  `reason`, `duplicate_rule`, `matched_hl_id`, `matched_hl_reference`, `flowpath_id`,
  `link_method`, `link_distance_m`, measures, ids and `poi_reused`.

Implemented in HA-07 (`find_duplicates`, between linking and `assign_ids`): params
`hydrolocation_addition.duplicate_distance_m` (default 100) and
`hydrolocation_addition.equivalent_hl_types` (default `resops=grand,lake=lakeparm`; comma-separated
groups of `=`-joined types, passed to the script as a string because the container has no PyYAML).
Details:

- Rules are checked in order and the first match is reported (`duplicate_rule` = `hl_reference`,
  `mapped id` or `location + class`). Several matches: lowest `hl_id` for rules 1-2, nearest point
  (then lowest `hl_id`) for rule 3.
- Rules 1 and 2 also apply to unlinked rows, which are then reported as `duplicate`: a feature
  that is already present is not a linking problem. Rule 3 needs a flowpath, so it checks linked
  rows only.
- Equivalences: ResOps `DAM_ID` is the GRanD id (`resops=grand`, F8); NWS `lake` and `lakeparm`
  carry the same NHD waterbody COMID (VPU 14: `lake-11965847`/`lakeparm-11965847`). A NID id
  submitted as `nid` and an NWS id as `reservoir` match by rule 1, so they need no mapping.
- Matches are checked against the input `hydrolocations` only, not among the submitted rows;
  rerunning on a previous output skips the rows it added (rule 1).
- The CLI prints one `already available:` line per skipped row, as it does for unlinked rows.

Tested in HA-05 (`tests/scripts/test_hydrolocation_addition.py`; validation and id rules also in
the HA-02/HA-03 test files): per-file validation errors reported together, defaults reaching the
layer; linking (nearest ties, `snap_meters` limit, supplied id kept over a nearer flowpath,
unknown supplied id unlinked, `link_method`); measures at the outlet, upstream end, bends,
off-line and beyond-end points; ids across CSVs and on a rerun over a previous output; `hl_uri`,
untouched layers, report, summary, CLI, the bash wrapper (enabled, disabled, bad arguments); and
the example CSV on the Strawberry reference (skipped when that output is missing). Duplicate
tests come with HA-07 (same file): each rule, rule order, nearest match for rule 3, unlinked
rows matched by id, rerun on a previous output, report layer, summary and CLI, and parsing of
`equivalent_hl_types`; the Strawberry test checks that `resops-493` is skipped as `grand-493`.

### 3.5 Hydrolocation checks

- Every added row is present in the refactored `hydrolocations` and the final ngen
  `hydrolocations`.
- Every hydrolocation whose class is in `aggregate.poi_classes` has a non-empty `nex_id`, and its
  nexus lies at the outlet of the flowpath it was indexed to, except POIs shadowed by refactor
  (§3.6 rule 4), which are listed instead. When several POI flowpaths drain into the same nexus,
  `nexus.poi_id` names only one of them (HA-09); the others are listed in
  `ngen/nexus_poi_conflicts.csv`.
- No hydrolocation is lost: every row of the reference `hydrolocations` (existing + added) inside
  the domain network is in the final ngen `hydrolocations` layer, with or without `nex_id`.
- Report catchment/nexus counts against the `water_management_subset` baseline.

### 3.6 Id rules (HA-03)

Implemented for the reference level in `ngen-workflow/Python/hydrolocation_ids.py`
(`assign_ids`), tested in `tests/scripts/test_hydrolocation_ids.py`; used by HA-04. Evidence: F9, F10.

1. **No collisions with upstream ids.** New `hl_id` and `poi_id` start at
   `hydrolocation_addition.id_offset` (default 1,000,000,000; added to params with the HA-04
   stage). This is >3,500× the NOAA v2.2 maxima (F9), leaves room for upstream growth, and keeps
   ids within int32 (max 2,147,483,647) as required by the gpkg layer and `reconcile.Rmd`. Ids
   below the offset are upstream; ids at or above it are community additions, so they are easy
   to recognize. If the input already holds community ids, numbering continues after the largest
   one. The offset must be 1..int32 max, and allocation fails rather than overflow int32. This is
   a local convention: the community process defines no id rule (its export script submits rows
   without `hl_id`/`poi_id`; Lynker assigns ids in the official build, F11), so ids are not
   expected to match official ones.
2. **Stable, row-ordered allocation.** A new `hl_id` per added row, in input order (CSVs in the
   order given, rows in file order). Appending rows keeps the ids of earlier rows. Rows skipped
   as unlinked or duplicate (§3.4 steps 3, 5) get no ids. `hl_reference` remains the stable key
   across runs; ids are not.
3. **One `poi_id` per reference flowpath (reuse for co-located points).** As in NOAA (F9), a POI
   is a flowpath outlet, and every hydrolocation on that flowpath shares its `poi_id`. An addition
   on a flowpath that already has a `poi_id` reuses it (`poi_reused` in the report); additions
   on the same flowpath with no existing POI share one new `poi_id`, numbered in order of first
   appearance. Input with two `poi_id`s on one flowpath is rejected. When refactor events split
   flowpaths at points (HA-14), "co-located" will mean same flowpath *and* same split segment.
4. **One `poi_id` per refactored flowpath for aggregation (decided in HA-08).** After
   refactor, collapsed flowpaths can carry several `poi_id`s (F10), which `aggregate_to_distribution`
   cannot take. Only POIs whose `hl_class` is in `aggregate.poi_classes` are affected; all others
   are carried as hydrolocations regardless. Both steps are applied, in this order
   (`R/refactor_pois.r`, `R/aggregate_pois.Rmd`):
   1. Pass the selected POI flowpaths (reference COMIDs) to `hfrefactor::refactor(avoid = )`,
      which excludes them from collapse *without* splitting them (they are not events). On
      Strawberry this leaves no refactored flowpath with two selected POIs, for the default and
      the official class set.
   2. Fallback for any flowpath that still carries several selected POIs: keep the POI on the
      most downstream reference member (lowest reference `hydroseq`; ties → lowest `poi_id`), as
      that is where the outlet nexus sits. The others are *shadowed*: their hydrolocations stay
      in the layer without an own nexus, and `aggregate/poi_report.csv` lists them (`status`
      `shadowed`, with `kept_poi_id`). Without step 1, the official class set shadows 12
      hydrolocations on Strawberry.

## 4. Task list

Status: `todo` · `doing` · `done` · `blocked`. Update this table as work progresses.

| ID | Task | Depends on | Status |
|---|---|---|---|
| **Phase 0: scaffold** | | | |
| HA-01 | Create `pipelines/hydrolocation_addition/` (`dvc.yaml`, `params.yaml`, `README.md`) as a copy of `water_management_subset` with outputs under `output/hydrolocation_addition/<domain>/` and without `subset_inputs`/`water_management`. Run it and confirm outputs up to `reconcile` match the baseline. | – | done |
| **Phase 1: contribution format** | | | |
| HA-02 | Define the `hydrolocation_additions.csv` schema (§3.2): Python validator, example CSV under `ngen-workflow/data/hydrolocation_addition/`, and a short doc of the mapping to the community template. | HA-01 | done |
| HA-03 | Define id rules: `hl_id`/`poi_id` allocation that cannot collide with upstream ids (e.g. offset param), `poi_id` reuse for co-located points, and one `poi_id` per flowpath for aggregation. | HA-02 | done |
| **Phase 2: generic indexing** | | | |
| HA-04 | Implement `ngen-workflow/Python/hydrolocation_addition.py` + bash wrapper + DVC stage (§3.4). | HA-02, HA-03 | done |
| HA-05 | Unit tests for validation, linking, measures, ids, duplicates (`tests/`). | HA-04 | done |
| **Phase 3: water-management harmonizer** | | | |
| HA-06 | Implement `harmonize_water_management.py` (§3.3) producing additions rows + attribute tables; DVC stage `harmonize_sources` that also clips to the domain (replaces `subset_inputs`). | HA-02 | done |
| HA-07 | Duplicate detection against existing hydrolocations (§3.4 steps 5 and 7): matching rules by `hl_reference`, mapped ids (GRanD ↔ `grand`, NID ↔ `nid`, NWS `reservoir`/`lake`) and location + class; the `hl_type` for ResOps reservoirs; the log summary ("x submitted, y already available, z added") and the audit rows in `hydrolocation_additions_report`. Tests cover each rule. Done before HA-06, tested on synthetic data and the example CSV; rechecked on the HA-06 Strawberry output: both ResOps rows skipped by mapped id (`grand-488`, `grand-493`), no existing `diversion`-class point, nearest existing point of any class 332 m from a new diversion, so `duplicate_distance_m` = 100 stays. | HA-04, HA-06 | done |
| **Phase 4: POIs drive the network** | | | |
| HA-08 | New `R/aggregate_pois.Rmd` (copy of `aggregate.Rmd`) passing refactored hydrolocations filtered by `aggregate.poi_classes` as `pois` to `aggregate_to_distribution`, reduced to one `poi_id` per refactored flowpath (§3.6 rule 4: refactor `avoid` first, shadowing fallback). Choose the default class list by running Strawberry with no POIs, dams/reservoirs only, and the official class set (F11), comparing catchment/nexus counts against the baseline. Proposed tiers: carry-only (diversions, bridges), POI (dams/reservoirs, possibly gages/waterbodies/HUC12), split (none by default, HA-14). Done: opt-in, default `""` (baseline network); water-management setting `dam,reservoir,gage,waterbody` gives on Strawberry 706 → 719 catchments, 276 → 289 nexuses, 17 POIs (32 hydrolocations), 0 shadowed, 0 lost (decision log). | HA-04 | done |
| HA-09 | Verify `poi_id`/`nex_id` flow through hfngen and `reconcile`; if `reconcile.Rmd` needs changes, use a copy for this pipeline only. Found in HA-08 (F6): `poi_id` reaches the reconciled `nexus`/`pois`/`hydrolocations`, but `reconcile.Rmd` sets `nex_id = nex-<flowpath>`, which hfngen names after its *downstream* flowpath, so it is the nexus flowing into the POI's flowpath, not its outlet (the flowpath's `toid`). Done: `R/reconcile_pois.Rmd` + `bash/run-reconcile-pois.sh` use `toid`; shared nexuses keep the lowest-`hydroseq` POI on `nexus.poi_id` and are listed in `ngen/nexus_poi_conflicts.csv` (F6, decision log). | HA-08 | done |
| HA-10 | `hydrolocation_attributes` stage: join harmonizer attribute tables to the final gpkg by `hl_reference`. Done: `Python/hydrolocation_attributes.py` + `bash/run-hydrolocation-attributes.sh`; `reconcile` writes `ngen_hydrofabric_reconciled_base.gpkg`, this stage writes the final `ngen_hydrofabric_reconciled.gpkg` (base layers unchanged) with `diversion_attributes`/`reservoir_attributes` (+ `fabric_hl_reference`), `hydrolocation_classes`, `hydrolocation_provenance` (decision log). Strawberry: 5/5 diversions, 2/2 reservoirs (duplicates → `grand-488`/`grand-493`) linked; 88/88 classes. | HA-06, HA-09 | done |
| **Phase 5: checks and docs** | | | |
| HA-11 | `hydrolocation_checks` stage implementing §3.5. Done: `Python/check_hydrolocations.py` + `bash/run-check-hydrolocations.sh` write `checks/hydrolocation_checks.csv` and fail on hard errors (decision log). Strawberry, default: 5/5 added, 88/88 kept, 706 / 276 = baseline; water-management setting: 32/32 POI-class on their outlet nexus, 0 shadowed, 1 shared nexus, 719 / 289. | HA-09 | done |
| HA-12 | Docs: pipeline README, root `README.md` stage reference, `GLOSSARY.md` term "Hydrolocation Addition", notebook section showing added hydrolocations reaching nexus. Done: `GLOSSARY.md` terms Hydrolocation, Point of Interest (POI), Hydrolocation Addition (an Enhancement); root `README.md` section "Hydrolocation addition"; pipeline README POI wording and links; new notebook `notebooks/hydrolocation_addition/water_management_as_hydrolocations.ipynb` (committed DVC outputs only), next to the unchanged exploration notebook, renamed `water_management_as_final_stage.ipynb` for the comparison. The `validate` stage is renamed `hydrolocation_checks` (decision log). | HA-11 | done |
| HA-13 | Export helper: additions CSV → community template text (single / many mode) for upstream submission. Not needed by the pipeline, which reads the additions CSV directly; only for submitting additions to `lynker-spatial/community.fabric` (decision log). | HA-02 | deferred |
| **Phase 6: later** | | | |
| HA-14 | Refactor events behind a flag (`refactor.use_events`): build the `events` layer from added hydrolocations (`REACHCODE`, `FromMeas`, `ToMeas`, `REACH_meas`) so the flowline is split at the point. | HA-11 | todo |
| HA-15 | Full-VPU variant of the pipeline. | HA-11 | todo |
| HA-16 | Decide whether diversions force nexus locations (VPU 14 has ~1,318), using §2.1 and HA-15 results. | HA-15 | todo |
| HA-17 | Link carried hydrolocations to the network without changing it: every final hydrolocation outside `aggregate.poi_classes` gets `id` = its final flowpath (reference COMID → refactored → aggregated flowpath) and `nex_id` = that flowpath's outlet (`toid`), as in the official v2.2 build (F11: every non-bridge hydrolocation has a `nex_id`, gages often upstream of it) and the final-stage `water_management` stage (`FLOWPATH_ID`/`NEXUS_ID`). Today `reconcile` fills them only through POIs in the network, so with the default `poi_classes: ""` no hydrolocation has them (Strawberry: 0/88; the 5 added diversions can only be placed spatially). Decide whether bridges are included, and extend `hydrolocation_checks` (every in-domain hydrolocation has an `id`). | HA-11 | todo |

## 5. Decisions

| Date | Decision |
|---|---|
| 2026-11-29 | Additions enter the NOAA reference `hydrolocations` before `refactor`; existing pipelines are untouched. |
| 2026-11-29 | Start from `water_management_subset` (Strawberry); full VPU later (HA-15). |
| 2026-11-29 | All hydrolocations (existing + added) can force nexus locations, filtered by `hl_class` in params. |
| 2026-11-29 | Refactor events are a later, flag-controlled task (HA-14). |
| 2026-11-29 | Keep using USGS reference attributes, joined by COMID, to link reservoirs and diversions. |
| 2026-11-29 | Features already in the hydrofabric are never added again; the pipeline log states how many of the submitted hydrolocations were already available and why (HA-07). |
| 2026-11-29 | `docs/research/water-management-stage-placement.md` is scoped to the `water-management-feature-addition` branch only. |
| 2026-11-29 | Contribution CSV mirrors the community `06-hydrolocations-additions` template, plus optional `flowpath_id`, `hl_class`, `link_method`. |
| 2026-11-29 | Unknown columns in the additions CSV are errors (catches typos in optional columns). `hl_type` names an id system and is never reused for another system's ids (NOAA `reservoir` holds NWS ids, so ResOpsUS dams use `resops`, as in the official NOAA v2.2 NextGen hydrofabric). |
| 2026-11-29 | New `hl_id`/`poi_id` start at `hydrolocation_addition.id_offset` = 1,000,000,000 (int32-safe, far above NOAA maxima); allocation follows row order and continues after existing community ids (§3.6). |
| 2026-11-29 | One `poi_id` per reference flowpath (reuse existing, share new). How to get one POI per refactored flowpath is decided in HA-08 (§3.6 rule 4). |
| 2026-11-30 | No hydrolocation is lost: unlike the official build (which drops bridges), every existing and added hydrolocation is carried to the final ngen `hydrolocations` layer; only those in `aggregate.poi_classes` get an own nexus (F11). |
| 2026-11-30 | Additions are appended by the `hydrolocation_addition` stage to the domain's corrected reference gpkg (a DVC stage output); the DVC-imported `superconus/hydrolocations/*.parquet` stay unchanged. |
| 2026-11-30 | No splitting at hydrolocations by default (they are POIs, not events); per-point events only as an opt-in later (HA-14) (F12). |
| 2026-11-30 | The `hl_id`/`poi_id` offset is a local convention; no upstream id rule exists (F11). `resops` is the official `hl_type` for ResOpsUS dams. |
| 2026-11-30 | A supplied `flowpath_id` not in the reference makes the row unlinked (skipped and reported); it is not replaced by the nearest flowpath, so a wrong or out-of-domain id never moves a point silently (HA-04). |
| 2026-11-30 | HA-04 has no duplicate detection; all rules of §3.4 step 5 come with HA-07. Until then the example CSV's `resops-493` is added next to the existing `grand-493`. The stage runs by default (`enabled: true`) on the example CSV until the HA-06 harmonizer output replaces it. |
| 2026-11-30 | HA-07 was done before HA-06 (tested on synthetic data and the example CSV). Duplicate rules are checked in order (`hl_reference`, mapped id, location + class); id rules also apply to unlinked rows; default equivalences `resops=grand,lake=lakeparm`, `duplicate_distance_m` = 100. ResOps reservoirs use `hl_type = resops`. |
| 2026-11-30 | HA-06: the `hydrolocation_addition` stage always reads the `harmonize_sources` CSV (path built in `dvc.yaml` from `domain.name`); the `hydrolocation_addition.additions_csv` param is removed. The example CSV stays for docs and standalone runs (it shares WDIDs with the harmonizer output, so both together would fail the cross-file uniqueness check). Community CSVs can later come via a separate optional param (e.g. `extra_additions_csvs`). |
| 2026-11-30 | HA-06: the pipeline's `water_management` params section is a copy of the baseline's, read with `water_management.load_config`; `enabled: false` gives a header-only additions CSV. |
| 2026-11-30 | HA-06: the pipeline loader accepts a header-only additions CSV as 0 submitted (a domain without diversions/reservoirs is valid, as a header-only `topology.csv` applies 0 corrections); missing columns are still errors and the standalone validator still reports `no rows`. |
| 2026-11-30 | HA-08: POIs are opt-in. `aggregate.poi_classes` (comma-separated `hl_class` values) defaults to `""`, which gives the same network as the shared `refactor.r`/`aggregate.Rmd` row for row, so the pipeline stays general and does not change results for users who do not want POIs (NOAA-OWP: "POI definition and selection is model application specific"). The water-management use case sets `dam,reservoir,gage,waterbody`. Tiers for that setting: POI = these classes (own nexus); carry-only = all others (diversions, bridges, HUC12 outlets); split = none (HA-14). Strawberry: 706 → 719 catchments, 276 → 289 nexuses, 17 POIs. The official set (+ `watershed`, i.e. HUC12) gives 728 / 298 but its 33 extra POIs are not water-management features and mostly create catchments below `min_area_sqkm` (down to 0.005 km²). The method matches the NOAA-OWP v2.2 DevCon 2024 tutorial (POIs to `refactor`, remapped via `lookup_table`, then to `aggregate_to_distribution`); class tiers and shadowing are local conventions. |
| 2026-11-30 | HA-08: §3.6 rule 4 decided as proposed. `refactor` gets the POI reference flowpaths as `avoid`, read from the same `aggregate.poi_classes` param (one source of truth); flowpaths that still carry several POIs keep the most downstream one and shadow the rest. Pipeline-only copies `R/refactor_pois.r` and `R/aggregate_pois.Rmd` (with wrappers) replace the shared scripts in this pipeline. `aggregate/poi_report.csv` (a DVC output) lists every POI-class hydrolocation as `poi`, `shadowed` or `lost`. `aggregate_to_outlets` keeps the baseline call (unused by hfngen). |
| 2026-11-30 | HA-09: a POI's nexus is its flowpath's outlet (`flowpaths.toid`), used for `pois.nex_id`, `hydrolocations.nex_id`, and `nexus.poi_id`, in a pipeline-only copy `R/reconcile_pois.Rmd` (shared `reconcile.Rmd` unchanged). Several POI flowpaths may drain into one nexus (a confluence); nothing in the data model forbids it, and all keep that `nex_id` in `pois`/`hydrolocations`. `nexus.poi_id` holds one value (and nexus ids must stay unique for t-route), so it keeps the POI of the most downstream inflow (lowest `hydroseq`, i.e. the mainstem; ties: lowest `poi_id`). This is a deterministic tie-break, not a hydrologic rule. `ngen/nexus_poi_conflicts.csv` (a DVC output) lists every POI on a shared nexus as `kept` or `not_on_nexus`. The official VPU 14 build has one such nexus (F11). |
| 2026-11-30 | HA-10: `ngen_hydrofabric_reconciled.gpkg` stays the pipeline's final file: `reconcile` writes `ngen_hydrofabric_reconciled_base.gpkg` and the new `hydrolocation_attributes` stage writes the final name (a copy of the base, layers unchanged, plus tables). Harmonizer attribute tables (layers of `<harmonizer>_attributes.gpkg` with an `hl_reference` column) are copied as separate non-spatial tables; `hydrolocations` keeps the official schema (reconcile orders its columns for `ngiab_data_cli`'s positional copy). Each row gets `fabric_hl_reference`: itself if added, `matched_hl_reference` if skipped as a duplicate (e.g. `resops-488` → `grand-488`, so ResOps metadata attaches to the existing dam), empty if not in the fabric. Tables are written even when empty (`water_management.enabled: false`) so the layer set does not depend on settings. `usgs_flowpath_attributes` is not copied: it is keyed by reference COMID, not NextGen `wb-` ids (it stays in `harmonized/`). `hydrolocation_classes` (`hl_reference`, `hl_class`) restores the class that reconcile drops, so users can see why a point has a nexus. Provenance goes to one `hydrolocation_provenance` table with a `harmonizer` column (not water-management specific, for future harmonizers). |
| 2026-11-30 | HA-11: `hydrolocation_checks` is a Python stage (`check_hydrolocations.py`) that writes `checks/hydrolocation_checks.csv` (a DVC output; one summary row per check plus listed items) and exits non-zero only on hard errors: added hydrolocations missing from the refactored or final `hydrolocations`, a lost reference hydrolocation, or a non-shadowed POI-class hydrolocation (or any `nex_id`) not on its flowpath's outlet nexus. Shadowed POIs, shared nexuses, hydrolocations outside the domain network, and catchment/nexus counts are informational (counts `warn` if they differ from the baseline while `aggregate.poi_classes` is `""`). The baseline gpkg is the param `hydrolocation_checks.baseline_gpkg`, not a DVC dep (another pipeline's output, informational only); the comparison is skipped when it is empty or missing. The stage was first called `validate` (§3.1 draft) and renamed in HA-12, because `GLOSSARY.md` avoids "validation": checks 1-3 are Consistency Checks, the counts an Alignment Check. |
| 2026-11-30 | HA-12: glossary terms follow the official meanings (NOAA OWP POI contract, Lynker hydrofabric data model, OGC HY_Features `HY_HydroLocation`; USGS `poi` in the exploration notebook): a Hydrolocation is a feature or reporting point linked to the network; a POI is the position where co-located hydrolocations are rolled up (`poi_id`), not only the hydrolocations of `aggregate.poi_classes`. `aggregate.poi_classes` selects the classes whose POIs become flowpath outlets with an own nexus (the POI contract makes every POI an outlet; this pipeline does it only for the selected classes). A Hydrolocation Addition is an Enhancement (the Enhancement examples now include hydrolocations); a missing or misplaced official hydrolocation stays a Correction. The notebook reads only committed DVC outputs (default `poi_classes: ""`, no `nex_id`) and quotes the water-management numbers from the pipeline README rather than reading scratch runs. |
| 2026-11-30 | HA-13 deferred: the pipeline needs only the additions CSV (written by `harmonize_sources` or by hand), so an export to the community `06-hydrolocations` issue template is needed only for upstream submission, which is not planned now. The CSV keeps its template-compatible columns, so the helper can be added later. Template and `export_hydrofabric_issues.py` checked on 2026-11-30 (both last changed 2025-10-24); the field labels in §3.2 and the data README mapping were updated to match. Notes for a later implementation: in "many" mode the upstream export drops empty lines, so a partly empty field misaligns rows; VPU, EPSG and HL Source may be one line for all rows; there is one description per issue. |
