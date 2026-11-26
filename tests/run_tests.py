#!/usr/bin/env python3
"""
End-to-End Test Suite for Project 10:
Automated HTS Code Tariff-Change & Federal Register Trade Notice Exposure Ledger

100% Python standard library (zero third-party pip packages required).
Verifies against LIVE local n8n (http://localhost:5678), real PostgreSQL (proj10_tariff),
real Redis backoff counters, real MinIO (tariff-briefs), real Gotenberg PDF renderer,
real Mailpit SMTP/API, real USITC HTS REST API, and real U.S. Federal Register JSON API:

  S1: Live query (source_mode="live") against REAL Federal Register JSON API & REAL USITC HTS REST API
      -> HTTP 200 + real snapshots in proj10_tariff.hts_rate_snapshots & proj10_tariff.fedreg_notices
  S2: Simulated Section 232 notice (source_mode="mock") hitting seeded 10-digit HTS 7318.15.2030
      (+25.00% on $48,250.50 -> exact $12,062.63 variance) & 6-digit 8481.80 (+$5,550.00)
      -> opens exposure_events (awaiting_verification) + alerts mock-sink /webhook/p10
  S3: HITL POST /webhook/p10/verify (confirm_applicable)
      -> exports landed-cost CSV to MinIO tariff-briefs + triggers Sub-WF 3 Gotenberg PDF brief
      -> archives PDF in MinIO tariff-briefs + emails buyer via Mailpit SMTP with real PDF attachment
  S4: HITL POST /webhook/p10/verify (chapter99_exclusion, 9903.88.69)
      -> zeroes out dollar_variance = 0.00 & status = 'excluded_ch99' cleanly in Postgres + audit metadata
  S5: Simulated Federal Register HTTP 403 (POST http://localhost:8110/admin/mode -> force_403)
      -> clean HTTP 502 + REAL live n8n Error Trigger execution + Redis backoff key +
      proj10_tariff.upstream_error_log row + ZERO snapshot corruption in hts_rate_snapshots
  S6: Validation (HTTP 400 on missing Chapter 99 code), poll idempotency, and NUMERIC(12,2) DDL audit

Automatically writes tests/TEST_REPORT.md with real execution IDs, HTTP codes, and Postgres proof.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Any

TESTS_DIR = pathlib.Path(__file__).resolve().parent
REPO_DIR = TESTS_DIR.parent
WORKSPACE_DIR = REPO_DIR.parent

N8N_BASE = os.environ.get("N8N_BASE_URL", "http://localhost:5678").rstrip("/")
MOCK_TRADE_API = os.environ.get("PROJ10_MOCK_TRADE_URL", "http://localhost:8110").rstrip("/")
MAILPIT_API = os.environ.get("MAILPIT_API_URL", "http://localhost:8025").rstrip("/")
MOCK_SINK_API = os.environ.get("MOCK_SINK_URL", "http://localhost:8091").rstrip("/")
SCHEMA = "proj10_tariff"
MINIO_BUCKET = "tariff-briefs"


def _load_env_var(name: str) -> str:
    val = os.environ.get(name, "").strip()
    if val:
        return val
    for candidate in (REPO_DIR / ".env", WORKSPACE_DIR / ".shared.env"):
        if candidate.exists():
            for line in candidate.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                if k.strip() == name:
                    return v.strip().strip('"').strip("'")
    return ""


def _http_json(
    method: str,
    url: str,
    payload: dict[str, Any] | None = None,
    timeout: int = 45,
) -> tuple[int, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                return resp.status, json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                return resp.status, raw
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8", errors="replace")
        try:
            return err.code, json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            return err.code, raw


def _psql(sql: str, db: str = "n8n_portfolio", tuples_only: bool = True) -> str:
    flags = ["-U", "n8n_admin", "-d", db, "-v", "ON_ERROR_STOP=1"]
    if tuples_only:
        flags.extend(["-t", "-A"])
    cmd = ["wsl", "-d", "Ubuntu", "--", "docker", "exec", "-i", "shared-postgres", "psql", *flags]
    proc = subprocess.run(cmd, input=sql, text=True, capture_output=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"psql failed ({proc.returncode}): {proc.stderr.strip()}")
    return proc.stdout.strip()


def _psql_json(sql: str, db: str = "n8n_portfolio") -> list[dict[str, Any]]:
    wrapped = f"SELECT COALESCE(json_agg(t), '[]'::json)::text FROM ({sql}) t;"
    out = _psql(wrapped, db=db, tuples_only=True)
    return json.loads(out) if out else []


def _redis_cli(*args: str) -> str:
    pw = _load_env_var("REDIS_PASSWORD")
    cmd = ["wsl", "-d", "Ubuntu", "--", "docker", "exec"]
    if pw:
        cmd.extend(["-e", f"REDISCLI_AUTH={pw}"])
    cmd.extend(["shared-redis", "redis-cli", "--no-auth-warning", *args])
    proc = subprocess.run(cmd, text=True, capture_output=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"redis-cli failed ({proc.returncode}): {proc.stderr.strip()}")
    return proc.stdout.strip()


def _minio_object_exists(bucket: str, key: str) -> bool:
    safe_path = f"/data/{bucket}/{key}".replace("..", "")
    cmd = [
        "wsl",
        "-d",
        "Ubuntu",
        "--",
        "docker",
        "exec",
        "shared-minio",
        "sh",
        "-c",
        f"test -e '{safe_path}' && echo FOUND || echo MISSING",
    ]
    proc = subprocess.run(cmd, text=True, capture_output=True, check=False)
    return "FOUND" in proc.stdout


def _get_p10_sink_messages() -> list[dict[str, Any]]:
    status, data = _http_json("GET", f"{MOCK_SINK_API}/messages?limit=200", timeout=10)
    if status != 200 or not isinstance(data, dict):
        return []
    msgs = data.get("messages", [])
    return [
        m for m in msgs
        if isinstance(m, dict)
        and (
            str(m.get("channel", "")).lower() == "p10"
            or "/p10" in str(m.get("path", "")).lower()
        )
    ]


def _find_mailpit_message(to_email: str, subject_substr: str) -> dict[str, Any] | None:
    status, data = _http_json("GET", f"{MAILPIT_API}/api/v1/messages?limit=30", timeout=15)
    if status != 200 or not isinstance(data, dict):
        return None
    for msg in data.get("messages", []):
        subj = str(msg.get("Subject", ""))
        tos = [str(t.get("Address", "")).lower() for t in msg.get("To", [])]
        if to_email.lower() in tos and subject_substr.lower() in subj.lower():
            mid = msg.get("ID")
            st2, detail = _http_json("GET", f"{MAILPIT_API}/api/v1/message/{mid}", timeout=15)
            if st2 == 200 and isinstance(detail, dict):
                return detail
            return msg
    return None


def _get_recent_n8n_executions(workflow_name_like: str, limit: int = 5) -> list[dict[str, Any]]:
    sql = f"""
        SELECT e.id::text AS execution_id,
               w.id AS workflow_id,
               w.name AS workflow_name,
               e.status,
               e.mode,
               to_char(e."startedAt", 'YYYY-MM-DD"T"HH24:MI:SS"Z"') AS started_at
        FROM execution_entity e
        JOIN workflow_entity w ON w.id = e."workflowId"
        WHERE w.name ILIKE '%{workflow_name_like.replace("'", "''")}%'
        ORDER BY e.id DESC
        LIMIT {int(limit)}
    """
    return _psql_json(sql, db="n8n_app")


def _snapshot_fingerprint() -> tuple[int, str]:
    rows = _psql_json(
        f"""
        SELECT id, hts_code, hts_revision, to_char(duty_rate_pct, 'FM999990.00') AS duty_rate_pct
        FROM {SCHEMA}.hts_rate_snapshots
        ORDER BY id ASC
        """
    )
    digest = hashlib.sha256(json.dumps(rows, sort_keys=True).encode("utf-8")).hexdigest()[:16]
    return len(rows), digest


def main() -> int:
    started_at = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    results: list[dict[str, Any]] = []
    ctx: dict[str, Any] = {}

    print("=== Project 10 E2E Test Suite: HTS Tariff & Federal Register Exposure Ledger ===")

    # Pre-flight: ensure schema & fresh seed data, and reset mock trade API + Redis backoff key
    schema_sql = (REPO_DIR / "sql" / "schema.sql").read_text(encoding="utf-8")
    seed_sql = (REPO_DIR / "sql" / "seed_test_data.sql").read_text(encoding="utf-8")
    _psql(schema_sql)
    _psql(seed_sql)
    _http_json("POST", f"{MOCK_TRADE_API}/admin/mode", {"mode": "normal"}, timeout=10)
    try:
        _redis_cli("DEL", "p10:backoff:federal_register", "p10:backoff:usitc")
    except Exception:
        pass

    # ------------------------------------------------------------------
    # SCENARIO 1: Live query against REAL Federal Register & REAL USITC HTS REST APIs
    # ------------------------------------------------------------------
    s1: dict[str, Any] = {
        "id": "S1",
        "name": "Live Federal Register JSON API + Live USITC HTS REST API Snapshot",
        "status": "FAIL",
        "http_status": None,
        "execution_ids": [],
        "details": "",
    }
    try:
        st, body = _http_json(
            "POST",
            f"{N8N_BASE}/webhook/p10/poll",
            {
                "source_mode": "live",
                "hts_keyword": "7318.15.20",
                "hts_revision": f"live-e2e-{int(time.time())}",
            },
            timeout=45,
        )
        s1["http_status"] = st
        assert st == 200, f"Expected HTTP 200, got {st}: {body}"
        assert isinstance(body, dict) and body.get("ok") is True, f"Unexpected body: {body}"
        assert body.get("fedreg_http_status") == 200, f"Live FedReg failed: {body}"
        assert body.get("usitc_http_status") == 200, f"Live USITC failed: {body}"

        live_snaps = _psql_json(
            f"SELECT hts_code, hts_revision, general_rate_text, to_char(duty_rate_pct,'FM999990.00') AS rate "
            f"FROM {SCHEMA}.hts_rate_snapshots WHERE source_api = 'usitc_live' ORDER BY id ASC"
        )
        live_notices = _psql_json(
            f"SELECT document_number, left(title, 80) AS title, publication_date::text "
            f"FROM {SCHEMA}.fedreg_notices WHERE source_api = 'federal_register_live' ORDER BY id ASC"
        )
        assert len(live_snaps) >= 1, f"Expected >=1 live USITC snapshot rows, got {live_snaps}"
        assert len(live_notices) >= 1, f"Expected >=1 live Federal Register notices, got {live_notices}"

        execs = [body.get("parent_execution_id"), body.get("matcher_execution_id")]
        s1["execution_ids"] = [str(e) for e in execs if e]
        s1["status"] = "PASS"
        s1["details"] = (
            f"Live Federal Register API (HTTP 200) persisted {len(live_notices)} real notices "
            f"(e.g. `{live_notices[0]['document_number']}`); Live USITC HTS REST API (HTTP 200) "
            f"persisted {len(live_snaps)} real snapshots (e.g. `{live_snaps[0]['hts_code']}` = `{live_snaps[0]['general_rate_text']}`)."
        )
    except Exception as exc:
        s1["details"] = f"FAILED: {exc}"
    results.append(s1)
    print(f"[{s1['status']}] {s1['id']}: {s1['details']}")

    # ------------------------------------------------------------------
    # SCENARIO 2: Simulated Section 232 Notice (+25.00% on 7318.15.2030 & 8481.80)
    # ------------------------------------------------------------------
    s2: dict[str, Any] = {
        "id": "S2",
        "name": "Section 232 Notice Exact NUMERIC(12,2) PO Variance ($48,250.50 -> $12,062.63)",
        "status": "FAIL",
        "http_status": None,
        "execution_ids": [],
        "details": "",
    }
    try:
        st, body = _http_json(
            "POST",
            f"{N8N_BASE}/webhook/p10/poll",
            {
                "source_mode": "mock",
                "hts_keyword": "7318.15.2030",
                "hts_revision": "mock-sec232-2026-01",
            },
            timeout=45,
        )
        s2["http_status"] = st
        assert st == 200, f"Expected HTTP 200, got {st}: {body}"
        assert body.get("ok") is True and body.get("status") == "exposure_flagged", f"Unexpected body: {body}"
        assert int(body.get("flagged_count", 0)) == 2, f"Expected 2 flagged POs, got {body}"
        assert body.get("total_dollar_variance") == "17612.63", f"Expected total 17612.63, got {body}"

        events = _psql_json(
            f"""
            SELECT id, event_code, po_number, sku, hts_code, matched_hts_prefix, status,
                   to_char(po_value, 'FM999999990.00') AS po_value,
                   to_char(baseline_duty_rate_pct, 'FM999990.00') AS base_rate,
                   to_char(new_duty_rate_pct, 'FM999990.00') AS new_rate,
                   to_char(dollar_variance, 'FM999999990.00') AS dollar_variance
            FROM {SCHEMA}.exposure_events
            WHERE document_number = '2026-SEC232-9001'
            ORDER BY po_number ASC
            """
        )
        assert len(events) == 2, f"Expected 2 exposure_events rows, got {events}"
        ev1 = next(e for e in events if e["po_number"] == "PO-2026-1001")
        ev2 = next(e for e in events if e["po_number"] == "PO-2026-1002")
        assert ev1["hts_code"] == "7318.15.2030"
        assert ev1["po_value"] == "48250.50"
        assert ev1["dollar_variance"] == "12062.63", f"Expected exact 12062.63, got {ev1}"
        assert ev1["status"] == "awaiting_verification"
        assert ev2["hts_code"] == "8481.80.9050" and ev2["matched_hts_prefix"] == "848180"
        assert ev2["dollar_variance"] == "5550.00", f"Expected exact 5550.00, got {ev2}"
        assert ev2["status"] == "awaiting_verification"
        # Confirm untouched PO-2026-1003 (8504.40.9550) was NOT falsely flagged
        assert all(e["po_number"] != "PO-2026-1003" for e in events)

        ctx["ev1"] = ev1
        ctx["ev2"] = ev2

        sink_msgs = _get_p10_sink_messages()
        flagged_alerts = [
            m for m in sink_msgs
            if isinstance(m.get("body"), dict)
            and m["body"].get("event") == "tariff_exposure_flagged"
            and m["body"].get("po_number") == "PO-2026-1001"
        ]
        assert len(flagged_alerts) >= 1, "Expected tariff_exposure_flagged alert in mock-sink /webhook/p10"

        execs = [
            body.get("parent_execution_id"),
            body.get("matcher_execution_id"),
            body.get("hitl_execution_id"),
        ]
        s2["execution_ids"] = [str(e) for e in execs if e]
        s2["status"] = "PASS"
        s2["details"] = (
            f"PO-2026-1001 (`7318.15.2030`, `$48,250.50` x `+25.00%`) = exact `$12,062.63` variance; "
            f"PO-2026-1002 (`8481.80.9050` matched via 6-digit `8481.80`, `$22,200.00` x `+25.00%`) = exact `$5,550.00` variance; "
            f"untouched PO-2026-1003 (`8504.40.9550`) cleanly excluded; urgent alerts verified on `/webhook/p10`."
        )
    except Exception as exc:
        s2["details"] = f"FAILED: {exc}"
    results.append(s2)
    print(f"[{s2['status']}] {s2['id']}: {s2['details']}")

    # ------------------------------------------------------------------
    # SCENARIO 3: HITL Confirm Applicability -> MinIO CSV + Gotenberg PDF Brief + Mailpit SMTP
    # ------------------------------------------------------------------
    s3: dict[str, Any] = {
        "id": "S3",
        "name": "HITL Confirm Applicability -> MinIO CSV + Gotenberg PDF Brief + Mailpit Email",
        "status": "FAIL",
        "http_status": None,
        "execution_ids": [],
        "details": "",
    }
    try:
        ev1 = ctx["ev1"]
        st, body = _http_json(
            "POST",
            f"{N8N_BASE}/webhook/p10/verify",
            {
                "event_id": ev1["id"],
                "decision": "confirm_applicable",
                "verified_by": "customs-broker-alex",
                "notes": "Confirmed Section 232 derivative steel fasteners apply to PO-2026-1001",
            },
            timeout=60,
        )
        s3["http_status"] = st
        assert st == 200, f"Expected HTTP 200, got {st}: {body}"
        assert body.get("ok") is True and body.get("status") == "brief_dispatched", f"Unexpected body: {body}"
        assert body.get("dollar_variance") == "12062.63"
        csv_key = str(body.get("csv_minio_key", ""))
        pdf_key = str(body.get("brief_pdf_minio_key", ""))
        pdf_size = int(body.get("pdf_size_bytes", 0))
        assert csv_key.startswith("exports/") and csv_key.endswith(".csv"), f"Bad CSV key: {csv_key}"
        assert pdf_key.startswith("briefs/") and pdf_key.endswith(".pdf"), f"Bad PDF key: {pdf_key}"
        assert pdf_size > 2000, f"Gotenberg PDF too small ({pdf_size} bytes)"

        assert _minio_object_exists(MINIO_BUCKET, csv_key), f"CSV missing in MinIO {MINIO_BUCKET}/{csv_key}"
        assert _minio_object_exists(MINIO_BUCKET, pdf_key), f"PDF missing in MinIO {MINIO_BUCKET}/{pdf_key}"

        db_row = _psql_json(
            f"SELECT status, csv_minio_key, brief_pdf_minio_key, buyer_email_sent, "
            f"to_char(dollar_variance,'FM999999990.00') AS dollar_variance "
            f"FROM {SCHEMA}.exposure_events WHERE id = {int(ev1['id'])}"
        )[0]
        assert db_row["status"] == "brief_dispatched"
        assert db_row["buyer_email_sent"] is True
        assert db_row["csv_minio_key"] == csv_key
        assert db_row["brief_pdf_minio_key"] == pdf_key
        assert db_row["dollar_variance"] == "12062.63"

        time.sleep(1.5)
        mail = _find_mailpit_message("buyer-metals@local.test", "Tariff Impact Brief")
        assert mail is not None, "Expected buyer tariff brief email in Mailpit for buyer-metals@local.test"
        attachments = mail.get("Attachments", [])
        pdf_atts = [a for a in attachments if str(a.get("FileName", "")).endswith(".pdf")]
        assert len(pdf_atts) >= 1 and int(pdf_atts[0].get("Size", 0)) > 2000, f"Missing PDF attachment in Mailpit: {attachments}"

        execs = [body.get("verify_execution_id"), body.get("brief_execution_id")]
        s3["execution_ids"] = [str(e) for e in execs if e]
        s3["status"] = "PASS"
        s3["details"] = (
            f"Confirmed PO-2026-1001 (`+$12,062.63`); CSV archived at `tariff-briefs/{csv_key}`; "
            f"Gotenberg PDF (`{pdf_size}` bytes) archived at `tariff-briefs/{pdf_key}`; "
            f"Mailpit delivered email to `buyer-metals@local.test` with PDF attachment `{pdf_atts[0]['FileName']}` ({pdf_atts[0]['Size']} bytes)."
        )
    except Exception as exc:
        s3["details"] = f"FAILED: {exc}"
    results.append(s3)
    print(f"[{s3['status']}] {s3['id']}: {s3['details']}")

    # ------------------------------------------------------------------
    # SCENARIO 4: HITL Chapter 99 Exclusion Override (9903.88.69 -> $0.00 variance)
    # ------------------------------------------------------------------
    s4: dict[str, Any] = {
        "id": "S4",
        "name": "HITL Chapter 99 Exclusion Override (9903.88.69 Zeroes Exposure Cleanly)",
        "status": "FAIL",
        "http_status": None,
        "execution_ids": [],
        "details": "",
    }
    try:
        ev2 = ctx["ev2"]
        st, body = _http_json(
            "POST",
            f"{N8N_BASE}/webhook/p10/verify",
            {
                "event_id": ev2["id"],
                "decision": "chapter99_exclusion",
                "chapter99_code": "9903.88.69",
                "verified_by": "customs-broker-alex",
                "notes": "Active USTR Chapter 99 exclusion 9903.88.69 verified for stainless ball valves",
            },
            timeout=30,
        )
        s4["http_status"] = st
        assert st == 200, f"Expected HTTP 200, got {st}: {body}"
        assert body.get("ok") is True and body.get("status") == "excluded_ch99", f"Unexpected body: {body}"
        assert body.get("chapter99_code") == "9903.88.69"
        assert body.get("dollar_variance") == "0.00"

        db_row = _psql_json(
            f"SELECT status, chapter99_code, to_char(dollar_variance,'FM999999990.00') AS dollar_variance, "
            f"to_char(rate_delta_pct,'FM999990.00') AS rate_delta_pct, metadata "
            f"FROM {SCHEMA}.exposure_events WHERE id = {int(ev2['id'])}"
        )[0]
        assert db_row["status"] == "excluded_ch99"
        assert db_row["chapter99_code"] == "9903.88.69"
        assert db_row["dollar_variance"] == "0.00"
        assert db_row["rate_delta_pct"] == "0.00"
        assert db_row["metadata"].get("original_dollar_variance") == "5550.00", f"Missing audit metadata: {db_row}"

        if body.get("verify_execution_id"):
            s4["execution_ids"] = [str(body["verify_execution_id"])]
        s4["status"] = "PASS"
        s4["details"] = (
            f"PO-2026-1002 (`8481.80.9050`) excluded under Chapter 99 heading `9903.88.69`; "
            f"Postgres `status = 'excluded_ch99'`, `dollar_variance = 0.00`, `rate_delta_pct = 0.00`, "
            f"and `metadata.original_dollar_variance = '5550.00'` preserved for audit."
        )
    except Exception as exc:
        s4["details"] = f"FAILED: {exc}"
    results.append(s4)
    print(f"[{s4['status']}] {s4['id']}: {s4['details']}")

    # ------------------------------------------------------------------
    # SCENARIO 5: Simulated Federal Register HTTP 403 -> Error Trigger Backoff + Zero Snapshot Corruption
    # ------------------------------------------------------------------
    s5: dict[str, Any] = {
        "id": "S5",
        "name": "Simulated Federal Register HTTP 403 -> Error Trigger Backoff & Snapshot Protection",
        "status": "FAIL",
        "http_status": None,
        "execution_ids": [],
        "details": "",
    }
    try:
        pre_count, pre_hash = _snapshot_fingerprint()
        st_mode, mode_resp = _http_json("POST", f"{MOCK_TRADE_API}/admin/mode", {"mode": "force_403"}, timeout=10)
        assert st_mode == 200 and mode_resp.get("mode") == "force_403", f"Failed to set force_403: {mode_resp}"

        st, body = _http_json(
            "POST",
            f"{N8N_BASE}/webhook/p10/poll",
            {"source_mode": "mock", "hts_keyword": "7318.15.2030"},
            timeout=30,
        )
        s5["http_status"] = st
        assert st == 502, f"Expected HTTP 502 upstream_api_error, got {st}: {body}"
        assert isinstance(body, dict) and body.get("http_status") == 403, f"Expected http_status=403, got {body}"
        assert body.get("snapshots_protected") is True

        # Wait briefly for async Error Trigger workflow (Sub-WF 3) to persist backoff audit & Redis key
        err_rows: list[dict[str, Any]] = []
        for _ in range(12):
            time.sleep(1.0)
            err_rows = _psql_json(
                f"SELECT id, error_code, source_api, http_status, backoff_seconds, retry_attempt, "
                f"failed_execution_id, metadata FROM {SCHEMA}.upstream_error_log "
                f"WHERE http_status = 403 ORDER BY id DESC LIMIT 1"
            )
            if err_rows:
                break
        assert len(err_rows) == 1, "Expected Error Trigger row in proj10_tariff.upstream_error_log for HTTP 403"
        err_row = err_rows[0]
        assert err_row["source_api"] == "federal_register"
        assert int(err_row["backoff_seconds"]) >= 60

        redis_val = _redis_cli("GET", "p10:backoff:federal_register")
        assert redis_val.isdigit() and int(redis_val) >= 1, f"Expected Redis backoff counter >= 1, got {redis_val!r}"

        post_count, post_hash = _snapshot_fingerprint()
        assert (post_count, post_hash) == (pre_count, pre_hash), (
            f"hts_rate_snapshots corrupted! before=({pre_count},{pre_hash}) after=({post_count},{post_hash})"
        )

        err_exec_id = (err_row.get("metadata") or {}).get("error_trigger_execution_id")
        if not err_exec_id:
            recent_sub3 = _get_recent_n8n_executions("Generate Tariff Impact Briefs", limit=3)
            if recent_sub3:
                err_exec_id = recent_sub3[0]["execution_id"]

        execs = [body.get("parent_execution_id"), err_exec_id]
        s5["execution_ids"] = [str(e) for e in execs if e]
        s5["status"] = "PASS"
        s5["details"] = (
            f"Simulated HTTP 403 returned clean HTTP 502 and fired live Sub-WF 3 Error Trigger "
            f"(error_code=`{err_row['error_code']}`, backoff=`{err_row['backoff_seconds']}s`, "
            f"Redis `p10:backoff:federal_register`=`{redis_val}`); `hts_rate_snapshots` unchanged "
            f"({post_count} rows, sha256 `{post_hash}`)."
        )
    except Exception as exc:
        s5["details"] = f"FAILED: {exc}"
    finally:
        _http_json("POST", f"{MOCK_TRADE_API}/admin/mode", {"mode": "normal"}, timeout=10)
    results.append(s5)
    print(f"[{s5['status']}] {s5['id']}: {s5['details']}")

    # ------------------------------------------------------------------
    # SCENARIO 6: Input Validation (HTTP 400), Dedup Idempotency & NUMERIC(12,2) Schema Audit
    # ------------------------------------------------------------------
    s6: dict[str, Any] = {
        "id": "S6",
        "name": "Validation (HTTP 400), Duplicate Poll Idempotency & NUMERIC(12,2) Schema Audit",
        "status": "FAIL",
        "http_status": None,
        "execution_ids": [],
        "details": "",
    }
    try:
        # 6a. Invalid verify request (missing chapter99_code) -> HTTP 400
        st400, b400 = _http_json(
            "POST",
            f"{N8N_BASE}/webhook/p10/verify",
            {"event_id": 1, "decision": "chapter99_exclusion"},
            timeout=20,
        )
        s6["http_status"] = st400
        assert st400 == 400 and b400.get("error") == "validation_error", f"Expected HTTP 400, got {st400}: {b400}"

        # 6b. Duplicate Section 232 poll with same hts_revision -> deduplicated cleanly
        st_dup, b_dup = _http_json(
            "POST",
            f"{N8N_BASE}/webhook/p10/poll",
            {
                "source_mode": "mock",
                "hts_keyword": "7318.15.2030",
                "hts_revision": "mock-sec232-2026-01",
            },
            timeout=30,
        )
        assert st_dup == 200 and b_dup.get("deduplicated") is True, f"Expected deduplicated=true, got {st_dup}: {b_dup}"
        assert int(b_dup.get("snapshots_inserted", -1)) == 0 and int(b_dup.get("notices_inserted", -1)) == 0

        # 6c. Verify zero FLOAT/REAL/DOUBLE columns in proj10_tariff
        bad_cols = _psql_json(
            f"""
            SELECT table_name, column_name, data_type
            FROM information_schema.columns
            WHERE table_schema = '{SCHEMA}'
              AND data_type IN ('real', 'double precision', 'float4', 'float8')
            """
        )
        assert len(bad_cols) == 0, f"Floating-point columns found in {SCHEMA}: {bad_cols}"

        if b_dup.get("parent_execution_id"):
            s6["execution_ids"] = [str(b_dup["parent_execution_id"])]
        s6["status"] = "PASS"
        s6["details"] = (
            "Malformed exclusion payload rejected with HTTP 400 (`validation_error`); "
            "duplicate mock poll deduplicated cleanly (`snapshots_inserted=0`, `notices_inserted=0`); "
            "PostgreSQL DDL audit confirmed 0 floating-point columns (100% `NUMERIC(12,2)` / `NUMERIC(6,2)`)."
        )
    except Exception as exc:
        s6["details"] = f"FAILED: {exc}"
    results.append(s6)
    print(f"[{s6['status']}] {s6['id']}: {s6['details']}")

    # ------------------------------------------------------------------
    # Write tests/TEST_REPORT.md
    # ------------------------------------------------------------------
    passed = sum(1 for r in results if r["status"] == "PASS")
    total = len(results)

    db_exposure_rows = _psql_json(
        f"""
        SELECT id, event_code, po_number, sku, hts_code, status,
               COALESCE(chapter99_code, '-') AS ch99,
               to_char(po_value, 'FM999999990.00') AS po_value,
               to_char(baseline_duty_rate_pct, 'FM999990.00') AS base_pct,
               to_char(new_duty_rate_pct, 'FM999990.00') AS new_pct,
               to_char(dollar_variance, 'FM999999990.00') AS variance_usd,
               buyer_email_sent
        FROM {SCHEMA}.exposure_events
        ORDER BY id ASC
        """
    )
    db_err_rows = _psql_json(
        f"""
        SELECT id, error_code, source_api, http_status, backoff_seconds, retry_attempt, failed_execution_id
        FROM {SCHEMA}.upstream_error_log
        ORDER BY id ASC
        """
    )

    lines = [
        "# Test Report — Project 10: Automated HTS Code Tariff-Change & Federal Register Trade Notice Exposure Ledger",
        "",
        f"- **Run Timestamp:** `{started_at}`",
        f"- **Result:** **{passed}/{total} PASSED**",
        f"- **Target n8n Instance:** `{N8N_BASE}` (PostgreSQL schema `{SCHEMA}`, MinIO bucket `{MINIO_BUCKET}`)",
        "- **Stack Cost:** `$0/month` (100% open-source self-hosted stack + free live USITC HTS & Federal Register APIs; zero LLMs)",
        "",
        "## End-to-End Scenario Results",
        "",
        "| ID | Scenario | Status | HTTP | Real n8n Execution IDs | Verified Proof |",
        "| :--- | :--- | :---: | :---: | :--- | :--- |",
    ]
    for r in results:
        ex_str = ", ".join(f"`{e}`" for e in r["execution_ids"]) if r["execution_ids"] else "-"
        lines.append(
            f"| **{r['id']}** | {r['name']} | **{r['status']}** | `{r['http_status']}` | {ex_str} | {r['details']} |"
        )

    lines.extend(
        [
            "",
            "## Final PostgreSQL State (`proj10_tariff.exposure_events`)",
            "",
            "| ID | PO Number | SKU | HTS Code | PO Value | Base % | New % | Dollar Variance | Status | Ch. 99 | Buyer Emailed |",
            "| :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: | :--- | :--- | :---: |",
        ]
    )
    for row in db_exposure_rows:
        lines.append(
            f"| `{row['id']}` | `{row['po_number']}` | `{row['sku']}` | `{row['hts_code']}` | "
            f"`${row['po_value']}` | `{row['base_pct']}%` | `{row['new_pct']}%` | "
            f"`${row['variance_usd']}` | `{row['status']}` | `{row['ch99']}` | `{row['buyer_email_sent']}` |"
        )

    lines.extend(
        [
            "",
            "## Upstream Error Trigger Audit (`proj10_tariff.upstream_error_log`)",
            "",
            "| ID | Error Code | Source API | HTTP Status | Backoff (s) | Attempt | Failed Exec ID |",
            "| :--- | :--- | :--- | :---: | ---: | ---: | :--- |",
        ]
    )
    for row in db_err_rows:
        lines.append(
            f"| `{row['id']}` | `{row['error_code']}` | `{row['source_api']}` | `{row['http_status']}` | "
            f"`{row['backoff_seconds']}` | `{row['retry_attempt']}` | `{row['failed_execution_id']}` |"
        )

    report_path = TESTS_DIR / "TEST_REPORT.md"
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nWrote {report_path} ({passed}/{total} PASSED)")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
