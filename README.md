<div align="center">

# Automated HTS Code Tariff-Change & Federal Register Trade Notice Exposure Ledger

**100% Deterministic, $0/Month Supply-Chain Tariff Exposure Engine for n8n Community Edition**

[![n8n](https://img.shields.io/badge/n8n-2.49.6_CE-EA4B71?style=for-the-badge&logo=n8n&logoColor=white)](https://n8n.io/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16.8_NUMERIC(12%2C2)-4169E1?style=for-the-badge&logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![Redis](https://img.shields.io/badge/Redis-7.4.2_Backoff-DC382D?style=for-the-badge&logo=redis&logoColor=white)](https://redis.io/)
[![MinIO](https://img.shields.io/badge/MinIO-S3_Object_Store-C72E49?style=for-the-badge&logo=minio&logoColor=white)](https://min.io/)
[![Gotenberg](https://img.shields.io/badge/Gotenberg-8.17.3_PDF-1E3A8A?style=for-the-badge&logo=adobeacrobatreader&logoColor=white)](https://gotenberg.dev/)
[![Mailpit](https://img.shields.io/badge/Mailpit-v1.33.1_SMTP-0F766E?style=for-the-badge&logo=maildotru&logoColor=white)](https://mailpit.axllent.org/)
[![Docker](https://img.shields.io/badge/Docker-Pinned_Images-2496ED?style=for-the-badge&logo=docker&logoColor=white)](https://www.docker.com/)
[![USITC HTS API](https://img.shields.io/badge/USITC_HTS-Free_REST_API-0B5394?style=for-the-badge&logo=fastapi&logoColor=white)](https://hts.usitc.gov/)
[![Federal Register API](https://img.shields.io/badge/Federal_Register-Free_JSON_API-334155?style=for-the-badge&logo=json&logoColor=white)](https://www.federalregister.gov/developers/documentation/api/v1)
[![Cost](https://img.shields.io/badge/Monthly_Cost-$0%2Fmonth-16A34A?style=for-the-badge&logo=opensourceinitiative&logoColor=white)](#4-0month-bill-of-materials)

</div>

---

## 1. Real-World Problem & 2025–2026 Evidence

Mid-market importers and supply-chain operations teams face sudden, high-stakes tariff revisions with near-zero lead time:

- **Fragile Manual Excel Calculators:** Practitioners on `r/supplychain` document relying on ad-hoc spreadsheets to estimate landed-cost impact across hundreds of SKUs whenever new tariff tranches hit ([r/supplychain — "Another tariff post"](https://www.reddit.com/r/supplychain/comments/1kvc95f/another_tariff_post/)).
- **<24-Hour Section 232 Notice Scrambles:** Expanded Section 232 derivative steel/aluminum HTS proclamations catch buyers off guard with open purchase orders already on the water ([r/supplychain — "Expanded 232 tariffs notice"](https://www.reddit.com/r/supplychain/comments/1mtwlxt/expanded_232_tariffs_notice/)).
- **Manual Chapter 99 Exclusion Reconciliation:** Customs teams manually track Chapter 99 exclusion headings (`9903.88.xx`) against active shipments and refund reports to avoid overpaying duties ([r/supplychain — "Step-by-step guide for ES-003 report"](https://www.reddit.com/r/supplychain/comments/1sq6pu7/cape_refunds_stepbystep_guide_for_es_003_report/)).

### Novelty Gap vs. `n8n.io/workflows`

| Existing Template | Limitation | How This System Solves It |
| :--- | :--- | :--- |
| `n8n.io/workflows/8034` | One-off EU HS code lookup only | Twice-daily automated polling of **live U.S. Federal Register JSON API + USITC HTS REST API** |
| `n8n.io/workflows/13691` & `12988` | Require paid LLMs and proprietary ERPs | **100% deterministic, zero-LLM**, exact PostgreSQL `NUMERIC(12,2)` cent-level PO math at **$0/month** |
| Manual Spreadsheets | Zero audit trail, silent rounding drift, no Chapter 99 override gate | Immutable `hts_rate_snapshots`, HITL Customs Verification Gate (`/webhook/p10/verify` & `/form/p10/verify-form`), MinIO CSV/PDF archives, and automated buyer Gotenberg PDF briefs |

---

## 2. System Architecture

### 2.1 Four-Workflow Nested Orchestration (`flowchart TD`)

```mermaid
flowchart TD
    SCHED["Twice-Daily Schedule Trigger"] --> CFG["Resolve Poll Config (live | mock)"]
    POLL["POST /webhook/p10/poll"] --> CFG

    CFG --> FEDREG["GET Federal Register JSON API<br/>(ITA / CBP / USTR / Proclamations)"]
    FEDREG --> FEDOK{"HTTP 2xx?"}
    FEDOK -- "No (403/5xx)" --> ERR502["Respond 502 + Throw UPSTREAM_HTTP_xxx"]
    ERR502 -. "n8n errorWorkflow" .-> SUB3_ERR["Sub-WF 3: Error Trigger<br/>Redis Exponential Backoff +<br/>upstream_error_log (Snapshots Untouched)"]

    FEDOK -- "Yes" --> USITC["GET USITC HTS REST API<br/>(/reststop/search)"]
    USITC --> USOK{"HTTP 2xx?"}
    USOK -- "No (403/5xx)" --> ERR502

    USOK -- "Yes" --> PERSIST["Persist Deduplicated Snapshots<br/>proj10_tariff.hts_rate_snapshots &<br/>proj10_tariff.fedreg_notices"]
    PERSIST --> NEWCHK{"New Notice / Snapshot?"}
    NEWCHK -- "No" --> DEDUP["Respond 200 Deduplicated"]
    NEWCHK -- "Yes" --> SUB1["Sub-WF 1: HTS BOM Matcher & Diff<br/>Regex 4/6/8/10-digit HTS +<br/>Exact NUMERIC(12,2) PO Variance SQL"]

    SUB1 --> FLG{"Flagged PO Variance > $0.00?"}
    FLG -- "No" --> CLEAN["Respond 200 Snapshot Persisted"]
    FLG -- "Yes" --> SUB2["Sub-WF 2: Log exposure_events<br/>(awaiting_verification) + Urgent Alert"]

    HITL_WH["POST /webhook/p10/verify"] --> DEC{"Customs Decision"}
    HITL_FORM["n8n Form /form/p10/verify-form"] --> DEC

    DEC -- "chapter99_exclusion<br/>(e.g. 9903.88.69)" --> CH99["Zero dollar_variance = 0.00<br/>status = excluded_ch99 + Audit Metadata"]
    DEC -- "confirm_applicable" --> CSV["Export Landed-Cost CSV<br/>to MinIO tariff-briefs"]
    CSV --> SUB3_PDF["Sub-WF 3: Gotenberg PDF Brief<br/>MinIO Archive + Merge Binary +<br/>Mailpit SMTP Email to Buyer"]
```

### 2.2 Exposure Event State Machine (`stateDiagram-v2`)

```mermaid
stateDiagram-v2
    [*] --> awaiting_verification: Section 232 / USITC rate delta > $0.00
    awaiting_verification --> confirmed_applicable: HITL confirm_applicable
    awaiting_verification --> excluded_ch99: HITL chapter99_exclusion (9903.88.xx)\n[dollar_variance -> $0.00]
    confirmed_applicable --> brief_dispatched: CSV exported + Gotenberg PDF\narchived to MinIO + emailed to Buyer
    excluded_ch99 --> [*]
    brief_dispatched --> [*]
```

---

## 3. Repository Layout

| Path | Purpose |
| :--- | :--- |
| `workflows/00_parent_tariff_watch_orchestrator.json` | Parent Orchestrator (`scheduleTrigger` + `POST /webhook/p10/poll`), live USITC & Federal Register polling, dedup, HTTP 403/5xx protection |
| `workflows/01_sub_hts_bom_matcher_and_diff.json` | Sub-WF 1: 4/6/8/10-digit HTS regex extraction + exact `NUMERIC(12,2)` PostgreSQL BOM/PO variance SQL |
| `workflows/02_sub_hitl_customs_verification.json` | Sub-WF 2: `exposure_events` logging, urgent alerts, `POST /webhook/p10/verify` & `/form/p10/verify-form`, MinIO CSV export, Chapter 99 override |
| `workflows/03_sub_briefing_generator_error_router.json` | Sub-WF 3: Per-supplier Gotenberg PDF tariff-impact brief, MinIO archival, Mailpit SMTP email attachment, + `Error Trigger` Redis exponential backoff |
| `sql/schema.sql` | Idempotent `proj10_tariff` DDL (`sku_bom`, `open_pos`, `hts_rate_snapshots`, `fedreg_notices`, `exposure_events`, `upstream_error_log`) |
| `sql/seed_test_data.sql` | Idempotent seed with real 10-digit USITC HTS codes (`7318.15.2030`, `8481.80.9050`, `8504.40.9550`), 3 open POs across 2 suppliers, baseline snapshots |
| `tests/fixtures/` | Sample `sku_bom.csv`, `open_pos.json`, and deterministic `section_232_fixture.json` |
| `tests/mock_trade_api.py` & `mock-trade/Dockerfile` | Lightweight stdlib sidecar (`proj10-mock-trade:8110`) for deterministic Section 232 & HTTP 403 chaos tests |
| `tests/run_tests.py` & `tests/TEST_REPORT.md` | 100% Python stdlib E2E test runner & live verified execution report |

---

## 4. $0/Month Bill of Materials

| Component | Technology / Pinned Image | Monthly Cost |
| :--- | :--- | :---: |
| Workflow Engine | Self-hosted `docker.n8n.io/n8nio/n8n:2.49.6` (CE) | **$0.00** |
| Relational Ledger | `postgres:16.8-alpine` (schema `proj10_tariff`, `NUMERIC(12,2)`) | **$0.00** |
| Error Backoff Store | `redis:7.4.2-alpine` | **$0.00** |
| S3 Artifact Archive | `coollabsio/minio:RELEASE.2025-10-15T17-29-55Z` (`tariff-briefs`) | **$0.00** |
| PDF Renderer | `gotenberg/gotenberg:8.17.3` | **$0.00** |
| Email Delivery & Inspection | `axllent/mailpit:v1.33.1` | **$0.00** |
| Tariff & Trade Notice APIs | Live USITC HTS REST API + U.S. Federal Register JSON API (public, no key) | **$0.00** |
| Deterministic Test Sidecar | `python:3.12.9-slim-bookworm` (`proj10-mock-trade:8110`, stdlib only) | **$0.00** |
| **Total** | **100% Open-Source & Deterministic (Zero LLMs, Zero Paid SaaS)** | **$0.00/month** |

---

## 5. 5-Minute Localhost Quickstart

1. **Ensure Stage 0 shared infrastructure is healthy** (network `n8n_shared_infra` running Postgres, Redis, MinIO `tariff-briefs`, Gotenberg, Mailpit, n8n on `localhost:5678`).
2. **Start Project 10 mock trade sidecar** (used only for deterministic Section 232 & HTTP 403 chaos scenarios):
   ```bash
   docker compose up -d --build
   ```
3. **Apply schema & seed realistic 10-digit HTS test data:**
   ```bash
   docker exec -i shared-postgres psql -U n8n_admin -d n8n_portfolio < sql/schema.sql
   docker exec -i shared-postgres psql -U n8n_admin -d n8n_portfolio < sql/seed_test_data.sql
   ```
4. **Import & publish the 4 workflows in `workflows/`** in dependency order (`03` -> `01` -> `02` -> `00`) and bind shared Postgres, Redis, MinIO S3, and Mailpit SMTP credentials.
5. **Run the full live end-to-end test suite:**
   ```bash
   python tests/run_tests.py
   ```
6. **Trigger a live tariff poll manually:**
   ```bash
   curl -X POST http://localhost:5678/webhook/p10/poll \
     -H "Content-Type: application/json" \
     -d '{"source_mode":"live","hts_keyword":"7318.15.20"}'
   ```

---

## 6. Verified End-to-End Test Matrix

Full live execution IDs, HTTP status codes, MinIO object keys, Mailpit PDF attachment sizes, and PostgreSQL state tables are recorded in [**`tests/TEST_REPORT.md`**](tests/TEST_REPORT.md).

| ID | Scenario | Expected Verification |
| :--- | :--- | :--- |
| **S1** | Live Federal Register JSON API + Live USITC HTS REST API (`source_mode: "live"`) | HTTP `200`, real `usitc_live` snapshots in `hts_rate_snapshots` & real `federal_register_live` rows in `fedreg_notices` |
| **S2** | Simulated Section 232 Notice (`7318.15.2030` & `8481.80`, `+25.00%`) | Exact `$48,250.50` -> `$12,062.63` and `$22,200.00` -> `$5,550.00` in Postgres `NUMERIC(12,2)`; untouched `8504.40.9550` has 0 false positives; urgent alerts posted to `/webhook/p10` |
| **S3** | HITL `POST /webhook/p10/verify` (`confirm_applicable`) | Landed-cost CSV archived in MinIO `tariff-briefs/exports/...`, Sub-WF 3 Gotenberg PDF archived in `tariff-briefs/briefs/...`, Mailpit email delivered to `buyer-metals@local.test` with PDF attachment |
| **S4** | HITL `POST /webhook/p10/verify` (`chapter99_exclusion`, `9903.88.69`) | `dollar_variance = 0.00`, `rate_delta_pct = 0.00`, `status = 'excluded_ch99'`, original `$5,550.00` preserved in `metadata` JSONB |
| **S5** | Simulated Federal Register HTTP `403` (`force_403`) | Clean HTTP `502`, live Sub-WF 3 `Error Trigger` logs `upstream_error_log` (`backoff_seconds >= 60`), increments Redis `p10:backoff:federal_register`, and leaves `hts_rate_snapshots` 100% uncorrupted |
| **S6** | Validation (`400`), Duplicate Poll Idempotency & DDL Audit | Missing Chapter 99 code rejected with HTTP `400`; duplicate poll returns `deduplicated: true`; 0 floating-point columns in `proj10_tariff` |

---

## 7. Security & Future-Proofing Checklist

- [x] **Zero Floating-Point Money:** All currency columns strictly `NUMERIC(12,2)` and duty rate percentages strictly `NUMERIC(6,2)` (verified by `information_schema.columns` audit).
- [x] **100% Parameterized SQL:** Every Postgres query uses `$1, $2...` bindings via `queryReplacement` — zero string-interpolated SQL.
- [x] **Zero Hardcoded Secrets:** All credentials bound via n8n's encrypted credential store (`postgres`, `redis`, `s3`, `smtp`); endpoints configurable via `$env.*`; `.env` and `.shared.env` gitignored.
- [x] **Pinned Docker Image Tags:** Zero `:latest` tags across `docker-compose.yml` and `mock-trade/Dockerfile` (`python:3.12.9-slim-bookworm`).
- [x] **Idempotent Ingestion & Deduplication:** `UNIQUE (hts_code, hts_revision)` on `hts_rate_snapshots`, `UNIQUE (document_number)` on `fedreg_notices`, and `UNIQUE (event_code)` on `exposure_events`.
- [x] **Snapshot Integrity Under Upstream Outages:** Upstream `403`/`5xx` failures short-circuit before any database write and fire the dedicated Sub-WF 3 `Error Trigger` with Redis exponential backoff.
- [x] **Binary Preservation Across S3 Uploads:** Gotenberg PDF binary is re-merged via `Merge (combineByPosition)` after MinIO archival so Mailpit SMTP always delivers a valid PDF attachment.
