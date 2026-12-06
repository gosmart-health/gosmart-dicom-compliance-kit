---
name: quality_check
description: Check code quality with ruff and run the full unit test suite
---

# quality_check

Check the quality of the source code.

## Usage

Use it when you are partially done with coding.

## Steps

1. Run through `ruff` on the entire code set under `src` and `tests` (`uv run ruff check .` and `uv run ruff format --check .`)
2. Run the full unit tests (`uv run pytest tests/unit --verbose`)
