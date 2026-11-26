-- Project 10: Automated HTS Code Tariff-Change & Federal Register Trade Notice Exposure Ledger
-- Isolated PostgreSQL Schema: proj10_tariff
-- Idempotent DDL — strict NUMERIC(12,2) for monetary columns and NUMERIC(6,2) for duty percentages.

CREATE SCHEMA IF NOT EXISTS proj10_tariff;

-- 1. Active SKU Bill of Materials with 10-digit USITC HTS codes
CREATE TABLE IF NOT EXISTS proj10_tariff.sku_bom (
    id                      BIGSERIAL PRIMARY KEY,
    sku                     TEXT NOT NULL UNIQUE,
    product_name            TEXT NOT NULL,
    hts_code                TEXT NOT NULL,
    hts_digits              TEXT NOT NULL,
    country_of_origin       TEXT NOT NULL DEFAULT 'CN',
    supplier_code           TEXT NOT NULL,
    supplier_name           TEXT NOT NULL,
    buyer_email             TEXT NOT NULL,
    unit_cost               NUMERIC(12,2) NOT NULL CHECK (unit_cost >= 0.00),
    baseline_duty_rate_pct  NUMERIC(6,2) NOT NULL DEFAULT 0.00 CHECK (baseline_duty_rate_pct >= 0.00),
    active                  BOOLEAN NOT NULL DEFAULT TRUE,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_proj10_sku_bom_hts_digits
    ON proj10_tariff.sku_bom (hts_digits);

CREATE INDEX IF NOT EXISTS idx_proj10_sku_bom_supplier
    ON proj10_tariff.sku_bom (supplier_code);

-- 2. Open Purchase Orders subject to landed-cost tariff exposure
CREATE TABLE IF NOT EXISTS proj10_tariff.open_pos (
    id              BIGSERIAL PRIMARY KEY,
    po_number       TEXT NOT NULL UNIQUE,
    sku             TEXT NOT NULL REFERENCES proj10_tariff.sku_bom(sku) ON UPDATE CASCADE,
    supplier_code   TEXT NOT NULL,
    supplier_name   TEXT NOT NULL,
    buyer_email     TEXT NOT NULL,
    qty_open        INTEGER NOT NULL CHECK (qty_open >= 0),
    unit_cost       NUMERIC(12,2) NOT NULL CHECK (unit_cost >= 0.00),
    po_value        NUMERIC(12,2) NOT NULL CHECK (po_value >= 0.00),
    incoterm        TEXT NOT NULL DEFAULT 'FOB',
    eta_date        DATE NOT NULL,
    status          TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'received', 'cancelled')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_proj10_open_pos_sku_status
    ON proj10_tariff.open_pos (sku, status);

-- 3. Immutable point-in-time USITC HTS duty rate snapshots (idempotent by hts_code + hts_revision)
CREATE TABLE IF NOT EXISTS proj10_tariff.hts_rate_snapshots (
    id                  BIGSERIAL PRIMARY KEY,
    hts_code            TEXT NOT NULL,
    hts_digits          TEXT NOT NULL,
    hts_revision        TEXT NOT NULL,
    source_api          TEXT NOT NULL DEFAULT 'usitc_live',
    description         TEXT NOT NULL DEFAULT '',
    general_rate_text   TEXT NOT NULL DEFAULT '',
    duty_rate_pct       NUMERIC(6,2) NOT NULL DEFAULT 0.00,
    special_rate_text   TEXT NOT NULL DEFAULT '',
    column2_rate_text   TEXT NOT NULL DEFAULT '',
    raw_payload         JSONB NOT NULL DEFAULT '{}'::jsonb,
    captured_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_proj10_hts_snapshot UNIQUE (hts_code, hts_revision)
);

CREATE INDEX IF NOT EXISTS idx_proj10_hts_snapshots_digits_captured
    ON proj10_tariff.hts_rate_snapshots (hts_digits, captured_at DESC);

-- 4. Deduplicated Federal Register trade notices (USTR, CBP, ITA, Presidential Proclamations)
CREATE TABLE IF NOT EXISTS proj10_tariff.fedreg_notices (
    id                      BIGSERIAL PRIMARY KEY,
    document_number         TEXT NOT NULL UNIQUE,
    title                   TEXT NOT NULL,
    notice_type             TEXT NOT NULL DEFAULT 'Notice',
    agencies                JSONB NOT NULL DEFAULT '[]'::jsonb,
    publication_date        DATE,
    effective_date          DATE,
    abstract                TEXT NOT NULL DEFAULT '',
    body_excerpt            TEXT NOT NULL DEFAULT '',
    extracted_hts_codes     JSONB NOT NULL DEFAULT '[]'::jsonb,
    additional_duty_pct     NUMERIC(6,2) NOT NULL DEFAULT 0.00,
    source_api              TEXT NOT NULL DEFAULT 'federal_register_live',
    source_url              TEXT NOT NULL DEFAULT '',
    raw_payload             JSONB NOT NULL DEFAULT '{}'::jsonb,
    processed               BOOLEAN NOT NULL DEFAULT FALSE,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_proj10_fedreg_notices_pubdate
    ON proj10_tariff.fedreg_notices (publication_date DESC);

-- 5. Tariff Exposure Ledger & HITL Customs Verification State Machine
CREATE TABLE IF NOT EXISTS proj10_tariff.exposure_events (
    id                      BIGSERIAL PRIMARY KEY,
    event_code              TEXT NOT NULL UNIQUE,
    document_number         TEXT NOT NULL,
    notice_title            TEXT NOT NULL DEFAULT '',
    effective_date          DATE,
    po_number               TEXT NOT NULL,
    sku                     TEXT NOT NULL,
    hts_code                TEXT NOT NULL,
    matched_hts_prefix      TEXT NOT NULL DEFAULT '',
    supplier_code           TEXT NOT NULL,
    supplier_name           TEXT NOT NULL,
    buyer_email             TEXT NOT NULL,
    po_value                NUMERIC(12,2) NOT NULL,
    baseline_duty_rate_pct  NUMERIC(6,2) NOT NULL,
    new_duty_rate_pct       NUMERIC(6,2) NOT NULL,
    rate_delta_pct          NUMERIC(6,2) NOT NULL,
    baseline_duty_usd       NUMERIC(12,2) NOT NULL,
    new_duty_usd            NUMERIC(12,2) NOT NULL,
    dollar_variance         NUMERIC(12,2) NOT NULL,
    status                  TEXT NOT NULL DEFAULT 'awaiting_verification'
        CHECK (status IN ('awaiting_verification', 'confirmed_applicable', 'excluded_ch99', 'brief_dispatched')),
    chapter99_code          TEXT,
    verified_by             TEXT,
    verification_notes      TEXT,
    verified_at             TIMESTAMPTZ,
    csv_minio_key           TEXT,
    brief_pdf_minio_key     TEXT,
    buyer_email_sent        BOOLEAN NOT NULL DEFAULT FALSE,
    metadata                JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_proj10_exposure_events_status
    ON proj10_tariff.exposure_events (status, supplier_code);

CREATE INDEX IF NOT EXISTS idx_proj10_exposure_events_doc
    ON proj10_tariff.exposure_events (document_number);

-- 6. Upstream API Error & Exponential Backoff Audit Log (Error Trigger target; protects snapshots)
CREATE TABLE IF NOT EXISTS proj10_tariff.upstream_error_log (
    id                      BIGSERIAL PRIMARY KEY,
    error_code              TEXT NOT NULL UNIQUE,
    source_api              TEXT NOT NULL,
    http_status             INTEGER,
    backoff_seconds         INTEGER NOT NULL DEFAULT 60,
    retry_attempt           INTEGER NOT NULL DEFAULT 1,
    failed_workflow_name    TEXT NOT NULL DEFAULT '',
    failed_execution_id     TEXT NOT NULL DEFAULT '',
    failed_node             TEXT NOT NULL DEFAULT '',
    error_message           TEXT NOT NULL,
    metadata                JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_proj10_upstream_error_created
    ON proj10_tariff.upstream_error_log (created_at DESC);
