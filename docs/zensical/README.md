# GoSmart DICOM Compliance Kit Documentation (Zensical)

This directory contains the **user-facing product documentation site** for
**GoSmart DICOM Compliance Kit (`gosmart-dck`)**, built with
[Zensical](https://zensical.org/).

## Prerequisites

Docs tooling lives in the `docs` dependency group (kept out of runtime
dependencies):

```bash
uv sync --group docs
```

## Build & Preview

Run commands from this directory (`docs/zensical/`):

```bash
# Live-reload preview at http://127.0.0.1:8000
uv run --group docs zensical serve

# Production build into ./site/ (fails on broken internal links)
uv run --group docs zensical build --strict --clean
```

Internal engineering and regulatory documents (`docs/design/` and
`docs/design-notes-informal/`) are **not** part of this site; they stay
in-repo for contributors.
