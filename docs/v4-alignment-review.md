# Hydrofabric v4 code review: alignment with our DVC pipeline

Story: CAM-1775 (Epic CAM-1575). Status: draft for review.

Reviewed: `NOAA-OWP/hydrofabric` at `16c425c` (2026-10-21, 3 commits, package
version 0.1.0, described upstream as the "prototype NWM v4.0 Hydrofabric").
Compared against `pipelines/v2.2` and `ngen-workflow/` on `v4` (= `main` at
`89f1614`).

Method: read-only. I read the upstream `R/`, `scripts/run_vpu.R`, `NEWS.md`,
`DESCRIPTION`, vignettes, `docs/data_model.md` and CI, and our `dvc.yaml`,
`params.yaml`, `Dockerfile`, `docker-compose.yml`, `bash/` and `R/` stage
scripts. **Nothing was installed or run**, so every behavioural statement below
is from reading code and is marked "to verify" where a run is needed.

## 1. Summary

- v4 is **one R package** that replaces the three packages our image installs
  for the core build (`hfrefactor`, `hfaggregate`, `hfngen`). It exposes the same
  three phases we already model (refactor, aggregate, nextgen) plus a new merge
  phase and invariant, manifest and lineage tooling.
- Our phases line up well with v4's. The **interfaces do not**: names, parameters,
  intermediate files, and the output schema all differ.
- The three things that decide the design are:
  1. **Inputs.** v4 consumes the Lynker Reference Fabric plus new inputs
     (RiverML channel table, lakes, lake mask, fallback grids). The repo does not
     say where the staged inputs are hosted.
  2. **Directory contract.** v4 stages share one `out_dir/vpu_XX/work/`
     directory and read each other's hard-coded filenames. That does not map
     cleanly onto one-stage-one-output DVC.
  3. **Output schema.** v4 emits a different NextGen schema from the one our
     `reconcile` stage produces for v2.2. Everything downstream of `reconcile`
     (consistency checks, subsetter, tiles) assumes the v2.2 shape.
- **Recommendation:** get one VPU 16 build through DVC as a single coarse stage
  wrapping `run_pipeline()` first. Keep our attribute stages (`minimal_attributes`,
  `vaa`) and defer the `reconcile` decision. Split into per-phase stages
  afterwards (section 5).

## 2. Function-to-stage mapping

| Our stage (v2.2) | Implementation today | v4 counterpart | Relationship |
|---|---|---|---|
| `prepare` | `bash/prepare_reference_gpkg.sh`: parquet to one gpkg, add `vpuid` | `check_reference_input()`, `prepare_hydrolocations()`, `check_hydrolocation_input()` | **Partial.** v4 expects `flowpaths` + `divides` (and hydrolocations as a separate gpkg). It validates but does not convert parquet. |
| `reference_corrections` | `Python/topology_fix.py` + `data/corrections/topology.csv` | `check_reference_*` checks; repairs inside `repairs.R` | **Unknown need.** Our corrections are keyed to v2.2 ids. Run the v4 input checks first to learn whether any are still needed. |
| `build_fac_vrt`, `build_fdr_vrt` | `gdalbuildvrt` | v4 reads VRT or GeoTIFF directly | **Keep as is.** v4 also accepts `fallback_fdr_path` / `fallback_fac_path`, so add a second VRT pair if we use HydroSHEDS fallback. |
| `refactor` | `hfrefactor::refactor()` via `R/refactor.r` | `refactor_fabric()` | **Replace.** Different parameters (see section 3). |
| `aggregate` | `hfaggregate::aggregate_to_outlets()` + `aggregate_to_distribution()` in `aggregate.Rmd` | `aggregate_fabric()` | **Replace, merging two calls into one.** POIs come from refactor's `pois.gpkg`, not a separate outlets pass. |
| `hfngen` | `hfngen::build_nextgen()` + divide patch in `hfngen.Rmd` | `nextgen_fabric()` | **Replace.** |
| `minimal_attributes` (channel part) | `hfngen::calculate_flow_atts()` on RiverML channel table | `nextgen_fabric(hydraulics_path = ...)` writes `flowpath-attributes` and `flowline-attributes` | **Absorbed by v4** when `hydraulics_path` is passed. |
| `minimal_attributes` (divide part) | `hfngen::minimal_div_atts()` (ISLTYP, IVGTYP, impervious, GW basins) | none | **Keep ours.** Needs `hfngen` still installed; compatibility with the v4 layers is to verify. |
| `vaa` | `R/vaa.r`, zonal stats on `divides` by `divide_id` | none | **Keep ours.** v4 `divides` still carries `divide_id`. Known bugs CAM-1761, 1762, 1763 are unrelated to v4. |
| `reconcile` | `R/reconcile.Rmd`: renames `fp-` to `wb-`, builds `id`/`toid`, lakes, nexus table | partly overlaps `finalize_data_model()`, lakes via `lakes_path`, `nexus` layer | **Open decision.** Schemas differ (section 4). |
| (none) | | `merge_vpus()` | **New.** Global ids, cross-VPU topology, upstream index. Needs all 24 VPUs for stable ids, so not needed for a VPU 16 demo. |
| (none) | | `check_invariants()` -> `work/invariants.json` | **New.** Candidate DVC metrics file. |
| (none) | | `hf_input_manifest()` / `hf_verify_manifest()` / `hf_output_manifest()` | **New, overlaps DVC.** DVC already hashes deps and outs. Use only if we want a portable manifest. |

