"""Demo data. Everything here is SANDBOX data: serials and registries are fictional.

The rice-methane project is modelled on a real Gold Standard project but uses made-up serial numbers.
The price references are labelled DEMO. Real references must be loaded from cited sources.
"""
import hashlib
import uuid
from datetime import date

from . import market
from .db import one

DEMO_KEYS = {"buyer": "demo-buyer-key", "buyer2": "demo-buyer2-key", "admin": "demo-admin-key"}


def _org(conn, type_, name, country, kyc="approved"):
    oid = uuid.uuid4()
    conn.execute("INSERT INTO organizations (id, org_type, legal_name, country_code, kyc_status) VALUES (%s, %s, %s, %s, %s)",
                 (oid, type_, name, country, kyc))
    return oid


def _registry(conn, name, lane, consent, consent_ref=None) -> int:
    return conn.execute("""INSERT INTO registries (name, lane, consent_status, consent_ref) VALUES (%s, %s, %s, %s) RETURNING id""",
                        (name, lane, consent, consent_ref)).fetchone()["id"]


def _listing(conn, registry, chain, *, registry_id, seller, project_name, project_ref, ptype, cclass, country,
             vintage, prefix, qty, price, account_ref, tokenize=False, receive=False, chain_row_id=None):
    acc = uuid.uuid4()
    conn.execute("INSERT INTO registry_accounts (id, registry_id, account_ref, account_kind) VALUES (%s, %s, %s, 'custody')",
                 (acc, registry_id, account_ref))
    proj = uuid.uuid4()
    conn.execute("""INSERT INTO projects (id, registry_id, registry_project_id, developer_org_id, name, host_country, project_type, credit_class)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""", (proj, registry_id, project_ref, seller, project_name, country, ptype, cclass))
    first, last = f"{prefix}-{1:06d}", f"{prefix}-{qty:06d}"
    batch = uuid.uuid4()
    conn.execute("""INSERT INTO credit_batches (id, project_id, registry_account_id, vintage_year, serial_from, serial_to, quantity_t, status, issued_on)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, 'listed', %s)""", (batch, proj, acc, vintage, first, last, qty, date(vintage + 1, 12, 17)))
    registry.register_holding(account_ref, first, last)
    lane = one(conn, "SELECT lane::text AS l FROM registries WHERE id = %s", (registry_id,))["l"]
    lid = uuid.uuid4()
    conn.execute("""INSERT INTO listings (id, batch_id, seller_org_id, lane, ask_price_usd, available_t, min_order_t, status)
                    VALUES (%s, %s, %s, %s, %s, %s, 1, 'active')""", (lid, batch, seller, lane, price, qty))
    if tokenize:
        market.tokenize_batch(conn, chain, batch, chain_row_id)
    if receive:
        market.receive_registry_tokens(conn, chain, batch, chain_row_id)
    return {"listing_id": lid, "batch_id": batch, "project_id": proj}


