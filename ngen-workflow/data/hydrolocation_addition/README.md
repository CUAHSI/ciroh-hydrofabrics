# Hydrolocation additions

Input data for `pipelines/hydrolocation_addition`. A `hydrolocation_additions.csv` lists points of
interest (reservoirs, diversions, gages, ...) to append to the NOAA reference `hydrolocations`
layer before `refactor`. The design is in
[`docs/specs/hydrolocation-addition-spec.md`](../../../docs/specs/hydrolocation-addition-spec.md)
(section 3.2, task HA-02).

- [`hydrolocation_additions_example.csv`](hydrolocation_additions_example.csv): example rows for
  the Strawberry domain (`strawberry_14060004`, VPU 14).
- Validator: [`ngen-workflow/Python/hydrolocation_additions_schema.py`](../../Python/hydrolocation_additions_schema.py).

```bash
pixi run python ngen-workflow/Python/hydrolocation_additions_schema.py \
  ngen-workflow/data/hydrolocation_addition/hydrolocation_additions_example.csv \
  --vpuid 14 --contributor "My Organization" [--output normalized.csv]
```

It lists every problem it finds and exits with status 1, or prints the row count per `hl_type`.
Row numbers in messages count data rows from 1, ignoring the header and `#` comment lines.

## File format

- UTF-8 CSV with a header row. Lines starting with `#` are comments; do not use `#` inside values.
- Values are read as text and trimmed; empty cells are missing values. Ids keep leading zeros
  (`09287000`).
- Only the columns below are allowed; any other column is an error, so typos in optional columns
  are caught. Put notes in `description`.

| Column | Required | Rule |
|---|---|---|
| `hl_type` | yes | Id system of `hl_link`, lowercase letters, digits or `_` (no `-`). e.g. `nwis`, `diversion`, `resops`. |
| `hl_link` | yes | Id in that system. `(hl_type, hl_link)` must be unique in the file. |
| `latitude` | yes | Number. For a projected EPSG this is the y (northing) coordinate. |
| `longitude` | yes | Number. For a projected EPSG this is the x (easting) coordinate. |
| `epsg` | yes | EPSG code of the coordinates (e.g. `4326`, `5070`). Geographic coordinates must be within ±90 / ±180. |
| `hl_source` | no | Data provider. Defaults to `--contributor` (pipeline `contributor` param). |
| `hl_class` | no | NOAA class, same token rule as `hl_type`. Defaults from `hl_type` (table below); required when `hl_type` has no default. Decides which points force a nexus (`aggregate.poi_classes`). |
| `flowpath_id` | no | Reference flowpath id (NHDPlusV2 COMID), positive integer. If empty, the pipeline links the point to a flowpath. |
| `vpuid` | no | Must equal the pipeline VPU when `--vpuid` is given. |
| `link_method` | no | How `flowpath_id` was chosen (filled by source harmonizers). |
| `description` | no | Free text. |

The normalized table (`--output`) has all columns in this order, typed values, defaults filled in,
and `hl_reference = <hl_type>-<hl_link>` (NOAA convention) after `hl_link`. `hl_id`, `poi_id`,
`hl_uri`, `pathmeas` and `reachmeas` are assigned later by the `hydrolocation_addition` stage.
New `hl_id`/`poi_id` values start at 1,000,000,000 and an addition on a flowpath that already has a
POI reuses its `poi_id` (id rules: spec section 3.6).

## Adding the rows to a reference hydrofabric

The `hydrolocation_addition` stage (`hydrolocation_addition.additions_csv` in the
[pipeline params](../../../pipelines/hydrolocation_addition/params.yaml)) runs
[`hydrolocation_addition.py`](../../Python/hydrolocation_addition.py) on the corrected
reference. It can also be run directly, with one or more CSVs (ids follow the order given):

```bash
cd ngen-workflow
pixi run python Python/hydrolocation_addition.py <reference.gpkg> <out.gpkg> \
  data/hydrolocation_addition/hydrolocation_additions_example.csv \
  --vpuid 14 --contributor "My Organization" [--snap-meters 1000] [--id-offset 1000000000]
```