## 3. Parameter alignment

| Our `params.yaml` | v4 equivalent | Notes |
|---|---|---|
| `refactor.split_flines_meters: 10000` | `split_flines_meters` (default `1e9`) | Same name, very different default. |
| `refactor.collapse_flines_meters: 1000` | `collapse_flines_meters` (default `250`) | Same name. |
| `refactor.collapse_flines_main_meters: 1000` | none | **Dropped upstream.** |
| `refactor.simplify_tolerance_meters: 400` | `tolerance_m` (500), `snap_threshold_m` (250) | Meaning not shown to be equivalent; to verify in `refactor_reference.R`. |
| (none) | `force_lr`, `exclude_hl_types` (`"wbin"`) | New. |
| `aggregate.ideal_size_sqkm: 10` | `ideal_size_sqkm` (10) | Same. |
| `aggregate.min_length_km: 1` | `min_length_km` (0.25) | Same name, different default. |
| `aggregate.min_area_sqkm: 3` | `min_area_sqkm` (3) | Same. |
| (none) | `max_area_sqkm` (15), `min_fragment_m`, `threshold_m2`, `gap_fill_area`, `overlap_rule`, `snap_interval` | New. |

`run_pipeline(...)` forwards any of these by name and warns on unknown names, so
`params.yaml` can stay flat per phase. Use v4 defaults for the first run and
record deliberate overrides, rather than carrying v2.2 values across.

## 4. Inputs and outputs

### Inputs (v4 `run_pipeline()` for one VPU)

| v4 input | Our v2.2 equivalent | Gap |
|---|---|---|
| `reference_gpkg` with `flowpaths` (`flowpath_id`, `flowpath_toid`, `vpuid`, `lengthkm`, `hydroseq`, `source`, `has_divide`, `divide_id`, level-path id) and `divides` | `prepared/<vpu>/reference_hydrofabric.gpkg` built from v2.2 parquet | **Different reference product.** Column names differ from what our `reconcile.Rmd` reads (`id`, `toid`, `mainstemlp`). Need the v4 reference. |
| `hydrolocations_gpkg` (`hl_reference`) | `superconus/hydrolocations/*.parquet` | May be reusable after conversion; to verify. |
| `fdr_path`, `fac_path` | `NHDSnapshot/FDR_vrt`, `FAC_vrt` | Same source family (NHDPlus V2.1, 30 m). v4 adds optional HydroSHEDS v2 fallback. |
| `hydraulics_path` (RiverML) | `tabular/riverml_channel_geometry_with_ahg.parquet` | v4 accepts "the earlier channel-geometry table", so possibly reusable. |
| `lakes_path`, `lake_mask_path` | `vector/nwm_lakes.gpkg` | Lake mask parquet is new. |
| `slope_parquet` (optional) | `gridded/slope.tif` (used in `vaa`) | Slope comes from the channel table's `slope_m_m`. |

