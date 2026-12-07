# CSV Format

This document describes the CSV format used in the GoSmart DICOM Compliance Kit.

## File Name

It shall be the SOP Instance UID plus a `.csv` extension.

## File Format

- It uses UTF-8 encoding. All Unicode characters are encoded using UTF-8.
- It uses a comma as the delimiter.
- It uses double quotes to enclose fields that contain commas or double quotes.
- It does not use any other special characters or escape sequences.

## Columns

1. Tag: DICOM Tag, Example: (0008,0005)
2. Name: From the dictionary
3. VR: From the dictionary
4. VM: From the dictionary
5. Length: The byte length the element holds
6. Condition (R, C, O)
7. Is PHI: (Y/N): From the PHI profile
8. Has PHI: (Y/N), If this field is a PHI field and it contains PHI looking data
9. Module Name or ModuleName:Macro Name
10. Values: (If short)
11. Status: OK, WARN or FAIL
12. Reason: If Warn of Fail
