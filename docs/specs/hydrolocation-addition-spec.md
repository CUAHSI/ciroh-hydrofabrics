# Hydrolocation Addition: Specification and Task Tracker

**Branch:** `hydrolocation-addition` (from `water-management-feature-addition`)
**Pipeline:** `pipelines/hydrolocation_addition/` (new; existing pipelines are not changed)
**Status:** in progress (Phase 0 done)
**Last updated:** 2026-11-29

## 1. Goal

Revise the "water management addition" into a generic **hydrolocation addition**: any
user-supplied point of interest (reservoirs, diversions, or anything else a modeller needs)
is added to the NOAA reference hydrofabric as a `hydrolocation`, *before* `refactor`, so that it
flows through refactor → aggregate → hfngen → reconcile and ends up as a nexus in the ngen
hydrofabric when its class is configured to do so.

Water management data becomes the first *source* of hydrolocation additions, not a special
stage bolted on after `reconcile`.

Out of scope: changing `pipelines/water_management/`, `pipelines/water_management_subset/`,
`pipelines/v2.2/`, `pipelines/v2.3/`, or the existing stage scripts they call. New behavior goes
into new scripts (or new copies) used only by `pipelines/hydrolocation_addition/`.

## 2. Background findings

Evidence gathered on 2026-11-29 from the Strawberry (`strawberry_14060004`) outputs of
`pipelines/water_management_subset` and from the package sources installed by
`ngen-workflow/Dockerfile` (CUAHSI/hfrefactor, CUAHSI/hfaggregate, lynker-spatial/hfngen).
The exploration notebook
[`notebooks/exploration/hydrofabric_location_data_models.ipynb`](../../notebooks/exploration/hydrofabric_location_data_models.ipynb)
covers the data-model side (USGS `event`/`poi`, NOAA `hydrolocations`, ngen `nexus`).

