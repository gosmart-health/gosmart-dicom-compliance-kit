# Agent Instructions & Standard Rules

These instructions and rules apply to all AI coding agents working within this repository (`gosmart-dicom-compliance-kit` / `gosmart-dck`).

## 1. Repository & Dependency Boundaries

- Application code lives under `src/` and unit tests under `tests/unit/`.
- Manage dependencies exclusively with `uv add` / `uv remove` (never `pip`), and never hand-edit `uv.lock`. Ask before adding new runtime dependencies.
- Never include real patient data or unredacted clinical DICOM files in the repository; use synthetic or strictly de-identified test fixtures only.

## 2. Documentation & Usage Updates

If usage changes—including command-line options, environment variables, configuration settings, REST API endpoints, or capabilities:

- Review the design and reference documents under [`./docs`](./docs) (such as software requirements, system design, and verification plans) as well as [`README.md`](./README.md).
- Update and add all relevant details, parameters, descriptions, and examples to keep documentation in sync with codebase behavior.

## 3. Verification Gate (Lint, Format & Unit Tests)

Do not commit or conclude work until all checks pass:

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest tests/unit/
```

## 4. Implementation & Concurrency Standards

- **Plan First:** For new features or multi-file refactors, write an Implementation Plan (`ImplementationPlan.md`) formatted for GitHub Issues and wait for approval before coding. Do not commit `ImplementationPlan.md` to the repository.
- **Clarify Ambiguity:** Avoid making assumptions when requirements are uncertain; propose alternatives and ask for input.
- **External API Boundary:** This project integrates with the GoSmart Dictionary Service REST APIs rather than maintaining a local database. Keep external API interactions behind clean interfaces that are easily mocked in unit tests.
- **Cross-Thread Immutability:** When passing data across thread, queue, or actor boundaries, enforce immutability at the type boundary so accidental writes fail fast:
  - Prefer `@dataclass(frozen=True, slots=True)` for lightweight internal messages and Pydantic `ConfigDict(frozen=True)` at external/API boundaries.
  - Do not put mutable `list` or `dict` fields inside frozen models; use `tuple`, `frozenset`, or `types.MappingProxyType(dict(d))` (ensuring no caller retains a mutable reference).
  - For large binary or pixel payloads, pass `bytes` or mark buffers read-only (e.g., `arr.flags.writeable = False`) instead of deep-copying.

## 5. Testing

- Practice test-driven design and write modular, stateless unit tests under `tests/unit/` that run without live external services.
- If a test/fix cycle loops more than 3 times without converging, stop immediately, explain the root blocker, and ask for user input.