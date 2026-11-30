#!/usr/bin/env python3
"""Hydrolocation checks on the hydrolocation-addition pipeline outputs (HA-11, spec 3.5).

Checks, all on existing stage outputs, joined by `hl_reference`:

1. `added_in_refactored`, `added_in_final`: every `added` row of `hydrolocation_additions_report`
   is in the refactored reference `hydrolocations` and in the final ngen `hydrolocations`.
2. `poi_nexus`: every final hydrolocation whose class (`hydrolocation_classes`) is in
   `poi_classes` has a non-empty `nex_id` equal to `flowpaths.toid` of its `id`, and that nexus
   exists; POIs `shadowed` in `poi_report.csv` are listed instead (`poi_shadowed`). Any other
   `nex_id` must point at its flowpath's outlet too. Nexuses shared by several POIs are listed from
   `nexus_poi_conflicts.csv` (`shared_nexus`).
3. `no_lost_hydrolocations`: every reference `hydrolocations` row on a flowpath of the domain
   network is in the final `hydrolocations` (with or without `nex_id`); rows on other flowpaths are
   listed (`outside_domain`).
4. `counts`: catchment (`divides`) and `nexus` counts against a baseline gpkg (the
   `water_management_subset` output); skipped when no baseline is given or it is missing.

Writes one CSV row per check summary and per listed item (`check`, `status`, `item`, `detail`).
`status` is `pass`, `fail`, `info`, `warn` (count difference without POIs) or `skip`. Exits 1 when
any row fails (the report is still written), so DVC does not accept an invalid output.

Usage:
    python check_hydrolocations.py <reference_gpkg> <refactored_gpkg> <final_gpkg> <poi_report_csv>
        <conflicts_csv> <out_csv> <poi_classes> [--baseline <gpkg>]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd
import pyogrio

KEY = "hl_reference"
REPORT_LAYER = "hydrolocation_additions_report"
CLASSES_LAYER = "hydrolocation_classes"
COLUMNS = ["check", "status", "item", "detail"]


def read_table(gpkg: Path, layer: str) -> pd.DataFrame:
    return pd.DataFrame(pyogrio.read_dataframe(gpkg, layer=layer, read_geometry=False))


def layer_names(gpkg: Path) -> list[str]:
    return [str(name) for name, _ in pyogrio.list_layers(gpkg)]


def parse_classes(text: str) -> set[str]:
    return {item.strip() for item in text.split(",") if item.strip()}


def has_value(series: pd.Series) -> pd.Series:
    """Non-empty text (pyogrio reads NULL text as None or NaN)."""
    return series.notna() & (series.astype(str).str.strip() != "")


def is_empty(value) -> bool:
    return bool(pd.isna(value)) or str(value).strip() == ""


def row(check: str, status: str, item: str = "", detail: str = "") -> dict:
    return {"check": check, "status": status, "item": item, "detail": detail}


def summary(check: str, failed: int, total: int, what: str) -> dict:
    return row(check, "fail" if failed else "pass", "", f"{total - failed:,}/{total:,} {what}")


def check_added(reference_gpkg: Path, refactored_refs: set[str], final_refs: set[str]) -> list[dict]:
    """Check 1: added hydrolocations reach the refactored reference and the final gpkg."""
    if REPORT_LAYER not in layer_names(reference_gpkg):
        return [row(check, "skip", "", f"no {REPORT_LAYER} (hydrolocation_addition disabled)")
                for check in ("added_in_refactored", "added_in_final")]
    report = read_table(reference_gpkg, REPORT_LAYER)
    added = report.loc[report["status"] == "added", KEY].astype(str).tolist()
    rows = []
    for check, refs, where in (("added_in_refactored", refactored_refs, "refactored reference"),
                               ("added_in_final", final_refs, "final")):
        missing = [ref for ref in added if ref not in refs]
        rows.append(summary(check, len(missing), len(added), f"added hydrolocations in the {where} hydrolocations"))
        rows += [row(check, "fail", ref, f"added but missing from the {where} hydrolocations") for ref in missing]
    return rows


def check_poi_nexus(final_gpkg: Path, final_hl: pd.DataFrame, poi_classes: set[str],
                    poi_report: pd.DataFrame, conflicts: pd.DataFrame) -> list[dict]:
    """Check 2: POI-class hydrolocations sit on their flowpath's outlet nexus."""
    flowpaths = read_table(final_gpkg, "flowpaths")
    toid = dict(zip(flowpaths["id"].astype(str), flowpaths["toid"].astype(str)))
    nexus_ids = set(read_table(final_gpkg, "nexus")["id"].astype(str))
    classes = read_table(final_gpkg, CLASSES_LAYER)
    hl = final_hl.merge(classes[[KEY, "hl_class"]].drop_duplicates(KEY), on=KEY, how="left")
    status = dict(zip(poi_report[KEY].astype(str), poi_report["status"]))

    def problem(rec) -> str:
        """Why a hydrolocation's nex_id is wrong, or "" when it is fine (or has none)."""
        if is_empty(rec["nex_id"]):
            return "no nex_id"
        flowpath, nex = str(rec["id"]), str(rec["nex_id"])
        if flowpath not in toid:
            return f"nex_id {nex}: flowpath {rec['id']} not in flowpaths"
        if toid[flowpath] != nex:
            return f"nex_id {nex} is not the outlet of {flowpath} ({toid[flowpath]})"
        if nex not in nexus_ids:
            return f"nex_id {nex} not in nexus"
        return ""

    rows = []
    is_poi = hl["hl_class"].isin(poi_classes)
    checked, failed = 0, []
    for _, rec in hl[is_poi].iterrows():
        ref = str(rec[KEY])
        if status.get(ref) == "shadowed":
            rows.append(row("poi_shadowed", "info", ref, "shadowed by refactor (aggregate/poi_report.csv); no own nexus"))
            continue
        checked += 1
        why = problem(rec)
        if why:
            lost = " (lost in aggregate, poi_report.csv)" if status.get(ref) == "lost" else ""
            failed.append(row("poi_nexus", "fail", ref, f"{rec['hl_class']}: {why}{lost}"))
    # Hydrolocations outside poi_classes may share a POI's nexus; it must still be their outlet.
    for _, rec in hl[~is_poi & has_value(hl["nex_id"])].iterrows():
        why = problem(rec)
        if why:
            failed.append(row("poi_nexus", "fail", str(rec[KEY]), f"{rec['hl_class']}: {why}"))
    detail = f"POI-class hydrolocations ({','.join(sorted(poi_classes)) or 'none'}) on their flowpath's outlet nexus"
    rows.insert(0, summary("poi_nexus", len(failed), checked, detail))
    rows += failed
    for _, rec in conflicts.iterrows():
        rows.append(row("shared_nexus", "info", str(rec["nex_id"]),
                        f"poi_id {rec['poi_id']} ({rec['id']}): {rec['status']}, nexus.poi_id {rec['kept_poi_id']}"))
    return rows