| # | Question | Finding |
|---|---|---|
| F1 | Are NOAA v2.2 reference flowpath ids COMIDs? | Yes. All 1,166 `flowpaths.id` in the subset reference exist as `comid` in USGS `reference_flowline`. Linking a point to a COMID at the reference level is valid. |
| F2 | Why did the COMID crosswalk in `water_management.py` never match? | `R/reconcile.Rmd` rewrites `network.hf_id` to the internal `flowline_id`. The COMID is still available before reconcile (`aggregate_distribution.gpkg` `network.hf_id`, `ngen_hydrofabric.gpkg` `network.reference_id`), but with the new design no post-hoc crosswalk is needed (F3). |
| F3 | Does refactor carry hydrolocations? | Yes. `hfrefactor:::.clean` reads the input `hydrolocations` layer, treats `flowpath_id` as the NHDPlusV2 COMID, and re-indexes it to the refactored `flowpath_id` through the `member_COMID` lookup. A point written to the reference `hydrolocations` with `flowpath_id = COMID` is carried automatically. |
| F4 | Does refactor split flowlines at hydrolocations? | Only if passed as `events` (argument or a gpkg layer named `events`) with `flowpath_id, REACHCODE, FromMeas, ToMeas, REACH_meas` (+ optional `identifier`). This is the USGS *event* concept. `R/refactor.r` has this commented out, so today a POI sits at the outlet of the whole reference flowpath it is on. |
| F5 | Does aggregation honor POIs? | `hfaggregate::aggregate_to_distribution(pois = )` accepts `flowpath_id, poi_id` and does not aggregate across them. `R/aggregate.Rmd` only passes `pois` to `aggregate_to_outlets`, whose output `hfngen` does not use. Hence `poi_id` is null in `aggregate_distribution.gpkg` and in ngen, and `nexus.poi_id` / `hydrolocations.nex_id` are empty (notebook Q3). |
| F6 | Will hfngen/reconcile carry POIs once aggregation has them? | `hfngen::build_nextgen` keeps `flowpaths.poi_id` and joins `hydrolocations` by `poi_id`; `reconcile.Rmd` builds `poi_id → id, nex_id, hf_id` from `network`. Expected to work once F5 is fixed; to be verified (HA-09). |
| F7 | Community template fit | The `06-hydrolocations-additions` template fields (version, VPU, `hl_reference`, `hl_link`, `hl_source`, lat, lon, EPSG) map onto the NOAA `hydrolocations` schema. The template is still in flux: issue [#2](https://github.com/lynker-spatial/community.fabric/issues/2) shows the validator asking for a "Target Flowpath ID" that the template does not have, and the template's `hl_reference` holds a *type* (`usgs-gage`) while NOAA's `hl_reference` is `<hl_type>-<hl_link>`. |
| F8 | Possible duplicates with existing hydrolocations | ResOps `DAM_ID` is a GRanD id; VPU 14 already has 59 `grand` hydrolocations (`hl_link` = GRanD id). NID, wbout and NWS `reservoir`/`lake` types may also overlap. |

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
  → refactor                              (unchanged; carries hydrolocations, F3)
  → aggregate                  [changed]  pass filtered hydrolocations as `pois` (F5)
  → hfngen → minimal_attributes → vaa → reconcile
  → hydrolocation_attributes   [new]     join source attribute tables to the final gpkg by hl_reference
  → validate                   [new]     checks in §3.5
```

`harmonize_sources` runs after `reference_corrections` because linking depends on the
corrected topology. The removed stages are `subset_inputs` (folded into `harmonize_sources`) and
`water_management` (replaced by `hydrolocation_addition` + `hydrolocation_attributes`).

### 3.2 Contribution table: `hydrolocation_additions.csv`

One row per feature. Mirrors the community `06-hydrolocations-additions` template so a row can
be submitted upstream unchanged (HA-13). Users can hand-write it, like `topology.csv`; source
harmonizers (§3.3) generate it.

| Column | Required | Community template field | Notes |
|---|---|---|---|
| `hl_type` | yes | `hl_reference` (type part) | e.g. `reservoir`, `diversion`, `nwis`. Combined with `hl_link` into NOAA `hl_reference = <hl_type>-<hl_link>`. |
| `hl_link` | yes | `hl_link` | Id in the source system (GRanD id, WDID, ...). `(hl_type, hl_link)` must be unique. |
| `latitude`, `longitude` | yes | `New Latitude(s)`, `New Longitude(s)` | Point location. |
| `epsg` | yes | `New EPSG Code(s)` | CRS of the coordinates. |
| `hl_source` | no | `hl_source` | Data provider; defaults to the `contributor` param. |
| `hl_class` | no | – | NOAA class (`dam`, `reservoir`, `waterbody`, `gage`, `diversion`, ...). Defaults from a `hl_type → hl_class` map in params. Drives `aggregate.poi_classes`. |
| `flowpath_id` | no | (validator's "Target Flowpath ID") | Reference flowpath id (COMID). When given it is used as-is (validated to exist); otherwise the generic linker chooses it. |
| `vpuid` | no | `VPU(s)` | Checked against the pipeline VPU. |
| `link_method` | no | – | Filled by harmonizers to record how `flowpath_id` was chosen. |
| `description` | no | `Describe the issue / Additional Details` | Free text. |

`hl_uri`, `hl_id`, `poi_id`, `pathmeas`, `reachmeas` are computed by `hydrolocation_addition`.

### 3.3 Source harmonizers

A harmonizer turns one source dataset into (a) rows of `hydrolocation_additions.csv` and (b) an
attribute table keyed by `hl_reference` with the source-specific fields. Water management is the
first harmonizer, built from the tested functions in `ngen-workflow/Python/water_management.py`
(imported, not edited):

- Diversions: Lopez points + WaDE (`build_diversion_points`, `harmonise_wade`), linked with
  `link_diversions` (USGS GNIS name match, stream-order fallback). `hl_type = diversion`,
  `hl_link = WDID`.
- Reservoirs: ResOps + GRanD (`build_reservoir_points`), linked with `link_reservoirs`
  (LakePond name match, chain walk, distance fallback). `hl_type`/`hl_link` per HA-07.
- USGS attributes (`gnis_id`, `gnis_name`, `wbareatype`) are still joined by COMID from
  `reference_CONUS.gpkg` (`extract_usgs_attributes`); this is valid at the reference level (F1).
- The chosen reference flowpath goes into `flowpath_id`, the rule into `link_method`.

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
5. Assign ids (HA-03): new `hl_id`; reuse the existing `poi_id` of a flowpath that already has
   one, else a new `poi_id`.
6. Detect rows that already exist in the hydrofabric and skip them (HA-07), so duplicates are
   never added. A row is "already available" when any of these match an existing hydrolocation:
   1. same `hl_reference` (`<hl_type>-<hl_link>`);
   2. same `hl_link` and a mapped equivalent `hl_type` (e.g. ResOps `DAM_ID` = GRanD id vs.
      existing `grand`; NID id vs. `nid`), configured in params;
   3. same `flowpath_id` and same `hl_class` within `hydrolocation_addition.duplicate_distance_m`
      (spatial check, reported separately because it is weaker evidence).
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

### 3.5 Validation checks

- Every added row is present in the refactored `hydrolocations` and the final ngen
  `hydrolocations`.
- Every hydrolocation whose class is in `aggregate.poi_classes` has a non-empty `nex_id`, and its
  nexus lies at the outlet of the flowpath it was indexed to.
- Report catchment/nexus counts against the `water_management_subset` baseline.

## 4. Task list

Status: `todo` · `doing` · `done` · `blocked`. Update this table as work progresses.

| ID | Task | Depends on | Status |
|---|---|---|---|
| **Phase 0: scaffold** | | | |
| HA-01 | Create `pipelines/hydrolocation_addition/` (`dvc.yaml`, `params.yaml`, `README.md`) as a copy of `water_management_subset` with outputs under `output/hydrolocation_addition/<domain>/` and without `subset_inputs`/`water_management`. Run it and confirm outputs up to `reconcile` match the baseline. | – | done |
| **Phase 1: contribution format** | | | |
| HA-02 | Define the `hydrolocation_additions.csv` schema (§3.2): Python validator, example CSV under `ngen-workflow/data/hydrolocation_addition/`, and a short doc of the mapping to the community template. | HA-01 | todo |
| HA-03 | Define id rules: `hl_id`/`poi_id` allocation that cannot collide with upstream ids (e.g. offset param), `poi_id` reuse for co-located points, and one `poi_id` per flowpath for aggregation. | HA-02 | todo |
| **Phase 2: generic indexing** | | | |
| HA-04 | Implement `ngen-workflow/Python/hydrolocation_addition.py` + bash wrapper + DVC stage (§3.4). | HA-02, HA-03 | todo |
| HA-05 | Unit tests for validation, linking, measures, ids, duplicates (`tests/`). | HA-04 | todo |
| **Phase 3: water-management harmonizer** | | | |
| HA-06 | Implement `harmonize_water_management.py` (§3.3) producing additions rows + attribute tables; DVC stage `harmonize_sources` that also clips to the domain (replaces `subset_inputs`). | HA-02 | todo |
| HA-07 | Duplicate detection against existing hydrolocations (§3.4 steps 6-7): matching rules by `hl_reference`, mapped ids (GRanD ↔ `grand`, NID ↔ `nid`, NWS `reservoir`/`lake`) and location + class; the `hl_type` for ResOps reservoirs; the log summary ("x submitted, y already available, z added") and the audit rows in `hydrolocation_additions_report`. Tests cover each rule. | HA-04, HA-06 | todo |
| **Phase 4: POIs drive the network** | | | |
| HA-08 | New `R/aggregate_pois.Rmd` (copy of `aggregate.Rmd`) passing refactored hydrolocations filtered by `aggregate.poi_classes` as `pois` to `aggregate_to_distribution`; choose the default class list. | HA-04 | todo |
| HA-09 | Verify `poi_id`/`nex_id` flow through hfngen and `reconcile`; if `reconcile.Rmd` needs changes, use a copy for this pipeline only. | HA-08 | todo |
| HA-10 | `hydrolocation_attributes` stage: join harmonizer attribute tables to the final gpkg by `hl_reference`. | HA-06, HA-09 | todo |
| **Phase 5: validation and docs** | | | |
| HA-11 | `validate` stage implementing §3.5. | HA-09 | todo |
| HA-12 | Docs: pipeline README, root `README.md` stage reference, `GLOSSARY.md` term "Hydrolocation Addition", notebook section showing added hydrolocations reaching nexus. | HA-11 | todo |
| HA-13 | Export helper: additions CSV → community template text (single / many mode) for upstream submission. | HA-02 | todo |
| **Phase 6: later** | | | |
| HA-14 | Refactor events behind a flag (`refactor.use_events`): build the `events` layer from added hydrolocations (`REACHCODE`, `FromMeas`, `ToMeas`, `REACH_meas`) so the flowline is split at the point. | HA-11 | todo |
| HA-15 | Full-VPU variant of the pipeline. | HA-11 | todo |
| HA-16 | Decide whether diversions force nexus locations (VPU 14 has ~1,318), using §2.1 and HA-15 results. | HA-15 | todo |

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
