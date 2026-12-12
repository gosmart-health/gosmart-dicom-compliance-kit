# Live REST Integration Test Guide (`gosmart-dck`)

This directory contains JetBrains HTTP Client (`.http`) requests for exercising a running **GoSmart DICOM Compliance Kit (`gosmart-dck`)** server.

## 1. Start the Local Server

From the repository root:

```bash
uv run uvicorn gosmart_dck.main:app --host 127.0.0.1 --port 8082 --reload
```

## 2. Environment File (`http-client.env.json`)

The committed `http-client.env.json` points `local` to the default loopback port (`8082`):

```json
{
  "local": {
    "base_url": "http://127.0.0.1:8082"
  }
}
```

> Inbound authentication is intentionally outside `gosmart-dck` scope (handled externally by a reverse proxy such as LiteSpeed or Nginx when deployed beyond `127.0.0.1`). If you test behind an authenticated proxy, store any proxy credentials in the git-ignored `http-client.private.env.json`.

## 3. Permanent GoSmart Sample Fixtures & Optional Local Multipart Fixture

Requests **1–14** and **17–19** in [`test_gosmart_ds.http`](./test_gosmart_ds.http) run directly against the permanent public GoSmart sample DICOM fixtures on `https://gosmart.health/media/dicom/` without any local file setup:

- **CR (1 file):** `sample_cr/cr.dcm`
- **MR (10-slice series):** `sample_mr/IM_0001` through `sample_mr/IM_0010`
- **US (1 file, JPEG Baseline):** `sample_us/us.dcm`
- **CT (10-slice headerless series):** `sample_ct/1.2.392.200036.9116.2.6.1.48.1215708991.126768788*.dcm`

To also run requests **15** (multipart binary upload) and **16** (combined binary upload + remote URI), download the sample CT file locally (note: do **not** commit downloaded `.dcm` files):

```bash
curl -L -o tests/rest-integrated/sample_ct.dcm \
  https://gosmart.health/media/dicom/sample_ct/1.2.392.200036.9116.2.6.1.48.1215708991.1267687887.548548.dcm
```

## 4. PyCharm HTTP Client Default Environment

To make `local` the default environment for HTTP Request runs in PyCharm:

1. Go to **Run → Edit Configurations…**
2. Click **Edit configuration templates…** (bottom-left).
3. Select **HTTP Request**.
4. Set **Environment** to `local`, then click **OK**.
