# Test Report: n8n-import-tariff-change-tracker: Automated HTS Code Tariff-Change & Federal Register Trade Notice Exposure Ledger

- **Run Timestamp:** `2026-11-26 16:29:59 UTC`
- **Result:** **6/6 PASSED**
- **Target n8n Instance:** `http://localhost:5678` (PostgreSQL schema `proj10_tariff`, MinIO bucket `tariff-briefs`)
- **Stack Cost:** `$0/month` (100% open-source self-hosted stack + free live USITC HTS & Federal Register APIs; zero LLMs)

## End-to-End Scenario Results

| ID | Scenario | Status | HTTP | Real n8n Execution IDs | Verified Proof |
| :--- | :--- | :---: | :---: | :--- | :--- |
| **S1** | Live Federal Register JSON API + Live USITC HTS REST API Snapshot | **PASS** | `200` | `1636`, `1637` | Live Federal Register API (HTTP 200) persisted 5 real notices (e.g. `2026-24107`); Live USITC HTS REST API (HTTP 200) persisted 12 real snapshots (e.g. `7318.15.20` = `Free`). |
| **S2** | Section 232 Notice Exact NUMERIC(12,2) PO Variance ($48,250.50 -> $12,062.63) | **PASS** | `200` | `1638`, `1639`, `1640` | PO-2026-1001 (`7318.15.2030`, `$48,250.50` x `+25.00%`) = exact `$12,062.63` variance; PO-2026-1002 (`8481.80.9050` matched via 6-digit `8481.80`, `$22,200.00` x `+25.00%`) = exact `$5,550.00` variance; untouched PO-2026-1003 (`8504.40.9550`) cleanly excluded; urgent alerts verified on `/webhook/p10`. |
| **S3** | HITL Confirm Applicability -> MinIO CSV + Gotenberg PDF Brief + Mailpit Email | **PASS** | `200` | `1641`, `1642` | Confirmed PO-2026-1001 (`+$12,062.63`); CSV archived at `tariff-briefs/exports/landed_cost_EXP-2026-SEC232-9001-PO-2026-1001-SKU-BOLT-M12.csv`; Gotenberg PDF (`135872` bytes) archived at `tariff-briefs/briefs/SUP-APEX-METALS/tariff_brief_SUP-APEX-METALS_2026-SEC232-9001_ev1.pdf`; Mailpit delivered email to `buyer-metals@local.test` with PDF attachment `tariff_brief_SUP-APEX-METALS_2026-SEC232-9001_ev1.pdf` (135872 bytes). |
| **S4** | HITL Chapter 99 Exclusion Override (9903.88.69 Zeroes Exposure Cleanly) | **PASS** | `200` | `1643` | PO-2026-1002 (`8481.80.9050`) excluded under Chapter 99 heading `9903.88.69`; Postgres `status = 'excluded_ch99'`, `dollar_variance = 0.00`, `rate_delta_pct = 0.00`, and `metadata.original_dollar_variance = '5550.00'` preserved for audit. |
| **S5** | Simulated Federal Register HTTP 403 -> Error Trigger Backoff & Snapshot Protection | **PASS** | `502` | `1644`, `1645` | Simulated HTTP 403 returned clean HTTP 502 and fired live Sub-WF 3 Error Trigger (error_code=`ERR-P10-403-1644-1645`, backoff=`60s`, Redis `p10:backoff:federal_register`=`1`); `hts_rate_snapshots` unchanged (17 rows, sha256 `ad6a2e56a7844dfd`). |
| **S6** | Validation (HTTP 400), Duplicate Poll Idempotency & NUMERIC(12,2) Schema Audit | **PASS** | `400` | `1647` | Malformed exclusion payload rejected with HTTP 400 (`validation_error`); duplicate mock poll deduplicated cleanly (`snapshots_inserted=0`, `notices_inserted=0`); PostgreSQL DDL audit confirmed 0 floating-point columns (100% `NUMERIC(12,2)` / `NUMERIC(6,2)`). |

## Final PostgreSQL State (`proj10_tariff.exposure_events`)

| ID | PO Number | SKU | HTS Code | PO Value | Base % | New % | Dollar Variance | Status | Ch. 99 | Buyer Emailed |
| :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: | :--- | :--- | :---: |
| `1` | `PO-2026-1001` | `SKU-BOLT-M12` | `7318.15.2030` | `$48250.50` | `0.00%` | `25.00%` | `$12062.63` | `brief_dispatched` | `-` | `True` |
| `2` | `PO-2026-1002` | `SKU-VALVE-316` | `8481.80.9050` | `$22200.00` | `2.00%` | `2.00%` | `$0.00` | `excluded_ch99` | `9903.88.69` | `False` |

## Upstream Error Trigger Audit (`proj10_tariff.upstream_error_log`)

| ID | Error Code | Source API | HTTP Status | Backoff (s) | Attempt | Failed Exec ID |
| :--- | :--- | :--- | :---: | ---: | ---: | :--- |
| `1` | `ERR-P10-403-1644-1645` | `federal_register` | `403` | `60` | `1` | `1644` |
