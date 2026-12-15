#!/bin/bash
uv run uvicorn gosmart_dck.main:app --host 127.0.0.1 --port 8082 --reload
