# Hydrolocation-addition pipeline on a small domain

## Purpose

This pipeline is a Hydrolocation Addition (see [GLOSSARY.md](../../GLOSSARY.md)):
it adds user-supplied hydrolocations (reservoirs, diversions, gages, ...) to
the NOAA reference hydrofabric's `hydrolocations` *before* `refactor`, so they
flow through refactor → aggregate → hfngen → reconcile and can become nexus
locations in the ngen hydrofabric. The design and task list are in
[docs/specs/hydrolocation-addition-spec.md](../../docs/specs/hydrolocation-addition-spec.md).
The notebook
[water_management_as_hydrolocations.ipynb](../../notebooks/hydrolocation_addition/water_management_as_hydrolocations.ipynb)
walks through the outputs. The earlier approach, which attaches
water-management features after `reconcile`
([pipelines/water_management_subset](../water_management_subset/README.md)),
is explored in
[water_management_as_final_stage.ipynb](../../notebooks/exploration/water_management_as_final_stage.ipynb).

It leaves [pipelines/water_management_subset](../water_management_subset/dvc.yaml)
and the other pipelines unchanged. The default domain is the Strawberry HUC8
(14060004) in VPU 14.

## Status: HA-01 scaffold + HA-06 `harmonize_sources` + HA-04 `hydrolocation_addition` + HA-08 POI-aware `refactor`/`aggregate` + HA-09 POI outlet nexus in `reconcile` + HA-10 `hydrolocation_attributes` + HA-11 `hydrolocation_checks`

The pipeline is a copy of
[pipelines/water_management_subset](../water_management_subset/README.md) up
to `reconcile`, plus the `harmonize_sources` (HA-06) and `hydrolocation_addition`
(HA-04) stages between `reference_corrections` and `refactor`, and POI-aware
copies of `refactor` and `aggregate` (HA-08) and `reconcile` (HA-09), and the
`hydrolocation_attributes` stage after `reconcile` (HA-10), and a final
`hydrolocation_checks` stage (HA-11).

| Change from `water_management_subset` | Why |
|---|---|
| Outputs go to `ngen-workflow/output/hydrolocation_addition/<domain.name>/`. | Keeps outputs separate from the baseline. |
| No `subset_inputs` stage. | `harmonize_sources` clips the sources to the domain in memory (HA-06). |
| No `water_management` stage. | Replaced by `hydrolocation_addition` (HA-04) and `hydrolocation_attributes` (HA-10). |
| New `harmonize_sources` stage; same `water_management` section in [params.yaml](params.yaml) as the baseline. | Turns the diversion/reservoir sources into additions rows, linked as in the baseline (spec §3.3). |
| New `hydrolocation_addition` stage; `refactor` reads its output. | Additions enter the reference `hydrolocations` before refactor, which carries them (spec F3). |
| `refactor` runs [`refactor_pois.r`](../../ngen-workflow/R/refactor_pois.r) and `aggregate` runs [`aggregate_pois.Rmd`](../../ngen-workflow/R/aggregate_pois.Rmd), both driven by the new `aggregate.poi_classes` parameter; `aggregate` also writes `aggregate/poi_report.csv`. | Hydrolocations of the POI classes get an own flowpath outlet and nexus (spec F5, §3.6 rule 4). The shared `refactor.r` and `aggregate.Rmd` are unchanged. |
| `reconcile` runs [`reconcile_pois.Rmd`](../../ngen-workflow/R/reconcile_pois.Rmd) and also writes `ngen/nexus_poi_conflicts.csv`. | A POI's `nex_id` is its flowpath's outlet nexus (`toid`), not the nexus draining into it (HA-09). The shared `reconcile.Rmd` is unchanged. |
| `reconcile` writes `ngen/ngen_hydrofabric_reconciled_base.gpkg`; the new `hydrolocation_attributes` stage writes the final `ngen/ngen_hydrofabric_reconciled.gpkg`. | `ngen_hydrofabric_reconciled.gpkg` stays the last file of the pipeline, now with the source attribute tables (HA-10). |
| New `hydrolocation_checks` stage writes `checks/hydrolocation_checks.csv`. | Checks spec §3.5 on the final outputs and fails the stage on hard errors (HA-11). |