**Open: where are the v4 staged inputs hosted?** The README describes a staged
input set with `input_manifest.json`, but the repo contains no download location.
This blocks any real run. Data licence is CC BY-SA 4.0 (TDX-Hydro lineage), which
limits redistribution: relevant to putting the inputs in our DVC remote.
Section 9 lists the inputs by name.

### Output schema

v4 `ngen_vpuXX.gpkg` layers: `flowpaths`, `flowlines`, `divides`, `nexus`,
`network`, `hydrolocations`, `pois`, `lakes`, `flowpath-attributes`,
`flowline-attributes`. Ids use `fp-`, `cat-`/`lnd-`, `nex-`, `tnx-`.
Our `reconcile` output is a different shape:

| Aspect | v2.2 after `reconcile` | v4 native |
|---|---|---|
| Flowpath id | `id` = `wb-<n>`, `toid` | `flowpath_id` = `fp-<n>`, `flowpath_toid` (a nexus id) |
| Nexus | `id`, `toid`, `type = "nexus"`, `poi_id` | `nexus_id`, `nexus_toid`, `tnx-` for terminals |
| Mainstem | `mainstem`, `hf_mainstem` | `mainstem_id` |
| Network layer | one row per node, nexus rows appended, `hf_*` columns | `flowline_id` x `reference_id` rows, different columns |
| Extras | | `upstream_id`, `num_upstreams`, `poi_da_*`, `lake_id`, `routeable`, `flowpath_constituent` |

Consequence: everything that reads our `reconcile` output (Consistency Checks,
the subsetter, PMTiles/parquet export) assumes the v2.2 shape. This is the main
integration risk. It is also a design choice, not only a defect: adopting the v4
schema natively would drop `reconcile` but break those consumers.

## 5. Findings that shape the DVC design

1. **Shared work directory.** Each phase writes to `out_dir/vpu_XX/work/` with
   hard-coded names (`refactored.gpkg`, `reconciled.gpkg`, `rec_div.gpkg`,
   `rec_fp_agg.gpkg`, `pois.gpkg`, `hydrolocations.gpkg`, `lineage.parquet`,
   `ref_vpuXX.gpkg`, `out_vpuXX.gpkg`). `nextgen_fabric()` reads refactor and
   aggregate artifacts from the same `fabric_dir`, and also reads `rec_div.gpkg`
   from its **own** `work_dir`. So separate DVC stages cannot simply point each
   phase at its own output folder: a shim would need to assemble a combined work
   directory first. Declaring the same directory as an `out` of several stages
   is not allowed in DVC.
2. **In-place mutation.** When `fabric_dir` equals `out_dir/vpu_XX`, nextgen
   modifies the aggregate output `out_vpuXX.gpkg` in place (the code comments say
   so). That would violate DVC's expectation that a stage's outputs are not
   rewritten by a later stage. (To verify by running.)
3. **Failure is not an error.** When invariants fail, `run_pipeline()` returns
   `status = "failed"` invisibly and does not raise. `scripts/run_vpu.R` records
   `ok = TRUE` anyway. A DVC stage must check `result$status` and exit non-zero,
   or a failed VPU will look like a successful stage. (Read from code; confirm.)
4. **Image conflict.** Our image installs `lynker-spatial/hfutils` pinned to
   `f74e9a4`, plus `hfrefactor`, `hfaggregate`, `hfngen`, and
   `NOAA-OWP/hydrofabric_v2.2`. v4 needs `hfutils >= 0.4.3` from `NOAA-OWP/hfutils`
   and installs as package `hydrofabric`. These likely cannot share one R library
   with the v2.2 packages (package name for `hydrofabric_v2.2` not verified).
   Keep v2.2/v2.3 reproducible by building a **separate v4 image**.
