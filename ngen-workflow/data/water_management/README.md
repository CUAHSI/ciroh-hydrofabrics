# Water-management input data

Inputs for adding diversions and reservoirs to a NOAA v2.2 based hydrofabric (VPU 14, Upper
Colorado). Two pipelines read them:

- [pipelines/hydrolocation_addition](../../../pipelines/hydrolocation_addition/README.md): adds
  the points as hydrolocations before `refactor` (`harmonize_sources` stage).
- [pipelines/water_management_subset](../../../pipelines/water_management_subset/README.md): the
  baseline, which attaches them after `reconcile` (`water_management` stage).

The full-VPU `pipelines/water_management` pipeline that first used this data was removed; its
guide is in git history (`pipelines/water_management/README.md` before the removal).

## Layout

Shared processing scripts stay in `ngen-workflow/bash/` and `ngen-workflow/Python/`. The
water-management inputs are grouped by role:

```text
ngen-workflow/data/water_management/
├── corrections/
│   └── topology.csv
├── domains/
│   └── strawberry_14060004/
├── feature_sources/
│   ├── diversions/
│   ├── reservoirs/
│   └── wade_data/
└── reference_data/
    ├── usgs_reference/
    └── wbd/
```

| Path | Contents | Used by |
|---|---|---|
| `corrections/topology.csv` | Topology corrections (`reference_corrections.topology_csv`). Header-only: no corrections specified. | both |
| `domains/<domain.name>/` | Domain boundary polygon (`domain.boundary`). Default: Strawberry HUC8 14060004. | both |
| `feature_sources/diversions/diversion_points_lopez.csv` | Diversion locations (Lopez et al., USGS). | both |
| `feature_sources/wade_data/<state>/{sites,waterallocations,watersources}.csv` | WaDE water-rights records for CO, NM, UT and WY. | both |
| `feature_sources/reservoirs/{updated_reservoir_attributes,GRAND}.csv` | ResOpsUS reservoirs and GRanD attributes. | both |
| `reference_data/usgs_reference/reference_CONUS.gpkg` | USGS reference flowlines (layer `reference_flowline`; `water_management.usgs_reference_gpkg`), for the GNIS names and waterbody types used in linking. | both |
| `reference_data/wbd/WBDHU2.shp` | HUC2 boundaries, used to select the VPU region. | `water_management_subset` |

- `corrections/topology.csv` and the domain polygons are small configuration files committed
  to Git. They are not DVC-managed or published to a data remote. The header-only corrections
  file means no corrections are specified, not that the topology was checked. Enabling
  corrections with zero rows still runs the correction script and rewrites layers; only the
  disabled branch guarantees a byte-for-byte copy.
- Everything under `feature_sources/` and `reference_data/` is DVC-managed: commit the `.dvc`
  pointers and ignore rules, never the data. The `.dvc` pointers sit beside their directories;
  the USGS file pointer sits beside its GeoPackage and records its source, layer and SHA256
  checksum in a `meta:` block.
- Paths in `params.yaml` name local checkouts; remote locations belong in `.dvc/config`.

## Source data on HydroShare