def check_not_lost(reference_gpkg: Path, final_refs: set[str]) -> list[dict]:
    """Check 3: every reference hydrolocation on the domain network reaches the final gpkg."""
    hl = read_table(reference_gpkg, "hydrolocations")
    flowpaths = set(pd.to_numeric(read_table(reference_gpkg, "flowpaths")["id"]))
    inside = pd.to_numeric(hl["flowpath_id"]).isin(flowpaths)
    rows = [row("outside_domain", "info", str(ref), f"flowpath_id {fp} not in the reference flowpaths")
            for ref, fp in zip(hl.loc[~inside, KEY], hl.loc[~inside, "flowpath_id"])]
    lost = [str(ref) for ref in hl.loc[inside, KEY] if str(ref) not in final_refs]
    rows.insert(0, summary("no_lost_hydrolocations", len(lost), int(inside.sum()),
                           "reference hydrolocations in the final hydrolocations"))
    rows += [row("no_lost_hydrolocations", "fail", ref, "missing from the final hydrolocations") for ref in lost]
    return rows


def check_counts(final_gpkg: Path, baseline: Path | None, poi_classes: set[str]) -> list[dict]:
    """Check 4 (informational): catchment and nexus counts against the baseline pipeline."""
    if baseline is None or not baseline.exists():
        return [row("counts", "skip", "", f"no baseline gpkg ({baseline or 'not set'})")]
    rows = []
    for layer, name in (("divides", "catchments"), ("nexus", "nexuses")):
        count = pyogrio.read_info(final_gpkg, layer=layer)["features"]
        base = pyogrio.read_info(baseline, layer=layer)["features"]
        # Without POIs the network must equal the baseline (HA-08 decision log).
        status = "warn" if count != base and not poi_classes else "info"
        rows.append(row("counts", status, name, f"{count:,} (baseline {base:,}, {count - base:+,})"))
    return rows


def run_checks(reference_gpkg: Path, refactored_gpkg: Path, final_gpkg: Path, poi_report_csv: Path,
             conflicts_csv: Path, poi_classes: set[str], baseline: Path | None) -> pd.DataFrame:
    final_hl = read_table(final_gpkg, "hydrolocations")
    final_refs = set(final_hl[KEY].astype(str))
    refactored_refs = set(read_table(refactored_gpkg, "hydrolocations")[KEY].astype(str))
    rows = check_added(reference_gpkg, refactored_refs, final_refs)
    rows += check_poi_nexus(final_gpkg, final_hl, poi_classes,
                            pd.read_csv(poi_report_csv, dtype=str), pd.read_csv(conflicts_csv, dtype=str))
    rows += check_not_lost(reference_gpkg, final_refs)
    rows += check_counts(final_gpkg, baseline, poi_classes)
    return pd.DataFrame(rows, columns=COLUMNS)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("reference_gpkg", type=Path,
                        help="reference with additions (hydrolocations, hydrolocation_additions_report)")
    parser.add_argument("refactored_gpkg", type=Path, help="refactored reference (refactor output)")
    parser.add_argument("final_gpkg", type=Path, help="final ngen_hydrofabric_reconciled.gpkg")
    parser.add_argument("poi_report_csv", type=Path, help="aggregate/poi_report.csv")
    parser.add_argument("conflicts_csv", type=Path, help="ngen/nexus_poi_conflicts.csv")
    parser.add_argument("out_csv", type=Path, help="output: check report")
    parser.add_argument("poi_classes", help='aggregate.poi_classes, comma-separated ("" = no POIs)')
    parser.add_argument("--baseline", default="", help="baseline ngen gpkg for counts (optional)")
    args = parser.parse_args(argv)

    report = run_checks(args.reference_gpkg, args.refactored_gpkg, args.final_gpkg, args.poi_report_csv,
                      args.conflicts_csv, parse_classes(args.poi_classes),
                      Path(args.baseline) if args.baseline.strip() else None)
    args.out_csv.parent.mkdir(parents=True, exist_ok=True)
    report.to_csv(args.out_csv, index=False)

    # summary for the pipeline log: the report is short (summaries plus listed items)
    print(f"Wrote {args.out_csv}")
    for rec in report.itertuples():
        item = f" {rec.item}" if rec.item else ""
        print(f"  [{rec.status}] {rec.check}{item}: {rec.detail}")
    failed = int((report["status"] == "fail").sum())
    if failed:
        print(f"Hydrolocation checks failed: {failed:,} failing rows (see {args.out_csv})", file=sys.stderr)
        return 1
    print("Hydrolocation checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
