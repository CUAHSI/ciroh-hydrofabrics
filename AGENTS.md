# AGENTS.md

Instructions for AI coding agents working in this repository
(CUAHSI/ciroh-hydrofabrics). See `.ai/PROJECT_CONTEXT.md` for a full
description of the project structure and purpose.

## General Guidance
- This repo manages large geospatial data via DVC. Never commit large
  binary artifacts (`.gpkg`, `.tif`, `.parquet`, etc.) directly to git —
  they must be tracked with `dvc add` / pipeline stages and referenced via
  `.dvc` files.
- Prefer editing pipeline stage scripts in `ngen-workflow/R`,
  `ngen-workflow/Python`, or `ngen-workflow/bash` over ad hoc scripts when
  changing pipeline behavior, and keep `pipelines/<scenario>/dvc.yaml` and
  `params.yaml` in sync with any stage changes.
- When modifying the `subsetter/` Vue app, keep changes scoped there; it is
  independently deployed to GitHub Pages via
  `.github/workflows/deploy_pages.yaml`.
- Update the root `README.md` when pipeline stages, parameters, or outputs
  change, since it is the canonical stage-by-stage reference.
- Do not commit credentials (AWS/HydroShare profiles, tokens). Check for
  stray files like `github_token.txt` before adding new secrets.
- Always use the project's pixi environment (`pixi.toml` in the repo root)
  for Python: run scripts and tests with `pixi run ...` (for example
  `pixi run pytest tests/scripts/test_topology_fix.py` or `./run_tests.sh`),
  never the system Python. Install missing libraries into it with
  `pixi add <package>` (or `pixi add --pypi <package>`) and commit the
  resulting `pixi.toml` and `pixi.lock` changes.
- Write all agent scratch files (Jira dumps, comment and description
  bodies, helper scripts, backups) under `.scratch/`, not `/tmp` or the
  OS temp directory: the file tools and terminal `cd` only reach paths
  inside the project, and `.scratch/` survives reboots. Save handoff
  documents to `.scratch/handoffs/`, named `YYYY-MM-DD-<topic>.md`.
  `.scratch/` is git-ignored local scratch space: never commit it, and
  don't treat it as shared or current documentation.
- Propose an update to this file (`AGENTS.md`) whenever new standing
  instructions or conventions are established for this repository.
- Show the user every Jira write (create, edit, comment, transition,
  assign, link, date, or parent change) and wait for approval before
  running it. Batch related writes into one request so they can be
  approved together.
- Exception to the Jira approval rule above: when the user says a PR has
  been merged, update its Jira ticket without asking. Confirm the merge on
  GitHub (`gh pr view <n> --json state,mergeCommit`), post a comment linking
  the PR and merge commit, then transition the ticket to `Done`. This
  covers only that ticket's closing comment and transition; every other
  Jira write still needs approval.


## Coding Principles
- Follow the Unix philosophy: write small, focused pieces of code that do
  one thing well and compose cleanly, rather than monolithic scripts.
- Favor simple, easy-to-understand code over clever or overly compact
  solutions, even if it's more verbose.
- Comments are required on non-trivial code and should explain what is
  being done at a high level (intent/purpose), not restate the code
  line-by-line.
- Agents must always ask the user before editing tracked files in this
  repo; do not make direct edits without explicit confirmation first.
  Files under `.scratch/` need no confirmation.

## Agent skills

### Issue tracker

Work items live in Jira project `CAM` under Objectives CAM-969, CAM-974, and CAM-1551 (label `HydroFabric`), managed with `acli`; GitHub is for code and PRs only. See `docs/agents/issue-tracker.md`.

### Triage labels

Default vocabulary (`needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`), applied as Jira labels alongside `HydroFabric`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one root `GLOSSARY.md` plus `docs/adr/`. See `docs/agents/domain.md`.