The source datasets are published in the HydroShare resource
[Input Data for Adding Water Management Features to a NOAA Hydrofabric v2.2–based NextGen
Hydrofabric: Upper Colorado River Basin](https://www.hydroshare.org/resource/af2d919ac7d04df4a68264ebb8078ac2/)
and exposed to DVC as the `water_management` remote in `.dvc/config`:

```ini
['remote "water_management"']
    url = s3://ciroh-data/af2d919ac7d04df4a68264ebb8078ac2/data/contents/
    profile = hydroshare
```

The resource root mirrors this folder (the same convention as the `v2.2`, `v2.3` and
`supporting` remotes), so `remote://water_management/<path>` maps to
`ngen-workflow/data/water_management/<path>`:

| Remote path | Local pointer |
|---|---|
| `feature_sources/diversions/` | `feature_sources/diversions.dvc` |
| `feature_sources/reservoirs/` | `feature_sources/reservoirs.dvc` |
| `feature_sources/wade_data/` | `feature_sources/wade_data.dvc` |
| `reference_data/wbd/` | `reference_data/wbd.dvc` |
| `reference_data/usgs_reference/reference_CONUS.gpkg` | `reference_data/usgs_reference/reference_CONUS.gpkg.dvc` |

`corrections/topology.csv` is Git-tracked configuration and is not part of the resource.

### Retrieving the data

With the `hydroshare` AWS profile configured (see [Setup](#setup)), from the repository root:

```bash
pixi run dvc pull ngen-workflow/data/water_management/feature_sources/*.dvc \
  ngen-workflow/data/water_management/reference_data/wbd.dvc \
  ngen-workflow/data/water_management/reference_data/usgs_reference/reference_CONUS.gpkg.dvc
```

Use the project environment's DVC (`pixi run dvc` or `pixi shell`). A separately installed
`dvc` whose botocore version does not match its S3 plugin fails with
`compute_endpoint_resolver_builtin_defaults() missing 1 required positional argument`.

### How the pointers were created

The pointers were first created locally with `dvc add`, which records hashes but no source
location. After the files were uploaded to the resource (2026-11-28), each pointer was
converted once to an import from the `water_management` remote. This is a one-time operation;
afterwards only the rewritten `.dvc` files and `.gitignore` entries are committed:

```bash
D=ngen-workflow/data/water_management
# Directories: the destination is the *parent* directory. Passing an existing
# directory as the destination nests the import (e.g. diversions/diversions).
for p in feature_sources/diversions feature_sources/reservoirs \
         feature_sources/wade_data reference_data/wbd; do
  pixi run dvc import-url --force "remote://water_management/$p" "$D/$(dirname "$p")/"
done
# Single file: the destination is the file path itself.
pixi run dvc import-url --force \
  remote://water_management/reference_data/usgs_reference/reference_CONUS.gpkg \
  "$D/reference_data/usgs_reference/reference_CONUS.gpkg"
```

- `--force` replaces the existing pointer and deletes the local copy before downloading, so the
  data is re-downloaded (about 3.4 GB in total). If an import fails part-way, rerun it.
- The import hashes matched the original `dvc add` hashes for all five datasets
  (`diversions` `649b2891…`, `reservoirs` `43ba23c3…`, `wade_data` `a37072f0…`, `wbd`
  `9c40dcdb…`, `reference_CONUS.gpkg` `a05212ac…`), so the HydroShare copies are identical to
  the data used during development.
- DVC writes imports as `frozen: true`, like the v2.3 imports, so `dvc status` and `dvc repro`
  do not query HydroShare on every run.
- `import-url --force` rewrites the whole `.dvc` file. The hand-written `meta:` block in
  `reference_CONUS.gpkg.dvc` (source, `source_layer`, `source_sha256`) was re-added afterwards;
  DVC preserves it from then on, and the regression tests check `meta.source_layer`.

### Updating a published dataset

1. Upload the changed files to the same path in the HydroShare resource.
2. Refresh the pointer from the repository root, for example
   `pixi run dvc update ngen-workflow/data/water_management/feature_sources/wade_data.dvc`.
   `dvc update` refreshes frozen imports and keeps them frozen.
3. Commit the updated `.dvc` file and rerun the pipeline.

To add a new source dataset, upload it under the matching path in the resource and create its
pointer with `dvc import-url` as above, not `dvc add` (which records no source location).

### Using a newer USGS reference

The pipelines select `comid`, `gnis_id`, `gnis_name` and `wbareatype` from the USGS reference
for the domain's NOAA COMIDs and write `usgs_flowpath_attributes.csv` as a stage output (do not
`dvc add` it). To switch to a newer source: upload it to `reference_data/usgs_reference/`,
create its pointer with `pixi run dvc import-url` plus a `meta:` block (source, layer, SHA256),
and set `water_management.usgs_reference_gpkg` (and `usgs_reference_layer` if needed) in the
pipeline's `params.yaml`. The source must share NOAA's reference COMIDs; different identifiers
or renamed columns need an explicit mapping. To build the CSV alone, from the repository root:

```bash
pixi run python ngen-workflow/Python/water_management.py extract-usgs-attributes \
  /path/to/new_usgs_reference.gpkg .scratch/usgs_flowpath_attributes.csv \
  --usgs-layer reference_flowline --reference-gpkg /path/to/reference.gpkg
```

Without `--reference-gpkg` it extracts the whole layer.

## Running the pipelines

Prerequisites: DVC with access to the data remotes (`v2.2`, `v2.3` and `supporting` for shared
inputs, `water_management` for these sources), Docker Compose, and the published hydrofabric
container image.

### Setup

Clone the repository and create the pixi environment, which provides DVC, the AWS CLI and the
Python test dependencies:

```bash
git clone https://github.com/CUAHSI/ciroh-hydrofabrics
cd ciroh-hydrofabrics
pixi workspace platform add linux-64
pixi install
pixi shell
aws configure --profile hydroshare
aws configure set profile.hydroshare.endpoint_url https://s3.hydroshare.org
```

- `pixi workspace platform add linux-64` only matters on a platform that
  [pixi.toml](../../../pixi.toml) does not list yet (it lists `osx-arm64` and `linux-64`).
- `pixi shell` activates the project environment; without it, prefix commands with `pixi run`.
- `aws configure --profile hydroshare` asks for the access key and secret of a HydroShare S3
  service account (see [HydroShare S3 credentials](../../../README.md#hydroshare-s3-credentials)).
  The second `aws configure` command is required: it points the profile at HydroShare instead
  of AWS, and `aws configure` does not prompt for it.

### Container image

Every stage runs inside the `hydrofabric` service from
[docker-compose.yml](../../../docker-compose.yml), image
`cuahsi/ciroh-hydrofabrics-hydrofabric:latest`. Use the image published on Docker Hub (digest
`sha256:f03369f7…`, built 2026-07-21); `docker compose run` and `docker compose pull` both
fetch it. The image has no `pyyaml`, so
[water_management.py](../../Python/water_management.py) reads `params.yaml` with `ruamel.yaml`
(shipped through conda) and uses `pyyaml` only when installed (for example in the pixi
environment). Both parse the pipelines' `params.yaml` files identically.

To confirm that your local image is the published one and can read the settings, from the
repository root:

```bash
docker image inspect cuahsi/ciroh-hydrofabrics-hydrofabric:latest --format '{{.Id}}'
# expect sha256:f03369f76279...

docker compose run --rm \
  -v "$PWD/pipelines/hydrolocation_addition/params.yaml:/params/params.yaml:ro" \
  hydrofabric -lc \
  "cd Python && python -c 'from water_management import load_config; print(load_config(\"/params/params.yaml\"))'"
```

- **Do not run `docker compose build`** (or `docker compose up/run --build`).
  `docker-compose.yml` declares both `image:` and `build:`, so a build replaces the local
  `:latest` tag. The Dockerfile pins `hfutils`, but the later `remotes::install_github()` calls
  for `hfrefactor`, `hfaggregate` and `hfngen` upgrade it to the newest commit. Current
  `hfutils` removed `network_is_dag()` and makes `union_polygons()` return character IDs, and
  `hfaggregate` fails on both (`object 'network_is_dag' not found`, then
  `Can't combine ..1$set <character> and ..2$set <integer>`). The build also starts from the
  floating `rocker/geospatial:4` tag, so R, GDAL and other packages change as well.
- If a local build has replaced the image, restore the published one with
  `docker compose pull hydrofabric`.
- The published image is `arm64` only (Apple Silicon). On `amd64` hosts it has to be built
  locally, which runs into the `hfutils` problem above.
- Python in the container prints
  `ERROR 1: PROJ: proj_create_from_database: Open of /opt/conda/share/proj failed` when run as
  the compose user (`1000:1000`). It is harmless: EPSG:4326 → EPSG:5070 reprojection gives the
  same coordinates as in a fresh build, and R `sf` resolves EPSG:5070.
- `docker-compose.yml` sets `mem_limit: 16g`. Docker Desktop's own memory allocation
  (Settings → Resources) caps this; allow 12–16 GB for a full VPU run, particularly `refactor`.