All other stages, scripts, and settings are identical; a regression test
([test_hydrolocation_addition_pipeline.py](../../tests/scripts/test_hydrolocation_addition_pipeline.py))
checks this.

```mermaid
flowchart TD
    P[prepare: VPU 14] --> S[subset] --> C[reference_corrections]
    C --> HS[harmonize_sources] --> HA[hydrolocation_addition] --> R[refactor: POI flowpaths kept]
    C --> HA
    FAC[build_fac_vrt] --> R
    FDR[build_fdr_vrt] --> R
    R --> A[aggregate: POI-aware] --> H[hfngen]
    HA --> A
    R --> H
    H --> M[minimal_attributes] --> V[vaa] --> REC[reconcile: POI outlet nexus]
    C --> REC
    REC --> HAT[hydrolocation_attributes]
    HS --> HAT
    HA --> HAT
    HAT --> VAL[hydrolocation_checks]
    HA --> VAL
    R --> VAL
    A --> VAL
    REC --> VAL
```

Stage flow (spec §3.1): `reference_corrections` → `harmonize_sources`
→ `hydrolocation_addition` → `refactor` → `aggregate` (POI-aware) → `hfngen`
→ `minimal_attributes` → `vaa` → `reconcile` → `hydrolocation_attributes` →
`hydrolocation_checks`.

## Harmonize sources

[`run-harmonize-sources.sh`](../../ngen-workflow/bash/run-harmonize-sources.sh)
runs [`harmonize_water_management.py`](../../ngen-workflow/Python/harmonize_water_management.py)
(spec §3.3), which imports the tested functions of
[`water_management.py`](../../ngen-workflow/Python/water_management.py) and,
on `reference/reference_hydrofabric_corrected.gpkg`:

1. extracts the USGS attributes (`gnis_id`, `gnis_name`, `wbareatype`) of the
   reference COMIDs from `water_management.usgs_reference_gpkg`;
2. clips the Lopez/WaDE diversions and ResOps/GRanD reservoirs in
   `ngen-workflow/data/water_management/feature_sources/` to the union of the
   reference `divides` (no clipped copy is written);
3. links each point to a reference flowpath (`link_diversions`,
   `link_reservoirs`), as in the baseline `water_management` stage.

Outputs, under `ngen-workflow/output/hydrolocation_addition/<domain.name>/harmonized/`:

| File | Content |
|---|---|
| `water_management_additions.csv` | `hydrolocation_additions.csv` rows: `diversion-<WDID>` (`hl_source` WaDE, `description` = site name) and `resops-<DAM_ID>` (ResOpsUS, dam name), source coordinates (EPSG from `source_crs`), linked `flowpath_id` and `link_method`. Read by `hydrolocation_addition`. |
| `water_management_attributes.gpkg` | Non-spatial tables keyed by `hl_reference`: `diversion_attributes`, `reservoir_attributes` (all source fields), `usgs_flowpath_attributes`, `provenance`. For `hydrolocation_attributes` (HA-10). |
| `usgs_flowpath_attributes.csv` | Compact USGS attribute table used for linking. |