5. **System requirements.** v4 needs GDAL >= 3.5, GEOS >= 3.11, PROJ >= 9,
   `arrow` and `mapshaper`. Our image is `rocker/geospatial:4` plus conda
   `libgdal-arrow-parquet` and `mapshaper`; versions need checking against the
   floor. CAM-1760 (PROJ database error, pin GDAL/pyogrio) is relevant and may
   have to land first.
6. **Parallelism and memory.** `n_cores` defaults to `detectCores() - 2`.
   `docker-compose.yml` caps the container at 8 CPUs and 16 GB; VPU 16 sizing
   under v4 is unknown.
7. **Useful for DVC.** `invariants.json` and `timings.json` per VPU are small,
   structured, and suited to `dvc metrics`. `check_reference_input()` and
   `check_grid_coverage()` run by default (`check_input = TRUE`) and fail early.
8. **Provenance.** Every gpkg is stamped with licence and build metadata
   (`gpkg_metadata`), and `HF_GIT_SHA` records the build commit. Stamping all
   work-dir gpkgs changes their bytes on each run, which affects DVC hash
   stability if the stamp contains a timestamp (to verify).

## 6. Alignment strategy per function

| Function | Strategy | Reason |
|---|---|---|
| `run_pipeline()` | **Wrap** in a thin Rscript called by one DVC stage per VPU. Check `status`. | Smallest step to a working pipeline; avoids findings 1 and 2. |
| `refactor_fabric()`, `aggregate_fabric()`, `nextgen_fabric()` | **Adopt, but defer splitting** into separate DVC stages. Later: staging shim, or pass `from`/`through` with a per-stage copy of `work/`. | Preserves per-phase caching once the shim exists. |
| `check_reference_input()`, `check_hydrolocation_input()`, `check_grid_coverage()` | **Adopt** (already on by default). Consider a dedicated cheap `validate_inputs` stage. | Fails in seconds, not hours. |
| `prepare_hydrolocations()` | **Adopt only if** the OWP hydrolocation set needs snapping. | Not needed if v4 hydrolocations arrive prepared. |
| `reference_corrections` | **Keep as an optional stage**, off by default for v4 until input checks show a need. | Corrections are keyed to v2.2 ids. |
| VRT stages | **Keep.** | Unchanged inputs. |
| `minimal_attributes` divide part, `vaa` | **Keep ours**, run on `ngen_vpuXX.gpkg`. | No v4 equivalent. |
| Channel attributes | **Replace** with `hydraulics_path` in `nextgen_fabric()`. | v4 does this natively. |
| `reconcile` | **Defer.** First run: skip it and publish v4-native output. Then decide shim vs native. | Biggest schema and consumer risk. |
| `merge_vpus()` | **Later**, as one fan-in stage over all 24 VPUs. | Needs full domain; irrelevant to VPU 16 demo. |
| `hf_*_manifest()` | **Skip initially.** | DVC covers input and output hashing. |
| `invariants.json` | **Adopt as `dvc metrics`.** | Free quality signal. |

## 7. Risks and open questions

1. Where are the v4 reference fabric and RiverML/lake inputs hosted, and can they
   be placed in our DVC remote under CC BY-SA terms?
2. Is `NOAA-OWP/hydrofabric` the final v4.0 or only the prototype? CAM-1575 is
   conditional on OWP publishing v4.0; upstream calls this a prototype at 0.1.0
   with 3 commits. Pin to a commit SHA, not a branch.
3. Does the v4 reference schema match the v2.2 parquet we already track, or do we
   need new inputs for VPU 16 entirely?
4. Do `hfngen::minimal_div_atts()` and `vaa.r` run unchanged on v4 output?
5. Can an image carry both `hfngen` (for attributes) and v4? (Package-name and
   `hfutils` conflicts.)
