# Agent Instructions & Standard Rules

These instructions and rules apply to all AI coding agents working within this repository (`gosmart-dicom-compliance-kit` / `gosmart-dck`).

## 1. Documentation & Usage Updates

If usage changes—including command-line options, environment variables, configuration settings, REST API endpoints, or capabilities:

- Review the design and reference documents under [`./docs`](./docs) (such as software requirements, system design, and verification plans) as well as [`README.md`](./README.md).
- Update and add all relevant details, parameters, descriptions, and examples to keep documentation in sync with codebase behavior.

## 2. Code Quality & Linting Gate

- Do not commit or finalize code that does not pass the Ruff lint and formatting checks.
- Always run and verify:

  ```bash
  uv run ruff check .
  uv run ruff format --check .
  ```

  Ensure all issues are resolved and all checks pass prior to committing or concluding changes.

## 3. Implementations

- Always write an Implementation Plan (`ImplementationPlan.md`) usable for copying in GitHub Issues before implementing and wait for approval.
- Avoid making assumptions if you are not certain; suggest alternatives and ask for inputs.
- Practice test-driven design and always write modular tests. Do not rely on previous test states.
- This project integrates with the GoSmart Dictionary Service REST APIs rather than maintaining a local database. Keep external API interactions cleanly abstracted and mockable in unit tests.

## 4. Testing

- If testing is looping more than 3 times without converging to a resolution, stop the test, explain what you were going to resolve, and ask for user inputs.
- Keep unit tests self-contained under `tests/unit/` so they run reliably without live external services.