- A row with `flowpath_id` keeps it if that flowpath is in the reference; otherwise the row is
  skipped as unlinked. A row without one goes to the nearest flowpath within `--snap-meters`, or
  is skipped as unlinked.
- `out.gpkg` is a copy of the reference with the linked rows appended to `hydrolocations` and a
  `hydrolocation_additions_report` table (one row per submitted addition: `status`, `reason`,
  linked flowpath, `link_method`, distance, measures, ids). A summary is printed.
- Rows already in the hydrofabric are not detected yet (HA-07): the example's `resops-493` is
  added next to the existing `grand-493`.

`hl_type` names an id system, so do not reuse an existing NOAA type for ids from another system.
For example, NOAA `reservoir` holds NWS ids (`reservoir-228`), so ResOpsUS dams use `resops`, the type the official NOAA v2.2 NextGen hydrofabric already uses (e.g. `resops-502`).

### Water-management sources

- **ResOpsUS** (Reservoir Operations, US): historical daily reservoir operations (storage, inflow,
  release) for large reservoirs in the contiguous US
  ([Steyaert et al., 2022, *Scientific Data* 9, 34](https://doi.org/10.1038/s41597-022-01134-7)).
  Its `DAM_ID` is the GRanD id, so `resops-<id>` and `grand-<id>` can be the same dam (HA-07).
  Used as `ngen-workflow/data/water_management/feature_sources/reservoirs/updated_reservoir_attributes.csv`.
- **GRanD** (Global Reservoir and Dam database): dam and reservoir attributes (`RIVER`, `CAP_MCM`,
  `DAM_HGT_M`, `AREA_SKM`, `MAIN_USE`) joined to ResOpsUS on `DAM_ID`. NOAA already carries GRanD
  dams as `hl_type = grand`.
- **WaDE** (Water Data Exchange, Western States Water Council) water-rights records and the
  **Lopez et al. (USGS)** diversion point table, which gives the diversion locations (CO, NM, UT,
  WY): points of diversion, `hl_type = diversion`, `hl_link` = WDID.

### Default `hl_class` by `hl_type`

From the NOAA v2.2 `hydrolocations` layer (VPU 14), plus `resops` (official NextGen v2.2 type) and `diversion`:

| `hl_class` | `hl_type` |
|---|---|
| `bridge` | `nbi` |
| `dam` | `grand`, `nid` |
| `diversion` | `diversion` |
| `gage` | `nwis`, `lid`, `rfc` |
| `model` | `term` |
| `power` | `hilarri`, `te` |
| `reservoir` | `reservoir`, `resops` |
| `waterbody` | `lake`, `lakeparm`, `wbout` |
| `watershed` | `huc12` |

## Mapping to the community template

Each row can be submitted upstream with the
[`06-hydrolocations`](https://github.com/lynker-spatial/community.fabric/blob/main/.github/ISSUE_TEMPLATE/06-hydrolocations.yml)
issue template of `lynker-spatial/community.fabric` ("Report many" mode: one value per line per
field). The export helper is task HA-13.

| Template field | Template required | CSV column | Notes |
|---|---|---|---|
| Hydrofabric Version | yes | – | Pipeline setting (`v2.2`). |
| Report Mode | yes | – | "single" for one row, "many" otherwise. |
| VPU(s) | yes | `vpuid` | Pipeline `vpuid` when empty. |
| HL Reference(s) | yes | `hl_type` | The template field holds the id system (e.g. `usgs-gage`), not NOAA's `<hl_type>-<hl_link>`. |
| HL Link(s) | yes | `hl_link` | |
| HL Source (Optional) | no | `hl_source` | |
| Target Flowpath ID(s) | yes | `flowpath_id` | Optional here, but required upstream: fill it (or use the pipeline's linked id) before submitting. |
| Latitude(s) | yes | `latitude` | |
| Longitude(s) | yes | `longitude` | |
| EPSG Code(s) | yes | `epsg` | |
| Describe the new hydrolocation(s) | no | `description` | The template has one description for all rows. |
| – | – | `hl_class`, `link_method` | Local only; no template field. |

The template is still changing (see
[community.fabric#2](https://github.com/lynker-spatial/community.fabric/issues/2)); check the
mapping against the current template before submitting.
