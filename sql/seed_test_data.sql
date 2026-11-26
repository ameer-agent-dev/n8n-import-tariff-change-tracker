-- Project 10: Idempotent Test Seed Data for proj10_tariff
-- Resets test tables cleanly and seeds real 10-digit USITC HTS SKUs, open POs across 2 suppliers,
-- and initial baseline USITC HTS duty rate snapshots.

TRUNCATE TABLE
    proj10_tariff.upstream_error_log,
    proj10_tariff.exposure_events,
    proj10_tariff.fedreg_notices,
    proj10_tariff.hts_rate_snapshots,
    proj10_tariff.open_pos,
    proj10_tariff.sku_bom
RESTART IDENTITY CASCADE;

-- 1. Seed SKU BOM with real 10-digit USITC HTS codes across 2 suppliers
INSERT INTO proj10_tariff.sku_bom (
    sku, product_name, hts_code, hts_digits, country_of_origin,
    supplier_code, supplier_name, buyer_email, unit_cost, baseline_duty_rate_pct, active
) VALUES
(
    'SKU-BOLT-M12',
    'Grade 8.8 Alloy Steel Hex Bolts M12 (Case of 1000)',
    '7318.15.2030',
    '7318152030',
    'CN',
    'SUP-APEX-METALS',
    'Apex Fasteners & Steel Co.',
    'buyer-metals@local.test',
    321.67,
    0.00,
    TRUE
),
(
    'SKU-VALVE-316',
    '316 Stainless Steel Industrial Ball Valve 2-Inch',
    '8481.80.9050',
    '8481809050',
    'TW',
    'SUP-APEX-METALS',
    'Apex Fasteners & Steel Co.',
    'buyer-metals@local.test',
    185.00,
    2.00,
    TRUE
),
(
    'SKU-CONV-48V',
    '48V Industrial DC-DC Power Converter Module',
    '8504.40.9550',
    '8504409550',
    'VN',
    'SUP-PACIFIC-ELEC',
    'Pacific Power Electronics Ltd.',
    'buyer-electronics@local.test',
    240.00,
    0.00,
    TRUE
)
ON CONFLICT (sku) DO UPDATE SET
    product_name = EXCLUDED.product_name,
    hts_code = EXCLUDED.hts_code,
    hts_digits = EXCLUDED.hts_digits,
    supplier_code = EXCLUDED.supplier_code,
    supplier_name = EXCLUDED.supplier_name,
    buyer_email = EXCLUDED.buyer_email,
    unit_cost = EXCLUDED.unit_cost,
    baseline_duty_rate_pct = EXCLUDED.baseline_duty_rate_pct,
    active = EXCLUDED.active,
    updated_at = NOW();

-- 2. Seed Open Purchase Orders (PO-2026-1001 = exact $48,250.50 -> +25.00% = exact $12,062.63 variance!)
INSERT INTO proj10_tariff.open_pos (
    po_number, sku, supplier_code, supplier_name, buyer_email,
    qty_open, unit_cost, po_value, incoterm, eta_date, status
) VALUES
(
    'PO-2026-1001',
    'SKU-BOLT-M12',
    'SUP-APEX-METALS',
    'Apex Fasteners & Steel Co.',
    'buyer-metals@local.test',
    150,
    321.67,
    48250.50,
    'FOB',
    DATE '2026-12-15',
    'open'
),
(
    'PO-2026-1002',
    'SKU-VALVE-316',
    'SUP-APEX-METALS',
    'Apex Fasteners & Steel Co.',
    'buyer-metals@local.test',
    120,
    185.00,
    22200.00,
    'FOB',
    DATE '2026-12-20',
    'open'
),
(
    'PO-2026-1003',
    'SKU-CONV-48V',
    'SUP-PACIFIC-ELEC',
    'Pacific Power Electronics Ltd.',
    'buyer-electronics@local.test',
    80,
    240.00,
    19200.00,
    'CIF',
    DATE '2026-12-28',
    'open'
)
ON CONFLICT (po_number) DO UPDATE SET
    qty_open = EXCLUDED.qty_open,
    unit_cost = EXCLUDED.unit_cost,
    po_value = EXCLUDED.po_value,
    eta_date = EXCLUDED.eta_date,
    status = EXCLUDED.status,
    updated_at = NOW();

-- 3. Seed Initial Baseline USITC HTS Rate Snapshots (Revision 2026-baseline)
INSERT INTO proj10_tariff.hts_rate_snapshots (
    hts_code, hts_digits, hts_revision, source_api, description,
    general_rate_text, duty_rate_pct, special_rate_text, column2_rate_text, raw_payload
) VALUES
(
    '7318.15.2030',
    '7318152030',
    '2026-baseline',
    'seed_baseline',
    'Bolts and bolts and their nuts or washers entered or exported in the same shipment; steel, diameter >= 6mm',
    'Free',
    0.00,
    '',
    '3.5%',
    '{"htsno": "7318.15.2030", "general": "Free", "revision": "2026-baseline"}'::jsonb
),
(
    '8481.80.9050',
    '8481809050',
    '2026-baseline',
    'seed_baseline',
    'Taps, cocks, valves and similar appliances; other industrial valves',
    '2.0%',
    2.00,
    'Free (A,AU,BH,CL,CO,D,E,IL,JO,KR,MA,OM,P,PA,PE,S,SG)',
    '35%',
    '{"htsno": "8481.80.9050", "general": "2.0%", "revision": "2026-baseline"}'::jsonb
),
(
    '8504.40.9550',
    '8504409550',
    '2026-baseline',
    'seed_baseline',
    'Static converters; other industrial DC-DC power supplies',
    'Free',
    0.00,
    '',
    '35%',
    '{"htsno": "8504.40.9550", "general": "Free", "revision": "2026-baseline"}'::jsonb
)
ON CONFLICT (hts_code, hts_revision) DO NOTHING;
