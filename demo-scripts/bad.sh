#!/bin/bash
FILE=../tmp/dicom-failure-fixtures/core_01_mod01_missing_module_frame_of_reference.dcm
uv run gosmart-dck $FILE
