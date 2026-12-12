# Authentication, Authorization & Identity Security Design Specification

**Document ID:** SEC-GSDCK-001  
**Project:** `gosmart-dicom-compliance-kit` (`gosmart-dck`)  
**License:** Apache License, Version 2.0 (`Apache-2.0` — see [`LICENSE`](../../LICENSE))  
**Regulatory Alignment:** HIPAA Security Rule (§ 164.312), FDA Cybersecurity in Medical Devices (Section 524B FD&C Act), IEC 62304 Clause 5.3 *(Boundary & Delegation Specification)*  
**Software Safety Classification:** IEC 62304 Class A (Development & Engineering QA Tool Only)  
**Status:** Draft v0.1.0  

---

## 1. Executive Summary & Security Objectives

This document defines the authentication, authorization, and trust-boundary architecture for **`gosmart-dicom-compliance-kit` (`gosmart-dck`)**.

### 1.1 Explicit Scope Boundary & Reverse-Proxy Delegation

1. **Development Tool Only (Non-Clinical):** `gosmart-dck` is strictly a **software development and engineering QA verification tool** and is **not intended for clinical production use** (`REQ-SEC-006`).
2. **Not Intended for Public Network Exposure:** The application is **not intended to be serviced on a public network endpoint**. While `gosmart-dck` binds to local loopback (`127.0.0.1`) by default (`REQ-SEC-001`), the developer cannot technically enforce or prevent downstream operators from exposing the socket externally; under the [Apache License, Version 2.0](../../LICENSE), operators deploy and configure the software on an **"AS IS" BASIS** at their sole responsibility.
3. **Inbound API Security Out of Scope (Delegated to LiteSpeed / Nginx):** Inbound HTTP authentication (AuthN), role/relationship authorization (AuthZ), TLS 1.3 termination, IP allowlisting, and request rate limiting are **explicitly outside `gosmart-dck`'s scope** (`REQ-SEC-005`). Whenever `gosmart-dck` is accessed across an internal engineering network, API perimeter security is expected to be provided by an external reverse web proxy such as **LiteSpeed** or **Nginx** (or by the host application when imported in-process inside **GoSmart Graphite**).

### 1.2 In-Scope Application Security Objectives
Within its local process boundary, `gosmart-dck` enforces:
- **Loopback Socket Default (`127.0.0.1`)** to avoid accidental LAN/WAN exposure on developer workstations (`REQ-SEC-001`).
- **Filesystem Resource Authorization (`GOSMART_DCK_ALLOWED_INPUT_DIRS`)** preventing REST callers from reading or traversing outside explicitly permitted local directories (`REQ-SEC-002`).
- **Outbound Service-to-Service Credential Hygiene (`GOSMART_DCK_DICTIONARY_API_KEY`)** protecting optional client credentials sent to the GoSmart Dictionary Service via Pydantic `SecretStr` (`REQ-SEC-005`).

---

## 2. Identity & Access Control Architecture

```mermaid
flowchart TB
    subgraph ModeA["Mode A: In-Process Python SDK (GoSmart Graphite)"]
        GraphiteAuth["GoSmart Graphite Host (Enforces JWT / OAuth2 / Graph ReBAC)"]
        SDKCall["gosmart_dck.ComplianceValidator (In-Process Library Call)"]
        GraphiteAuth -->|"Trusted In-Process Invocation"| SDKCall
    end

    subgraph ModeB["Mode B: Local Developer Workstation"]
        DevLoop["Developer / Pytest / Local QA Client"]
        LoopbackAPI["gosmart-dck Uvicorn (127.0.0.1:8082 — Loopback Only)"]
        DevLoop -->|"Localhost Loopback"| LoopbackAPI
    end

    subgraph ModeC["Mode C: Internal Engineering Network (Reverse-Proxy Fronted)"]
        IntUser["Authorized Internal QA Client"]
        Proxy["LiteSpeed or Nginx Reverse Web Proxy (Out-of-Scope Perimeter: TLS 1.3, OIDC/JWT/mTLS/Basic Auth, IP Allowlist, Rate Limit)"]
        UpstreamAPI["gosmart-dck Uvicorn (Bound to 127.0.0.1:8082)"]
        IntUser -->|"HTTPS + Auth"| Proxy
        Proxy -->|"Authenticated Local Upstream"| UpstreamAPI
    end

    subgraph AppControls["In-Scope gosmart-dck Resource & Outbound Controls"]
        PathGuard["PathSandbox (GOSMART_DCK_ALLOWED_INPUT_DIRS + Upload Ceiling)"]
        OutCred["HttpDictionaryClient (SecretStr GOSMART_DCK_DICTIONARY_API_KEY)"]
        DictAPI["GoSmart Dictionary Service REST API"]
        OutCred -->|"X-API-Key (gs_dict_*) or Bearer Token"| DictAPI
    end

    SDKCall --> OutCred
    LoopbackAPI --> PathGuard
    LoopbackAPI --> OutCred
    UpstreamAPI --> PathGuard
    UpstreamAPI --> OutCred
```