def seed(conn, registry, chain) -> dict:
    ids = {}
    ids["platform"] = _org(conn, "platform", "CarbonStack (sandbox)", "ZZ")
    ids["seller_rice"] = _org(conn, "developer", "Demo Rice Carbon Co", "PK")
    ids["seller_forest"] = _org(conn, "developer", "Demo Forest Carbon Ltd", "KE")
    ids["buyer"] = _org(conn, "buyer", "Demo Buyer GmbH", "DE")
    ids["buyer2"] = _org(conn, "buyer", "Demo Buyer Two Ltd", "GB")
    ids["buyer_unverified"] = _org(conn, "buyer", "Unverified Buyer Inc", "US", kyc="pending")

    admin_user = uuid.uuid4()
    conn.execute("INSERT INTO users (id, org_id, email, role) VALUES (%s, %s, 'admin@carbonstack.test', 'admin')", (admin_user, ids["platform"]))
    ids["admin_user"] = admin_user
    for scope, org in (("buyer", ids["buyer"]), ("buyer2", ids["buyer2"]), ("admin", ids["platform"])):
        conn.execute("INSERT INTO api_keys (id, org_id, key_hash, scope) VALUES (%s, %s, %s, %s)",
                     (uuid.uuid4(), org, hashlib.sha256(DEMO_KEYS[scope].encode()).hexdigest(), "admin" if scope == "admin" else "buyer"))

    for ftype, bps in (("seller_commission", 0), ("buyer_service_fee", 400)):
        conn.execute("INSERT INTO fee_schedule (fee_type, rate_bps, effective_from) VALUES (%s, %s, '2026-01-01')", (ftype, bps))

    # SANDBOX policy rows. Real rows come from legal review (basis and reviewed_on are mandatory).
    for cc, tok, rf, buy, auth, ref, basis in (
            ("PK", False, True, False, False, None, "Sandbox: Pakistani developers use retire-first only; no token offers to Pakistani retail"),
            ("KE", True, True, False, False, None, "Sandbox: no host-country authorization modelled"),
            ("DE", False, False, True, False, None, "Sandbox: buyer country"),
            ("GB", False, False, True, False, None, "Sandbox: buyer country"),
            ("US", False, False, True, False, None, "Sandbox: buyer country"),
            ("IN", False, False, False, False, None, "Sandbox: blocked country, used by the tests"),
            ("GH", False, True, False, True, None, "Sandbox: authorization required and not on file, used by the tests")):
        conn.execute("""INSERT INTO country_policy (country_code, sell_token_lane, sell_retire_first, buy_allowed,
                        authorization_required, authorization_ref, basis, reviewed_on)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, '2026-11-26')""", (cc, tok, rf, buy, auth, ref, basis))

    chain_row = conn.execute("INSERT INTO chains (name, chain_id, explorer_url, is_testnet) VALUES (%s, %s, %s, %s) RETURNING id",
                             (chain.name[:40], chain.chain_id, getattr(chain, "explorer_url", None), getattr(chain, "is_testnet", True))).fetchone()["id"]

    reg_b = _registry(conn, "Mock registry B (retire-first, modelled on Gold Standard)", "retire_first", "none")
    reg_a = _registry(conn, "Mock registry A (token allowed, modelled on ICR / Puro.earth)", "token_allowed", "granted", "SANDBOX-CONSENT-001")
    reg_c = _registry(conn, "Mock registry C (own tokens, modelled on ICR / Puro.earth)", "registry_token", "none")
    ids["registry_b"], ids["registry_a"], ids["registry_c"] = reg_b, reg_a, reg_c

    ids["rice"] = _listing(conn, registry, chain, registry_id=reg_b, seller=ids["seller_rice"],
                           project_name="DEMO rice methane reduction, Punjab (modelled on Gold Standard project 3785)",
                           project_ref="DEMO-3785", ptype="rice methane", cclass="reduction", country="PK", vintage=2022,
                           prefix="DEMO-GS3785-2022", qty=46714, price="29.00", account_ref="MOCK-GS-CUSTODY-1")
    ids["forest"] = _listing(conn, registry, chain, registry_id=reg_a, seller=ids["seller_forest"],
                             project_name="DEMO afforestation and reforestation project", project_ref="DEMO-ARR-1",
                             ptype="ARR", cclass="removal", country="KE", vintage=2024, prefix="DEMO-ICR-2024", qty=5000,
                             price="24.00", account_ref="MOCK-ICR-CUSTODY-1", tokenize=True, chain_row_id=chain_row)

    if hasattr(chain, "receive"):       # Route B demo listing; the EVM adapter has no registry-issued token contract yet
        ids["biochar"] = _listing(conn, registry, chain, registry_id=reg_c, seller=ids["seller_forest"],
                                  project_name="DEMO biochar carbon removal project", project_ref="DEMO-BC-1",
                                  ptype="biochar", cclass="removal", country="KE", vintage=2025, prefix="DEMO-RT-2025", qty=800,
                                  price="120.00", account_ref="MOCK-RT-CUSTODY-1", receive=True, chain_row_id=chain_row)

    for ptype, cclass, price, tx_type in (("rice methane", "reduction", "18.00", "ask"), ("rice methane", "reduction", "31.00", "completed_sale"),
                                          ("ARR", "removal", "14.00", "ask"), ("ARR", "removal", "26.00", "completed_sale")):
        conn.execute("""INSERT INTO price_references (id, project_type, credit_class, source, tx_type, price_usd, observed_on)
                        VALUES (%s, %s, %s, 'DEMO (not market data)', %s, %s, '2026-11-01')""",
                     (uuid.uuid4(), ptype, cclass, tx_type, price))
    ids["chain_row"] = chain_row
    return ids