6. Does the DVC remote stay stable if stamped metadata includes a timestamp?
7. Which consumers must keep working on the v2.2 schema, and for how long?
8. Does the Epic's definition of done ("VPU 16 build following the CAM-1295
   steps") expect the v2.2 output shape or the v4-native one?

## 8. Proposed follow-up Stories under CAM-1575

0. Collect the v4 input data and document where it came from in the HydroShare
   repository (inventory in section 9). Likely a Story of its own, ahead of #1.
1. Obtain and register the v4 inputs for VPU 16 in DVC (blocks everything).
2. Build a v4 Docker image pinned to a upstream commit; verify GDAL/GEOS/PROJ
   floors and `library(hydrofabric)`. (Relates to CAM-1760.)
3. Add `pipelines/v4.0` skeleton with `params.yaml` and a single `run_pipeline`
   stage for VPU 16 that fails on `status != "ok"`.
4. Run VPU 16 end to end; record timings, invariants and resource use.
5. Decide `reconcile` strategy (shim vs native schema) with consumer impact.
6. Port `minimal_attributes` divide part and `vaa` to v4 output.
7. Split the wrapper into per-phase DVC stages with a work-directory shim.
8. Update the root `README.md` with the v4.0 pipeline (Epic acceptance).

## 9. Input data inventory

### How this list was derived

Upstream does not publish file names. The only authoritative names are the
**manifest roles** that `scripts/run_vpu.R` looks up in `input_manifest.json`
(`path(role)`), so those are exact. File names below are **examples from the
upstream docs, vignettes and tests**; the real staged names may differ. Anything
I could not find a name for is marked "no name given".

`run_vpu.R` selects a domain from the VPU id (CONUS for 01-18, `ak` for 19, `hi`
for 20, `prvi` for 21) and reads one set of roles per domain. It also checks
that every tile a VRT names is present (`man$requires`), so a VRT must be
collected **with its tiles**.

### 9.0 What the OWP repository documents

Checked 2026-12-11 against `NOAA-OWP/hydrofabric`: `main` (`16c425c`), `dev`,
`dvc-hl-setup`, `original-+-o-CONUS-data`, `gh-pages` and the `v0.1.0` tag, by
reading git history and files only. GitHub Issues and PRs were not checked.

**No data location is documented.** The README says the staged inputs "come with
`input_manifest.json`" but gives no link, bucket or remote. Neither `main` nor any
branch contains an S3 URL, DVC remote or download link for input data. The only
exact naming is the set of manifest roles in `scripts/run_vpu.R` (section 9.1).

| Where | What it gives | What it does not give |
|---|---|---|
| `main`: `README.md` | The staged-input workflow and `input_manifest.json` | Where to get it |
| `main`: `vignettes/inputs.Rmd` | Input contract (layers, columns), grid source and resolution per domain | File names, locations |
| `main`: `NOTICE`, `THIRD_PARTY_NOTICES.md` | Licences and attribution (below) | Data locations |
| `main`: `R/refactor_reference.R` | Rasters may be read from `/vsi*`, `s3://` or `https://` paths | Any actual URL |
| `dvc-hl-setup` (last commit 2026-12-11) | DVC tracks `reference/v4/hydrolocations/OWP_specd_hydrolocations.gpkg` (14,675,968 bytes, md5 `e7fed3355d37993c70b32b941d85e936`). Recent commits: "add nws_lid column for NWIS and RFC gages", then "updated CONUS v4.1 waterbody hydrolocations (8,311 wbout and 39,167 wbin)". | `.dvc/config` is empty, so **no remote is recorded** and the file cannot be pulled from the repo alone |
| `original-+-o-CONUS-data` (2026-10-27) | Draft methods docs for waterbody hydrolocations and hydraulic parameters (PR/USVI, Hawaii, Alaska). Names `prvi_wb_hydrolocations_fixed.gpkg` and `AK_wb_hydrolocations_FINAL.gpkg`. | Marks filenames, versions and S3/AWS paths "TO CONFIRM". Not CONUS inputs. |
| `dev`, `v0.1.0`, `gh-pages` | The 0.1.0 code and rendered site, same content as `main` | Nothing additional |