### 2.1 Local Filesystem & Remote URI Resource Controls (`REQ-SEC-002`)
Even when requests pass through a trusted loopback client or an upstream **LiteSpeed** / **Nginx** reverse proxy, `gosmart-dck` enforces resource access controls at the application layer:
- All local `file://` and filesystem path inputs are canonicalized via `Path.resolve(strict=True)`; non-local `file://` authorities, unsupported schemes (`ftp://`, `s3://`, `gs://`), `..` parent-directory escapes, and symlinks resolving outside `GOSMART_DCK_ALLOWED_INPUT_DIRS` are rejected without echoing host directory paths.
- Remote `http://` and `https://` URI downloads are governed by `GOSMART_DCK_ALLOW_REMOTE_URIS` (default `True`), optional `GOSMART_DCK_ALLOWED_REMOTE_HOSTS`, `GOSMART_DCK_URI_FETCH_TIMEOUT_SEC` (`30.0`s), and streaming `GOSMART_DCK_MAX_UPLOAD_MB` (`512` MiB) cutoffs, with URL credentials and query strings stripped from tracked labels and logs.
- Local source DICOM files are opened strictly in read-only binary mode (`REQ-SEC-007`), and validation results deliver CSV streams inline in JSON rather than exposing local files directly.

---

## 3. API & Service-to-Service Authentication Controls

### 3.1 External Reverse Web Proxy Expectations (LiteSpeed / Nginx — Out of Scope)
When operators deploy `gosmart-dck` on a shared internal development server rather than single-user localhost, the external **LiteSpeed** or **Nginx** reverse proxy is expected to enforce:
1. **Loopback Upstream Isolation:** Keep `GOSMART_DCK_HOST=127.0.0.1` so Uvicorn is unreachable directly from network interfaces, accepting traffic solely from the local LiteSpeed/Nginx proxy process.
2. **TLS Termination & Client AuthN/AuthZ:** Terminate HTTPS (TLS 1.2+/1.3) and enforce enterprise authentication (e.g., OIDC/OAuth2 auth-request module, mTLS client certificates, or reverse-proxy API key/Basic verification) and private-subnet IP allowlisting before forwarding `/api/v1/*` requests.
3. **Request Body Alignment:** Align proxy body-size limits (e.g., Nginx `client_max_body_size 512m;`) with `GOSMART_DCK_MAX_UPLOAD_MB` (`512` MiB default) and propagate `X-Request-ID` for `structlog` correlation (`REQ-FUN-015`).

### 3.2 Outbound Service-to-Service Authentication (`GOSMART_DCK_DICTIONARY_API_KEY`)
To query normative DICOM specifications from a protected **GoSmart Dictionary Service** instance (`REQ-INT-003`, `REQ-SEC-005`):
- **Credential Configuration:** `GOSMART_DCK_DICTIONARY_API_KEY` is typed as `Optional[pydantic.SecretStr]` (default `None` for unauthenticated local Dictionary instances).
- **Header Injection:**
  - Values prefixed with `gs_dict_` (GoSmart Dictionary Service standard API key prefix) are transmitted via the `X-API-Key` HTTP header (or `Authorization: Bearer` per configured auth scheme).
  - Standard JWT/Bearer tokens are transmitted via `Authorization: Bearer <token>`.
- **Zero Credential Leakage:** Raw secret values are accessed exclusively via `.get_secret_value()` at outbound `httpx` header construction time and are never serialized in Pydantic dumps, exception messages, CSV reports, or 7-day rotating `structlog` JSONL files.

---

## License

Copyright (c) 2026, GoSmart Health — Licensed under the [Apache License, Version 2.0](../../LICENSE) (`Apache-2.0`). Distributed on an **"AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND**, either express or implied.