Settings: the `water_management` section of [params.yaml](params.yaml), the
same as the [baseline](../water_management_subset/README.md) (the stage mounts
`params.yaml` into the container). `water_management.enabled: false` writes a
header-only additions CSV, which `hydrolocation_addition` accepts as 0
submitted. `water_management.snap_meters` is not used here (it only applies to
the baseline's attachment to the reconciled fabric).

## Hydrolocation addition

[`run-hydrolocation-addition.sh`](../../ngen-workflow/bash/run-hydrolocation-addition.sh)
runs [`hydrolocation_addition.py`](../../ngen-workflow/Python/hydrolocation_addition.py)
on `reference/reference_hydrofabric_corrected.gpkg` with the
`harmonized/water_management_additions.csv` of `harmonize_sources`, and writes
`reference/reference_hydrofabric_hydrolocations.gpkg`: the same reference with
the additions appended to `hydrolocations` (linked `flowpath_id`, `pathmeas`,
`reachmeas`, `hl_id`, `poi_id`) and a `hydrolocation_additions_report` table
with one row per submitted point. Rows already in the hydrofabric are skipped
(HA-07; spec §3.4 step 5) and listed in the report with the `hl_id` they
matched. The log prints a summary (submitted / already available, per rule /
unlinked / added, by `hl_type`). A header-only CSV is 0 submitted. CSV format and linking rules:
[data/hydrolocation_addition](../../ngen-workflow/data/hydrolocation_addition/README.md).

| Parameter | Default | Meaning |
|---|---|---|
| `hydrolocation_addition.enabled` | `true` | `false` copies the corrected reference unchanged. |
| `hydrolocation_addition.contributor` | `CUAHSI` | `hl_source` for rows that leave it empty. |
| `hydrolocation_addition.snap_meters` | `1000` | Max distance to the nearest flowpath for rows without `flowpath_id`. |
| `hydrolocation_addition.id_offset` | `1000000000` | First `hl_id`/`poi_id` for additions (spec §3.6). |
| `hydrolocation_addition.duplicate_distance_m` | `100` | A row is already available if an existing hydrolocation on the same flowpath with the same `hl_class` is within this distance. |
| `hydrolocation_addition.equivalent_hl_types` | `resops=grand,lake=lakeparm` | Groups of `hl_type`s whose `hl_link` names the same feature (comma-separated groups of `=`-joined types; empty for none). |

The additions CSV is not a parameter: the stage always reads the
`harmonize_sources` output (its path is built from `domain.name` in
[dvc.yaml](dvc.yaml)). The example CSV in
[data/hydrolocation_addition](../../ngen-workflow/data/hydrolocation_addition/README.md)
is for docs and standalone runs. ResOps reservoirs whose `grand-<DAM_ID>`
already exists are skipped (ResOps `DAM_ID` is the GRanD id). Added points are carried
as hydrolocations; they get an own nexus only if their `hl_class` is in
`aggregate.poi_classes` (see below).

## POI-aware refactor and aggregate

POIs are **opt-in**. With the default `aggregate.poi_classes: ""`, both
scripts make the same package calls as the shared `refactor.r` and
`aggregate.Rmd`, and the network is identical to the
`water_management_subset` baseline row for row (aggregated and hfngen
flowpaths, divides, network, nexus, flowlines, geometries included). This
keeps the pipeline general: a run with only the default hydrolocations, or
with additions that should not change the network, gets the existing
workflow's result. Set the classes for a use case that needs nexuses at its
points; the water-management use case uses `"dam,reservoir,gage,waterbody"`.

Every hydrolocation belongs to a POI: the position on the network it is
rolled up into, with one `poi_id` for co-located hydrolocations (see
[GLOSSARY.md](../../GLOSSARY.md)). `aggregate.poi_classes` selects the `hl_class`
values whose POIs become a flowpath outlet with an own nexus. The NOAA OWP
[POI contract](https://noaa-owp.github.io/hydrofabric/articles/poi-contract.html)
makes every POI an outlet; this pipeline does it only for the selected
classes. In this section and in `poi_report.csv`, "POI" means such a selected
POI, and "POI-class hydrolocation" a hydrolocation of a selected class. All
other hydrolocations (for the water-management setting: diversions, bridges,
and HUC12 outlets) are carried to the final `hydrolocations` layer without an
own nexus. None is dropped (spec decision log). A carried hydrolocation that
shares its `poi_id` with a POI-class one gets that POI's `nex_id` (on
Strawberry with the water-management setting, 2 of the 5 added diversions).

1. `refactor` ([`run-refactor-pois.sh`](../../ngen-workflow/bash/run-refactor-pois.sh)
   → [`refactor_pois.r`](../../ngen-workflow/R/refactor_pois.r)) passes the
   reference flowpaths (COMIDs) carrying a POI to `hfrefactor::refactor(avoid = )`,
   which keeps them from being collapsed into a neighbour without splitting
   them. Without it, refactor merges, for example, the 0.11 km dam reach of
   `grand-488` into the downstream gage reach of `nwis-09288400`.
2. `aggregate` ([`run-aggregate-pois.sh`](../../ngen-workflow/bash/run-aggregate-pois.sh)
   → [`aggregate_pois.Rmd`](../../ngen-workflow/R/aggregate_pois.Rmd)) passes
   one `poi_id` per refactored flowpath as `pois` to
   `hfaggregate::aggregate_to_distribution`, which does not aggregate across
   them. If a refactored flowpath still carries several POIs, the one on the
   most downstream reference flowpath (lowest reference `hydroseq`; ties: lowest
   `poi_id`) is kept and the others are *shadowed* (spec §3.6 rule 4).
   `aggregate_to_outlets` is unchanged (all hydrolocations; hfngen does not use it).
3. `aggregate/poi_report.csv` lists every POI-class hydrolocation with
   `status` `poi`, `shadowed` (`kept_poi_id` names the POI kept instead) or
   `lost` (not kept by aggregation), its refactored and aggregated flowpath,
   and the reference `hydroseq`.

| Parameter | Default | Meaning |
|---|---|---|
| `aggregate.poi_classes` | `""` (no POIs; baseline network) | Comma-separated `hl_class` values whose POIs get an own flowpath outlet and nexus, e.g. `"dam,reservoir,gage,waterbody"` for water management. |

Strawberry, refactor → hfngen, by `poi_classes` (2026-11-30; baseline 706
catchments, 276 nexuses):

| `poi_classes` | Catchments | Nexuses | POIs (hydrolocations) | Shadowed | Catchments < 1 km² |
|---|---|---|---|---|---|
| `""` (default) | 706 | 276 | 0 | – | 1 |
| `dam,reservoir` | 709 | 279 | 4 (8) | 0 | 4 |
| `dam,reservoir,gage,waterbody` (water management) | 719 | 289 | 17 (32) | 0 | 6 |
| official set: `+ watershed` (HUC12) | 728 | 298 | 50 (70) | 0 | 13 (min 0.005 km²) |
| official set without refactor `avoid` | 719 | 289 | 47 (58) | 12 | 4 |

The official set mirrors the official v2.2 build, where every non-bridge
hydrolocation has a nexus (spec F11). The water-management setting leaves out
HUC12 outlets because they add 33 POIs that are not water-management
features and mostly create catchments below `aggregate.min_area_sqkm`.

Prior work (checked 2026-11-30):

- NOAA-OWP [hydrofabric_v2.2 DevCon 2024 tutorial](https://github.com/NOAA-OWP/hydrofabric_v2.2/blob/main/vignettes/devcon2024-tutorial.Rmd)
  uses the same method: it passes community POIs (`hl_source == 'GFv20'`) to
  `refactor()`, remaps them through the refactor `lookup_table`, and passes
  them to `aggregate_to_distribution()` "to ensure they are *not* aggregated
  over". It selects by `hl_source`; our reference has no `GFv20` label
  (sources are USGS, NWS, FHWA, WaDE), so this pipeline selects by `hl_class`.
- The [processing deep dive](https://github.com/NOAA-OWP/hydrofabric_v2.2/blob/main/vignettes/03-processing-deep-dive.Rmd)
  lists `exclude_cats` (now `avoid`) and `events` as the refactor controls and
  states that "POI definition and selection is *model application specific*",
  hence the opt-in default.
- USGS [NHGF Reference and Derived Hydrofabrics](https://doi.org/10.5066/P9NFPB5S)
  (GF v2.0) builds a Refactored fabric that also *splits* at important
  hydrologic locations and a POI-Aggregated fabric aggregated around POIs. The
  splitting corresponds to refactor events (HA-14, off by default here).
- No published script defines how the official v2.2 build selects POIs or
  numbers new ones (spec F11); the class tiers and the shadowing rule are
  local conventions. Waterbodies add no
catchment on Strawberry (they sit on the dam flowpaths). The last row shows
why refactor `avoid` is used: without it, 12 POI hydrolocations (for example
`grand-488`, `nid-UT10136`, `nid-UT10149`) are shadowed by another POI
further downstream on the same refactored flowpath (a USGS gage in two of
the three cases).

## POI outlet nexus in reconcile

hfngen names a nexus after the flowpath it drains *into* (`fp-4 → nex-3 →
fp-3`), so the shared `reconcile.Rmd`'s `nex_id = nex-<own flowpath>` is the
nexus upstream of a POI's flowpath, not its outlet. `reconcile`
([`run-reconcile-pois.sh`](../../ngen-workflow/bash/run-reconcile-pois.sh) →
[`reconcile_pois.Rmd`](../../ngen-workflow/R/reconcile_pois.Rmd)) uses the
flowpath's `toid` (outlet nexus) for `pois.nex_id`, `hydrolocations.nex_id`,
and the `nexus.poi_id` join. For example, `grand-488` on `wb-5` gets
`nex-4` (`wb-5 → nex-4`) instead of `nex-5` (`nex-5 → wb-5`).

Several POI flowpaths can drain into the same nexus (a confluence). All of
them keep that nexus as `nex_id` in `pois` and `hydrolocations`, but
`nexus.poi_id` holds one value, so it keeps the POI of the most downstream
inflow (lowest `hydroseq`, i.e. the mainstem; ties: lowest `poi_id`). This is
a deterministic tie-break, not a hydrologic rule: neither POI sits at the
nexus itself. `ngen/nexus_poi_conflicts.csv` lists every POI on a shared
nexus with `status` `kept` or `not_on_nexus` (`kept_poi_id` names the POI on
the nexus); it is header-only when no nexus is shared. On Strawberry with the
water-management setting, `nex-1` receives the gage `nwis-09288500` (poi
100764, mainstem `wb-2`, kept) and the dam `nid-UT50499` (poi 100769,
tributary `wb-39`). The official v2.2 VPU 14 build has one such nexus (spec
F11).

## Hydrolocation attributes

`hydrolocation_attributes`
([`run-hydrolocation-attributes.sh`](../../ngen-workflow/bash/run-hydrolocation-attributes.sh)
→ [`hydrolocation_attributes.py`](../../ngen-workflow/Python/hydrolocation_attributes.py))
writes the pipeline's final `ngen/ngen_hydrofabric_reconciled.gpkg`: a copy of
`reconcile`'s `ngen/ngen_hydrofabric_reconciled_base.gpkg` with every layer
unchanged, plus these non-spatial tables:

| Table | Content |
|---|---|
| `diversion_attributes`, `reservoir_attributes` | Every harmonizer table keyed by `hl_reference` (from `harmonized/<harmonizer>_attributes.gpkg`), with all source fields and a `fabric_hl_reference` column: the hydrolocation that represents the row in the fabric. It is the row's own `hl_reference` if `hydrolocation_addition` added it, the matched existing hydrolocation if it was skipped as a duplicate (`resops-488` → `grand-488`), and empty if the fabric has no such hydrolocation. Join `fabric_hl_reference` to `hydrolocations.hl_reference` for the NextGen `id` (`wb-`), `nex_id` and `poi_id`. |
| `hydrolocation_classes` | `hl_reference`, `hl_class` of every final hydrolocation. `reconcile` drops `hl_class` from `hydrolocations` (official schema), but it decides which points are POIs (`aggregate.poi_classes`). |
| `hydrolocation_provenance` | The harmonizers' `provenance` rows plus this stage's, with a `harmonizer` column (`water_management`, `hydrolocation_attributes`). It also names tables that were not copied. |

`hydrolocations` is not changed: `reconcile` orders its columns for
`ngiab_data_cli`, which copies rows by position. `usgs_flowpath_attributes`
is not copied because it is keyed by reference COMID, not by NextGen ids; it
stays in `harmonized/water_management_attributes.gpkg`. The tables are
written even when empty (`water_management.enabled: false`), so the layer set
does not depend on the settings.

## Hydrolocation checks

`hydrolocation_checks`
([`run-check-hydrolocations.sh`](../../ngen-workflow/bash/run-check-hydrolocations.sh)
→ [`check_hydrolocations.py`](../../ngen-workflow/Python/check_hydrolocations.py))
runs the spec §3.5 checks on existing outputs, joined by `hl_reference`, and
writes `checks/hydrolocation_checks.csv` (`check`, `status`, `item`, `detail`;
one summary row per check plus one row per listed item). The stage exits
non-zero when any row has status `fail`. The report is still written, but DVC
does not accept the stage.

| Check | Fails when | Also lists (`info`) |
|---|---|---|
| `added_in_refactored`, `added_in_final` | An `added` row of `hydrolocation_additions_report` is missing from the refactored reference or the final `hydrolocations` (`skip` without a report). | – |
| `poi_nexus` | A hydrolocation whose class (`hydrolocation_classes`) is in `aggregate.poi_classes` has no `nex_id`, or one that is not `flowpaths.toid` of its `id` or not in `nexus`; also any other hydrolocation whose `nex_id` is not its flowpath's outlet. | `poi_shadowed`: POIs `shadowed` in `aggregate/poi_report.csv`; `shared_nexus`: rows of `ngen/nexus_poi_conflicts.csv`. |
| `no_lost_hydrolocations` | A reference `hydrolocations` row on a reference flowpath is missing from the final `hydrolocations`. | `outside_domain`: rows on other flowpaths. |
| `counts` | Never (informational). `warn` if catchment/nexus counts differ from the baseline while `aggregate.poi_classes` is `""`. | Catchments (`divides`) and nexuses against `hydrolocation_checks.baseline_gpkg` (`skip` if `""` or missing). |

`hydrolocation_checks.baseline_gpkg` in [params.yaml](params.yaml) is the
`water_management_subset` output for the same domain, relative to
`ngen-workflow/`. It is a param, not a DVC dep, because it is another
pipeline's output and only feeds the informational counts. Change it with
`domain.name`.

## Domain

Set in [params.yaml](params.yaml), with the same meaning as in the
[baseline](../water_management_subset/README.md#domain): `vpuid`,
`raster_prefix`, `domain.name`, `domain.boundary`, and `domain.outlet_id`.
Domain polygons live in `ngen-workflow/data/water_management/domains/<domain.name>/`.

## Running

Prerequisites are the same as the
[water-management data guide](../../ngen-workflow/data/water_management/README.md#running-the-pipelines), including
the published container image (do not rebuild it). From the repository root:

```bash
pixi run dvc repro pipelines/hydrolocation_addition/dvc.yaml
```

While the VPU 14 DEM tiles are missing on HydroShare (see the baseline's
[known issue](../water_management_subset/README.md#known-issue-vpu-14-dem-tiles-missing-on-hydroshare)),
copy the tiles locally as described there and run the stages without the
DVC imports:

```bash
P=pipelines/hydrolocation_addition/dvc.yaml
pixi run dvc repro --single-item $P:build_fac_vrt $P:build_fdr_vrt
pixi run dvc repro --downstream $P:prepare
```

## Verification

As of 2026-11-29, for `strawberry_14060004` under DVC on the published
container image (with local VPU 14 DEM tiles), every stage from `prepare`
through `reconcile` completed. Every layer of every output, from
`reference/vpu/reference_hydrofabric.gpkg` to
`ngen/ngen_hydrofabric_reconciled.gpkg`, matched the
`water_management_subset` baseline row for row, including geometries (for
example 1,166 → 843 refactored flowpaths, 706 divides, 276 reconciled nexus
points, and 83 hydrolocations).

As of 2026-11-30, with HA-04 and the example additions CSV, every stage from
`hydrolocation_addition` through `reconcile` completed on the container. All 4
example rows were linked and added (3 diversions with new `poi_id`s from
1,000,000,000; `resops-493` reusing the `poi_id` of `grand-493`), carried
through refactor, and present in the reconciled `hydrolocations` (83 → 87).
Flowpath, divide, and nexus counts are unchanged (843, 706, 276), and the
added rows have no `nex_id` yet (HA-08).

As of 2026-11-30, with HA-07, the rerun from `hydrolocation_addition` through
`reconcile` skipped `resops-493` as `grand-493` (by mapped id) and added the 3
diversions (`hl_id`/`poi_id` 1,000,000,000 to 1,000,000,002), so the reconciled
`hydrolocations` has 86 rows (83 + 3). Flowpath, divide, and nexus counts are
unchanged.

As of 2026-11-30, with HA-06, `hydrolocation_addition` reads the
`harmonize_sources` output. On the container, `harmonize_sources` matched all
1,166 reference COMIDs to USGS attributes and wrote 7 additions: 5 diversions
(`nearest order>=3`) and 2 reservoirs (`lakepond name match`).
`hydrolocation_addition` skipped `resops-488` and `resops-493` as `grand-488`
and `grand-493` (by mapped id) and added the 5 diversions (2 reuse the
`poi_id` of an existing point on their flowpath; 3 get new ids from
1,000,000,000). The reconciled `hydrolocations` has 88 rows (83 + 5);
flowpath, divide, and nexus counts are unchanged (843 refactored, 706, 276).

As of 2026-11-30, with HA-08 and the water-management setting
`aggregate.poi_classes` = `dam,reservoir,gage,waterbody`, every stage from `refactor` through
`reconcile` completed on the container. Refactor kept 17 POI reference
flowpaths from collapsing (843 → 849 refactored flowpaths); no refactored
flowpath carries two selected POIs. `aggregate/poi_report.csv` lists 32
POI-class hydrolocations, all `poi` (0 shadowed, 0 lost), on 17 POIs. The
reconciled fabric has 719 divides/flowpaths (baseline 706), 289 nexuses
(276), 17 nexuses with a `poi_id`, 17 `pois` rows, and 88 hydrolocations, of
which 42 have a `nex_id`: the 32 POI-class rows plus 10 carry-only rows that
share their `poi_id`. These `nex_id`s were the nexus draining *into* each
POI's flowpath, not its outlet; fixed in HA-09 (below).

With the default `aggregate.poi_classes: ""` (rerun from `refactor` through
`reconcile`, 2026-11-30), the aggregated and reconciled `flowpaths`,
`divides`, `nexus`, and `network` layers are identical to the
`water_management_subset` baseline row for row (706 / 276); only
`hydrolocations` differs, by the 5 added diversions (83 → 88, no `nex_id`),
and `aggregate/poi_report.csv` is header-only.

As of 2026-11-30, with HA-09 (`reconcile_pois.Rmd`): with the default
`aggregate.poi_classes: ""`, all 10 layers of the reconciled gpkg are
identical row for row (and in schema) to the shared `reconcile.Rmd` output,
and `ngen/nexus_poi_conflicts.csv` is header-only. With the water-management
setting (scratch run of `minimal_attributes` → `vaa` → `reconcile`), all 17
`pois` rows and all 32 POI-class hydrolocations (42 hydrolocations with a
`nex_id` in total) have `nex_id` equal to `flowpaths.toid` of their `id`,
every such nexus is in `nexus`, nexus ids stay unique in `nexus` and
`network`, and 16 nexuses carry a `poi_id` (17 POIs; `nex-1` is shared and
listed in `nexus_poi_conflicts.csv`).

As of 2026-11-30, with HA-10 and the committed defaults, `reconcile` →
`hydrolocation_attributes` ran under DVC. The final
`ngen/ngen_hydrofabric_reconciled.gpkg` has the 10 layers of
`ngen_hydrofabric_reconciled_base.gpkg`, identical row for row and in schema
(and identical to the HA-09 reconciled output), plus the 4 tables. All 5
`diversion_attributes` rows link to their own hydrolocation, both
`reservoir_attributes` rows (`resops-488`, `resops-493`) link to `grand-488`
and `grand-493`, and all 88 hydrolocations have a class (watershed 38, gage
16, bridge 13, waterbody 8, dam 6, diversion 5, reservoir 2).

As of 2026-11-30, with HA-11, `hydrolocation_checks` ran under DVC with the committed
defaults: 5/5 added hydrolocations in the refactored and final
`hydrolocations`, 0 POI-class hydrolocations, 88/88 reference hydrolocations
kept, and 706 catchments / 276 nexuses, equal to the baseline. With the
water-management setting (scratch outputs of HA-08/HA-09 plus
`hydrolocation_attributes`), all checks pass: 32/32 POI-class hydrolocations
on their flowpath's outlet nexus, 0 shadowed, 1 shared nexus (`nex-1`), 88/88
kept, and 719 / 289 (baseline 706 / 276, +13 each).