The Zenodo DOI in `vignettes/upstream-index.Rmd` (`10.5281/zenodo.21518730`) is for
the upstream-index method, not the inputs.

**Licences that apply to what we collect** (from `NOTICE`):

| Source | Licence | Applies to |
|---|---|---|
| Lynker Spatial Reference Fabric (derived data) | CC BY-SA 4.0, credit "Lynker Corporation" | All domains |
| TDX-Hydro (NGA) | CC BY-SA 4.0 | All domains except Hawaii and PRVI, including the CONUS reference |
| HydroSHEDS v2 grids | CC BY 4.0 | All domains except Hawaii and PRVI. This supports rows 6 and 7 being HydroSHEDS v2. |
| HydroLAKES v1.0 | CC BY 4.0 | Alaska lake polygons |
| NHDPlus HR | US Government work, public domain | Hawaii, PRVI |

CC BY-SA requires attribution and ShareAlike on adaptations, so a HydroShare
resource holding these inputs should carry the attribution text from `NOTICE`.

**Inference, not stated upstream:** the folder name `reference/v4/` suggests OWP
intends to track the reference fabric the same way, but nothing on the branch says so.

### 9.1 Needed for the first goal (VPU 16, CONUS domain)

| # | Manifest role (exact) | What it is | Example file name (illustrative) | Source of the example | Do we already hold something similar? |
|---|---|---|---|---|---|
| 1 | `input_manifest.json` | MD5 and size of every input, plus the tile list for each VRT | `input_manifest.json`; also `owp-inputs/national_inputs_manifest.json` | `run_vpu.R`, `hf_output_manifest` docs | No |
| 2 | `reference_conus` | Reference fabric GeoPackage with `flowpaths` and `divides` for the CONUS domain (Lynker Reference Fabric) | `conus_reference.gpkg` | `vignettes/inputs.Rmd` | **No.** We hold v2.2 and v2.3 reference parquet per VPU (`superconus/v2.2/{divides,flowpaths,network}/vpuid_16.parquet`) and `superconus/reference_hydrofabric.gpkg`, but the v4 column names differ and the version is unconfirmed. |
| 3 | `hydrolocations` | One GeoPackage of POINT hydrolocations with `hl_reference` (gages, assimilation and routing points), already snapped | **`OWP_specd_hydrolocations.gpkg`** (tracked by OWP in `reference/v4/hydrolocations/` on branch `dvc-hl-setup`; likely the v4 set, see 9.0); also `merged_hydrolocations.gpkg` (the checked set) and `owp_gages.gpkg` (a raw input to `prepare_hydrolocations()`) | `dvc-hl-setup` branch; `check_hydrolocation_input`, `prepare_hydrolocations` docs | **Partly.** We hold `superconus/hydrolocations/vpuid_16.parquet`. v4 wants one gpkg and drops `wbin` types by default. |
| 4 | `fdr_conus` | D8 flow direction, NHDPlus V2.1, 30 m, as VRT **plus tiles** | `conus/fdr.vrt` | `vignettes/inputs.Rmd` | **Likely yes.** `NHDSnapshot/FDR/16/16a_fdr.tif`, `16b_fdr.tif` (DVC), VRT built by our `build_fdr_vrt` stage. Confirm it is the same NHDPlus V2.1 product. |
| 5 | `fac_conus` | D8 flow accumulation, NHDPlus V2.1, 30 m, VRT plus tiles | `conus/fac.vrt` | `vignettes/inputs.Rmd` | **Likely yes.** `NHDSnapshot/FAC/16/16a_fac.tif`, `16b_fac.tif`. |
| 6 | `fdr_conus_fallback` | Fallback flow direction where the primary grid cannot delineate a divide | `rasters/hydrosheds_v2/hydrosheds_conus_dir.vrt`; also matches pattern `*_dir_1s_*` (e.g. `na_dir_1s_v2.vrt`) | `tests/testthat/test-attribution-policy.R` | **No** |
| 7 | `fac_conus_fallback` | Fallback flow accumulation | `rasters/hydrosheds_v2/hydrosheds_conus_acc.vrt`, `rasters/hydrosheds_v2/na_acc_1s_v2.vrt`; a GEDTM30 variant `rasters/gedtm30/gedtm_fac.vrt` is also recognised | same test file | **No** |
| 8 | `hydraulics` | RiverML channel table (parquet keyed by `feature_id`; columns include `owp_y_bf`, `owp_tw_bf`, `owp_roughness_bathy`, `slope_m_m`) | `superconus_ml_attributes_v2.parquet` (RiverML v2); the earlier channel-geometry table is also accepted | `R/build_nextgen.R` docs | **Probably the earlier form.** `superconus/tabular/riverml_channel_geometry_with_ahg.parquet` (DVC, 188 MB). The v2 file is not held. |
| 9 | `lakes` | NWM lakes GeoPackage (waterbody and reservoir parameters) | `nwm_lakes.gpkg` | `R/build_nextgen.R` docs | **Yes**, `superconus/vector/nwm_lakes.gpkg` (DVC, from `v2.3/vector`). Confirm it matches v4. |
| 10 | `lake_mask` | Parquet mapping reach to lake, with integer columns `comid` and `wbareacomi` (NHDPlusV2 `wbareacomi` for CONUS) | **no name given** | `R/hf_core_utils.R` (`.read_lake_mask`) | **No** |

