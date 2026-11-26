<div align="center">

# n8n Import Tariff Change Tracker

**Free supply-chain workflow polling live USITC HTS and U.S. Federal Register APIs to calculate exact landed-cost tariff impact across your SKU BOM and open purchase orders.**

[![n8n](https://img.shields.io/badge/n8n-2.49.6-EA4B71?style=for-the-badge&logo=n8n&logoColor=white)](https://n8n.io/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16.8-4169E1?style=for-the-badge&logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![Gotenberg](https://img.shields.io/badge/Gotenberg-8.17.3-0EA5E9?style=for-the-badge)](https://gotenberg.dev/)
[![MinIO](https://img.shields.io/badge/MinIO-Briefs-C72E49?style=for-the-badge&logo=minio&logoColor=white)](https://min.io/)
[![Self-Hosted](https://img.shields.io/badge/$0%2Fmo-Self--Hosted-16A34A?style=for-the-badge)](docker-compose.yml)
[![MIT License](https://img.shields.io/badge/License-MIT-0F172A?style=for-the-badge)](LICENSE)

</div>

## The Problem It Solves

When a new Section 232 or Section 301 proclamation drops in the Federal Register, procurement teams scramble to cross-reference 6-, 8-, and 10-digit HTS codes against spreadsheets of open purchase orders before containers hit port. Supply-chain managers trade manual workarounds for this exact scramble in [r/supplychain: Expanded 232 tariffs notice](https://www.reddit.com/r/supplychain/comments/1mtwlxt/expanded_232_tariffs_notice/) and [r/supplychain: Another tariff post](https://www.reddit.com/r/supplychain/comments/1kvc95f/another_tariff_post/).

This n8n workflow polls the official U.S. Federal Register JSON API and USITC Harmonized Tariff Schedule REST API twice daily, extracts affected HTS headings and subheadings, calculates exact `NUMERIC(12,2)` dollar variance across your open POs in PostgreSQL, routes flagged exposures to your customs broker to confirm applicability or apply a Chapter 99 exclusion, and dispatches per-supplier PDF tariff briefs to buyers.

## How It Works

```mermaid
flowchart TD
    A["Twice-Daily Schedule or Manual Poll /webhook/p10/poll"] --> B["Query Live Federal Register API & USITC HTS REST API"]
    B -->|"HTTP 403 or 5xx"| C["Error Trigger Logs Backoff in Redis (Zero Snapshot Corruption)"]
    B -->|"New Notice or Rate Revision"| D["Extract 4/6/8/10-Digit HTS Codes and Match SKU BOM + Open POs"]
    D --> E["Compute Exact NUMERIC(12,2) Dollar Variance per PO"]
    E --> F["Log Flagged Exposure Events and Alert Customs Team"]
    F --> G{"Customs Broker Verification"}
    G -->|"Confirm Applicable"| H["Export Landed-Cost CSV + Render Gotenberg PDF Brief + Email Buyer"]
    G -->|"Chapter 99 Exclusion"| I["Zero Out Dollar Variance and Record Exclusion Audit Trail"]
```

- **Live official government APIs:** Polls the free U.S. Federal Register JSON API (`FEDREG_API_BASE`) and USITC HTS REST API (`USITC_HTS_API_BASE`) directly with zero paid trade-data subscriptions.
- **Prefix-aware BOM matching:** Matches 4-, 6-, 8-, and 10-digit HTS proclamations against your seeded SKU BOM and open POs, computing exact cent-accurate `NUMERIC(12,2)` duty deltas without floating-point errors.
- **Customs broker verification gate:** Lets brokers either confirm exposure (exporting a landed-cost CSV to MinIO and emailing a Gotenberg PDF supplier brief) or record a Chapter 99 exclusion heading (such as `9903.88.69`) that zeroes variance while preserving the original calculation for audit.
- **Safe upstream error handling:** HTTP 403/5xx blocks from upstream government APIs trigger exponential Redis backoff and log an audit entry without overwriting or corrupting existing rate snapshots.

## Zero-Cost Stack ($0/month)

| Component | Tool / Image | Role |
| :--- | :--- | :--- |
| Workflow Engine | `docker.n8n.io/n8nio/n8n:2.49.6` | Polls trade APIs, calculates PO variance, and dispatches briefs |
| Trade Exposure Ledger | `postgres:16.8-alpine` | Stores SKU BOM, open POs, rate snapshots, and exposure events |
| Backoff Cache | `redis:7.4.2-alpine` | Tracks upstream API error backoff attempts cleanly |
| Briefs & Exports | `gotenberg/gotenberg:8.17.3`, `coollabsio/minio`, `axllent/mailpit` | Generates supplier PDF briefs, archives CSV/PDFs, and emails buyers |
| Government APIs & Mock | Free USITC HTS + Federal Register APIs (`./mock-trade` for tests) | Live tariff intelligence with deterministic local test sidecar |

## Quickstart (5 Minutes on Localhost)

```bash
git clone https://github.com/ameer-agent-dev/n8n-import-tariff-change-tracker.git
cd n8n-import-tariff-change-tracker
cp .env.example .env
docker compose up -d --build
```

Open `http://localhost:5678`, create a Personal API Key (`Settings -> n8n API`), set `N8N_API_KEY` in `.env`, and import all four linked workflows:

```bash
python3 scripts/import_and_link.py
```

Bind your `Postgres`, `Redis`, `MinIO S3`, and `SMTP` credentials in n8n and run a live API poll via `POST http://localhost:5678/webhook/p10/poll` with `{"source_mode": "live", "hts_keyword": "7318.15.20"}`.

## Included Workflows & Client Deployment

| Workflow File | Display Name | Trigger | Purpose |
| :--- | :--- | :--- | :--- |
| [`00_parent_tariff_watch_orchestrator.json`](workflows/00_parent_tariff_watch_orchestrator.json) | `[Import Tariff Tracker] 1. Tariff & Federal Register Watch` | Schedule / `POST /webhook/p10/poll` | Polls Federal Register and USITC HTS APIs and deduplicates revisions |
| [`01_sub_hts_bom_matcher_and_diff.json`](workflows/01_sub_hts_bom_matcher_and_diff.json) | `[Import Tariff Tracker] 2. HTS BOM Matcher & PO Variance` | Sub-workflow | Extracts HTS codes and calculates exact `NUMERIC(12,2)` PO variance |
| [`02_sub_hitl_customs_verification.json`](workflows/02_sub_hitl_customs_verification.json) | `[Import Tariff Tracker] 3. Customs Verification & Exclusion Gate` | Sub-workflow / Webhook / Form | Handles broker confirmations, Chapter 99 exclusions, and CSV export |
| [`03_sub_briefing_generator_error_router.json`](workflows/03_sub_briefing_generator_error_router.json) | `[Import Tariff Tracker] 4. Tariff Brief PDF & Error Router` | Sub-workflow / Error Trigger | Renders supplier PDF briefs, emails buyers, and logs API backoff |

To deploy for an importer or manufacturer on a VPS or n8n Cloud, load your real SKU HTS codes and open POs into `proj10_tariff.sku_bom` and `proj10_tariff.open_purchase_orders`, configure your SMTP relay, and share the `/form/p10/verify-form` URL with your customs broker.

## Testing & License

End-to-end automated tests live in [`tests/run_tests.py`](tests/run_tests.py), with verified live-API and mock-proclamation results in [`tests/TEST_REPORT.md`](tests/TEST_REPORT.md). Released under the [MIT License](LICENSE).