Lakes (9) and the lake mask (10) are optional in `run_pipeline()` but
`run_vpu.R` requires both roles, and lake handling is part of the delivered
product, so treat them as required.

### 9.2 Not needed for VPU 16, needed for a full national build

Same roles with a domain suffix, one set per domain:

| Domain (VPU) | Roles |
|---|---|
| Alaska (19) | `reference_ak`, `fdr_ak`, `fac_ak`, `hydraulics_ak`, `lakes_ak`, `lake_mask_ak` |
| Hawaii (20) | `reference_hi`, `fdr_hi`, `fac_hi`, `hydraulics_hi`, `lakes_hi`, `lake_mask_hi` |
| Puerto Rico / Virgin Islands (21) | `reference_prvi`, `fdr_prvi`, `fac_prvi`, `hydraulics_prvi`, `lakes_prvi`, `lake_mask_prvi` |

Example grid names from upstream: `hi/hi_fdr.vrt`, `hi/hi_fac.vrt`,
`prvi/prvi_fdr.tif`, `prvi/prvi_fac.tif`, `ak/fdr.vrt`, `ak/fac.vrt`,
`hi_reference.gpkg`, `prvi_reference.gpkg`, `ak_reference.gpkg`. Alaska grids are
HydroSHEDS v2 (1 arc-second); Hawaii and PRVI are NHDPlus HR (10 m). The
hydrolocations gpkg (role 3) is shared by every domain. The merge step also reads
`inst/extdata/rpu_vpu_out.csv`, which ships inside the package, so it is not an
input to collect.

### 9.3 Inputs of our own that v4 does not replace

Still needed by the stages we keep (`minimal_attributes`, `vaa`), and already in
DVC: `superconus/gridded/{ISLTYP,IVGTYP}.tif`, `superconus/derived/CONUS_imp_240.tif`,
`superconus/tabular/nwm_gw_basins.parquet`, `superconus/gridded/soil/`,
`superconus/gridded/slope.tif`, and `NHDSnapshot/DEM/16/dem16.vrt` with its
tiles. No new collection needed unless v4's reference changes the VPU extents.

### 9.4 What to look for first

Highest value, in order:
1. **`input_manifest.json`** and the staged-input bundle it describes. If found,
   it answers rows 2-10 in one step, including exact file names.
2. **Reference fabric (row 2)**: the Lynker Reference Fabric version used for NWM
   v4, in the `flowpaths` + `divides` GeoPackage form.
3. **Lake mask (row 10)** and **HydroSHEDS v2 fallback grids (rows 6-7)**, which
   we hold nothing for.
4. **`superconus_ml_attributes_v2.parquet` (row 8)**, to replace the earlier
   channel table.
5. **Confirm rows 3, 4, 5 and 9** are the same products v4 expects, rather than
   collecting again.

Upstream documents no location (9.0), so this needs a request to OWP or Lynker.
Useful asks: the DVC remote behind `OWP_specd_hydrolocations.gpkg`, and the
staged bundle with `input_manifest.json`. Contacts visible in the upstream git
history: Riley McDermott (`main`), the `dvc-hl-setup` authors (bolotinl,
L-HernandezGonzalez, LilianaHernandez-NOAA), and Mike Johnson (Lynker, package
author).

### 9.5 Questions to answer when collecting

- Exact upstream version, date and checksum for each file.
- Licence per file (the reference and TDX-derived products are CC BY-SA 4.0).
  This decides what can go in the HydroShare resource and the DVC remote.
- Whether the HydroShare resource should hold the **whole staged bundle** (so
  `input_manifest.json` stays valid) or per-VPU slices (smaller, matches our
  existing `vpuid_NN` layout). The v4 manifest paths are relative to the
  bundle root, so a per-VPU slice would need its own manifest.
- Where each file is documented: this should be the HydroShare resource
  description, with a pointer from the root `README.md`.

## Appendix A. Deferred Story drafts

Two Stories from section 8 were deferred (2026-12-11) until the first VPU 16 run (CAM-1779) is done. Their drafts are kept here so they are not lost. They are not yet in Jira.

### A.1 Run the minimal_attributes divide part and vaa on v4 output

```text
Goal: The v4 Build keeps the minimal_attributes divide attributes and the vaa (Noah-OWP) attributes, run on the v4-native NextGen GeoPackage.

Done when:

- The divide part of minimal_attributes (soil type, vegetation type, impervious surface and groundwater basin attributes) runs on ngen_vpu16.gpkg from v4. v4 already writes the channel attributes (flowpath-attributes and flowline-attributes) when nextgen_fabric() is given the RiverML table, so that part of the stage is dropped or reduced; the choice is recorded here.
- The vaa stage runs on the v4 output, which still carries divide_id on its divides layer.
- Both stages are added to pipelines/v4.0/dvc.yaml with their inputs (section 9.3 of docs/v4-alignment-review.md) and write to ngen-workflow/output/v4.0/.
- Where hfngen::minimal_div_atts() or the vaa script fail on the v4 layer or column names, the cause and the fix are recorded.
- Known vaa defects CAM-1761, CAM-1762 and CAM-1763 are not fixed here; the result notes whether they still apply on v4 output.

Context: v4 has no counterpart for these divide attributes. Requires hfngen and zonal in the image used to run them (see the v4 Docker image Story).

Blocked by: the VPU 16 end-to-end run Story.
```

### A.2 Decide whether to keep a reconcile shim or publish the v4-native schema

```text
Goal: We decide whether the v4 pipeline keeps a reconcile stage that converts v4 output to the v2.2 schema, or publishes the v4-native schema, and we know what each choice breaks.

Done when:

- The consumers of our reconcile output are listed with what each reads: the Consistency Checks, the subsetter and viewer (parquet and PMTiles export), and any ngen or NGIAB use.
- For each, we record whether it can read the v4-native schema (flowpath_id, flowpath_toid, mainstem_id, nexus_toid, fp- / nex- / tnx- ids, the v4 network layer) with no change, with a small change, or not at all. The schema differences are in section 4 of docs/v4-alignment-review.md.
- The decision is recorded as an ADR under docs/adr/ (shim, native schema, or both), with the reasons and the follow-up work it implies.
- Follow-up Stories are proposed for the chosen option. This Story builds nothing.

Why: the output schema is the main integration risk. Everything downstream of our reconcile stage assumes the v2.2 shape.

Blocked by: the VPU 16 end-to-end run Story, because the decision needs real v4 output to test consumers against.
```
