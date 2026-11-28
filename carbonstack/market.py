"""Listings, quotes, orders, payment into escrow, expiry, tokenisation."""
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP

from . import config, ledger, serials
from .db import one, all_


class MarketError(Exception):
    status = 400


class NotFound(MarketError):
    status = 404


class Invalid(MarketError):
    status = 422


class Conflict(MarketError):
    status = 409


class InsufficientInventory(Conflict):
    pass


def money(x) -> Decimal:
    return Decimal(x).quantize(config.CENT, rounding=ROUND_HALF_UP)


def fee_rate(conn, fee_type: str, on: date | None = None) -> int:
    on = on or date.today()
    row = one(conn, """SELECT rate_bps FROM fee_schedule
                       WHERE fee_type = %s AND effective_from <= %s AND (effective_to IS NULL OR effective_to >= %s)
                       ORDER BY effective_from DESC LIMIT 1""", (fee_type, on, on))
    return row["rate_bps"] if row else 0


def compute_fees(qty: Decimal, unit_price: Decimal, buyer_bps: int, seller_bps: int) -> dict:
    gross = money(qty * unit_price)
    buyer_fee = money(gross * buyer_bps / 10000)
    commission = money(gross * seller_bps / 10000)
    return {"gross": gross, "buyer_fee": buyer_fee, "commission": commission,
            "total": gross + buyer_fee, "seller_net": gross - commission}


# ---------------------------------------------------------------- listings
def list_listings(conn) -> list[dict]:
    rows = all_(conn, """
        SELECT l.id, l.ask_price_usd, l.available_t, l.min_order_t, l.status::text AS status, l.lane::text AS lane,
               p.name AS project, p.project_type, p.credit_class::text AS credit_class, p.host_country,
               b.vintage_year, b.serial_from, b.serial_to, r.name AS registry
        FROM listings l
        JOIN credit_batches b ON b.id = l.batch_id
        JOIN projects p ON p.id = b.project_id
        JOIN registries r ON r.id = p.registry_id
        WHERE l.status = 'active' ORDER BY p.name""")
    for r in rows:
        r["reference"] = reference_band(conn, r["project_type"], r["credit_class"])
    return rows


def reference_band(conn, project_type: str, credit_class: str) -> dict | None:
    """Evidence only: min and max of recorded observations with their sources. No invented premiums."""
    rows = all_(conn, """SELECT price_usd, source, tx_type::text AS tx_type, observed_on
                         FROM price_references WHERE project_type = %s AND credit_class = %s
                         ORDER BY observed_on DESC""", (project_type, credit_class))
    if not rows:
        return None
    prices = [r["price_usd"] for r in rows]
    return {"low": min(prices), "high": max(prices), "observations": len(rows),
            "latest_observed_on": rows[0]["observed_on"],
            "sources": sorted({f'{r["source"]} ({r["tx_type"]})' for r in rows})}


def _listing_context(conn, listing_id, lock: bool = False):
    sql = """
        SELECT l.*, l.lane::text AS lane_name, b.id AS batch_id, b.serial_from AS batch_from, b.serial_to AS batch_to,
               b.project_id, p.registry_id, p.host_country, r.consent_status::text AS consent, so.kyc_status::text AS seller_kyc
        FROM listings l
        JOIN credit_batches b ON b.id = l.batch_id
        JOIN projects p ON p.id = b.project_id
        JOIN registries r ON r.id = p.registry_id
        JOIN organizations so ON so.id = l.seller_org_id
        WHERE l.id = %s"""
    if lock:
        sql += " FOR UPDATE OF l"
    row = one(conn, sql, (listing_id,))
    if not row:
        raise NotFound("listing not found")
    return row


def _is_frozen(conn, batch_id) -> bool:
    # Slice simplification: any open freeze on the batch blocks it. Range-level freezes come later.
    return one(conn, "SELECT 1 FROM freezes WHERE batch_id = %s AND lifted_at IS NULL", (batch_id,)) is not None


TOKEN_LANES = ("token_allowed", "registry_token")   # Route C (platform mints with consent) and Route B (registry issues, platform burns)


def check_sellable(conn, l, buyer_org_id) -> None:
    """Rules every purchase path shares: KYC, active listing, no freeze, consent for the token lane."""
    buyer = one(conn, "SELECT kyc_status::text AS kyc, country_code FROM organizations WHERE id = %s", (buyer_org_id,))
    if not buyer or buyer["kyc"] != "approved":
        raise Invalid("buyer has not passed KYC")
    if l["seller_kyc"] != "approved":
        raise Invalid("seller has not passed KYC")
    if l["status"] != "active":
        raise Invalid("listing is not active")
    if _is_frozen(conn, l["batch_id"]):
        raise Invalid("this batch is frozen")
    if l["lane_name"] == "token_allowed" and l["consent"] != "granted":
        raise Invalid("registry consent has not been granted for the token lane")
    _check_country_policy(conn, l, buyer["country_code"])


def _check_country_policy(conn, l, buyer_country) -> None:
    """Fail closed: a country with no policy row is not allowed. Policy rows come from legal review, not from code."""
    host = one(conn, "SELECT * FROM country_policy WHERE country_code = %s", (l["host_country"],))
    if not host:
        raise Invalid(f"no country policy on file for project host country {l['host_country']}")
    lane_flag = "sell_token_lane" if l["lane_name"] in TOKEN_LANES else "sell_retire_first"
    if not host[lane_flag]:
        raise Invalid(f"projects in {l['host_country']} may not be sold on the {l['lane_name']} lane")
    if host["authorization_required"] and not host["authorization_ref"]:
        raise Invalid(f"host-country authorization for {l['host_country']} is required and not on file")
    buy = one(conn, "SELECT buy_allowed FROM country_policy WHERE country_code = %s", (buyer_country,))
    if not buy:
        raise Invalid(f"no country policy on file for buyer country {buyer_country}")
    if not buy["buy_allowed"]:
        raise Invalid(f"buyers in {buyer_country} may not purchase")


# ---------------------------------------------------------------- quotes
def create_quote(conn, buyer_org_id, listing_id, qty_t) -> dict:
    qty = Decimal(str(qty_t))
    if qty <= 0 or qty != qty.to_integral_value():
        raise Invalid("quantity must be a whole number of tonnes (registries retire whole tonnes)")
    l = _listing_context(conn, listing_id)
    check_sellable(conn, l, buyer_org_id)
    if qty < l["min_order_t"]:
        raise Invalid(f"minimum order is {l['min_order_t']} t")
    if qty > l["available_t"]:
        raise InsufficientInventory(f"only {l['available_t']} t available")

    fees = compute_fees(qty, l["ask_price_usd"], fee_rate(conn, "buyer_service_fee"), fee_rate(conn, "seller_commission"))
    quote_id = uuid.uuid4()
    expires = datetime.now(timezone.utc) + timedelta(minutes=config.QUOTE_TTL_MINUTES)
    conn.execute("""INSERT INTO quotes (id, listing_id, buyer_org_id, qty_t, unit_price_usd, buyer_fee_usd, total_usd, expires_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                 (quote_id, listing_id, buyer_org_id, qty, l["ask_price_usd"], fees["buyer_fee"], fees["total"], expires))
    return {"quote_id": quote_id, "qty_t": qty, "unit_price_usd": l["ask_price_usd"],
            "gross_usd": fees["gross"], "buyer_fee_usd": fees["buyer_fee"], "total_usd": fees["total"],
            "expires_at": expires}


# ---------------------------------------------------------------- orders
def _find_free_range(conn, batch, qty: int) -> tuple[str, str]:
    """Lowest contiguous run of `qty` serials in the batch that no live allocation covers."""
    prefix, first, width = serials.parse(batch["serial_from"])
    last = serials.parse(batch["serial_to"])[1]
    taken = sorted(
        (serials.parse(r["serial_from"])[1], serials.parse(r["serial_to"])[1])
        for r in all_(conn, """SELECT serial_from, serial_to FROM serial_allocations
                               WHERE batch_id = %s AND status IN ('reserved', 'locked', 'retired')""", (batch["id"],)))
    start = first
    for a, b in taken:
        if a - start >= qty:
            break
        start = max(start, b + 1)
    if start + qty - 1 > last:
        raise InsufficientInventory("no contiguous serial range left for this quantity")
    return serials.fmt(prefix, start, width), serials.fmt(prefix, start + qty - 1, width)


def create_order(conn, quote_id, buyer_org_id, beneficiary_name: str, retirement_reason: str | None,
                 idempotency_key: str) -> dict:
    """Reserves exact serials. Safe to retry with the same idempotency key."""
    existing = one(conn, "SELECT * FROM orders WHERE idempotency_key = %s", (idempotency_key,))
    if existing:
        if existing["quote_id"] != quote_id or existing["buyer_org_id"] != buyer_org_id:
            raise Conflict("idempotency key already used for a different request")
        return {**existing, "replayed": True}
    if not beneficiary_name or not beneficiary_name.strip():
        raise Invalid("beneficiary name is required")

    q = one(conn, "SELECT * FROM quotes WHERE id = %s", (quote_id,))
    if not q or q["buyer_org_id"] != buyer_org_id:
        raise NotFound("quote not found")
    if q["expires_at"] < datetime.now(timezone.utc):
        raise Invalid("quote has expired")
    if one(conn, "SELECT 1 FROM orders WHERE quote_id = %s", (quote_id,)):
        raise Conflict("quote already used")

    l = _listing_context(conn, q["listing_id"])
    # Serialise everyone buying from this batch.
    conn.execute("SELECT 1 FROM credit_batches WHERE id = %s FOR UPDATE", (l["batch_id"],))
    l = _listing_context(conn, q["listing_id"], lock=True)
    qty = q["qty_t"]
    if l["status"] != "active" or qty > l["available_t"]:
        raise InsufficientInventory("not enough inventory left")
    if _is_frozen(conn, l["batch_id"]):
        raise Invalid("this batch is frozen")

    batch = one(conn, "SELECT * FROM credit_batches WHERE id = %s", (l["batch_id"],))
    s_from, s_to = _find_free_range(conn, batch, int(qty))

    order_id = uuid.uuid4()
    conn.execute("""INSERT INTO orders (id, quote_id, buyer_org_id, listing_id, qty_t, idempotency_key,
                                        beneficiary_name, retirement_reason)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                 (order_id, quote_id, buyer_org_id, q["listing_id"], qty, idempotency_key,
                  beneficiary_name.strip(), retirement_reason))
    conn.execute("""INSERT INTO serial_allocations (id, order_id, batch_id, serial_from, serial_to, qty_t, status)
                    VALUES (%s, %s, %s, %s, %s, %s, 'reserved')""",
                 (uuid.uuid4(), order_id, batch["id"], s_from, s_to, qty))
    remaining = l["available_t"] - qty
    conn.execute("UPDATE listings SET available_t = %s, status = %s, updated_at = now() WHERE id = %s",
                 (remaining, "active" if remaining > 0 else "sold_out", q["listing_id"]))

    fees = compute_fees(qty, q["unit_price_usd"], fee_rate(conn, "buyer_service_fee"), fee_rate(conn, "seller_commission"))
    for ftype, amount in (("buyer_service_fee", fees["buyer_fee"]), ("seller_commission", fees["commission"])):
        conn.execute("INSERT INTO order_fees (id, order_id, fee_type, rate_bps, amount_usd) VALUES (%s, %s, %s, %s, %s)",
                     (uuid.uuid4(), order_id, ftype, fee_rate(conn, ftype), amount))
    return {**one(conn, "SELECT * FROM orders WHERE id = %s", (order_id,)), "replayed": False}


def release_reservation(conn, order_id, new_status_detail: str, actor: str = "system") -> None:
    """Give reserved or locked serials back to the listing. Never touches retired serials."""
    allocs = all_(conn, "SELECT * FROM serial_allocations WHERE order_id = %s FOR UPDATE", (order_id,))
    for a in allocs:
        if a["status"] == "retired":
            raise RuntimeError("refusing to release serials that are already retired")
    for a in allocs:
        conn.execute("UPDATE serial_allocations SET status = 'released' WHERE id = %s", (a["id"],))
        conn.execute("""UPDATE listings SET available_t = available_t + %s, status = 'active', updated_at = now()
                        WHERE id = (SELECT listing_id FROM orders WHERE id = %s)""", (a["qty_t"], order_id))


def expire_stale_orders(conn) -> list:
    """Unpaid orders past their quote expiry give their serials back."""
    rows = all_(conn, """SELECT o.id FROM orders o JOIN quotes q ON q.id = o.quote_id
                         WHERE o.status = 'created' AND q.expires_at < now() FOR UPDATE OF o""")
    for r in rows:
        release_reservation(conn, r["id"], "expired")
        conn.execute("SELECT transition_order(%s, 'failed', 'system', %s)",
                     (r["id"], '{"reason": "quote expired before payment"}'))
    return [r["id"] for r in rows]


# ---------------------------------------------------------------- payment
def pay_order(conn, order_id, buyer_org_id, method: str, sandbox_outcome: str = "succeeded") -> dict:
    if not config.SANDBOX:
        raise Invalid("no live payment provider is configured")
    o = one(conn, "SELECT * FROM orders WHERE id = %s FOR UPDATE", (order_id,))
    if not o or o["buyer_org_id"] != buyer_org_id:
        raise NotFound("order not found")
    if o["status"] != "created":
        raise Conflict(f"order is {o['status']}, not payable")
    q = one(conn, "SELECT * FROM quotes WHERE id = %s", (o["quote_id"],))
    if q["expires_at"] < datetime.now(timezone.utc):
        raise Invalid("quote has expired")

    pay_id = uuid.uuid4()
    ok = sandbox_outcome == "succeeded"
    conn.execute("""INSERT INTO payments (id, order_id, method, provider, provider_ref, amount_usd, status)
                    VALUES (%s, %s, %s, 'sandbox-psp', %s, %s, %s)""",
                 (pay_id, order_id, method, f"psp_{uuid.uuid4().hex[:12]}", q["total_usd"],
                  "succeeded" if ok else "failed"))
    if not ok:
        return {"order_id": order_id, "payment_status": "failed", "order_status": "created"}

    conn.execute("INSERT INTO escrow_holds (id, order_id, payment_id, amount_usd, status) VALUES (%s, %s, %s, %s, 'held')",
                 (uuid.uuid4(), order_id, pay_id, q["total_usd"]))
    ledger.post(conn, order_id, "Buyer payment received into escrow", [
        (ledger.account(conn, "PLATFORM:CASH_PSP"), "debit", q["total_usd"]),
        (ledger.account(conn, "PLATFORM:ESCROW"), "credit", q["total_usd"]),
    ])
    conn.execute("SELECT transition_order(%s, 'paid', 'payment-webhook', %s)", (order_id, f'{{"payment_id": "{pay_id}"}}'))
    return {"order_id": order_id, "payment_status": "succeeded", "order_status": "paid"}


# ---------------------------------------------------------------- tokenisation (token lane only)
def tokenize_batch(conn, chain, batch_id, chain_row_id: int) -> dict:
    """Mint a capped ERC-1155-style supply for a batch the registry has allowed us to tokenise."""
    b = one(conn, """SELECT b.*, r.lane::text AS lane, r.consent_status::text AS consent, r.consent_ref
                     FROM credit_batches b JOIN projects p ON p.id = b.project_id
                     JOIN registries r ON r.id = p.registry_id WHERE b.id = %s""", (batch_id,))
    if not b:
        raise NotFound("batch not found")
    if b["lane"] == "registry_token":
        raise Invalid("the platform does not mint registry-issued tokens; use receive_registry_tokens (Route B)")
    if b["lane"] != "token_allowed" or b["consent"] != "granted":
        raise Invalid("registry has not given written consent to tokenise this batch")
    if b["registry_account_id"] is None:
        raise Invalid("batch is not held in a custody account")
    if one(conn, "SELECT 1 FROM token_series WHERE batch_id = %s", (batch_id,)):
        raise Conflict("batch already tokenised")

    units = int(b["quantity_t"])                              # 1 token = 1 tonne
    token_id = str(int(b["id"].hex[:12], 16))
    pr = one(conn, """SELECT p.registry_project_id, r.name AS registry_name FROM projects p
                      JOIN registries r ON r.id = p.registry_id WHERE p.id = %s""", (b["project_id"],))
    tx_ = chain.mint(token_id, units, {"registry": pr["registry_name"], "project_id": pr["registry_project_id"],
                                       "vintage": b["vintage_year"], "serial_from": b["serial_from"], "serial_to": b["serial_to"],
                                       "consent_ref": b["consent_ref"] or ""})
    series_id = uuid.uuid4()
    conn.execute("""INSERT INTO token_series (id, batch_id, chain_id, contract_address, token_id, minted_units, burned_units)
                    VALUES (%s, %s, %s, %s, %s, %s, 0)""",
                 (series_id, batch_id, chain_row_id, getattr(chain, "credit_address", "unknown"), token_id, units))
    conn.execute("""INSERT INTO token_transactions (id, token_series_id, tx_type, units, tx_hash, block_number, status)
                    VALUES (%s, %s, 'mint', %s, %s, %s, 'confirmed')""",
                 (uuid.uuid4(), series_id, units, tx_.hash, tx_.block))
    return {"series_id": series_id, "token_id": token_id, "units": units}


def receive_registry_tokens(conn, chain, batch_id, chain_row_id: int) -> dict:
    """Route B. The registry itself issued the tokens (for example ICR or Puro.earth native tokens). The platform
    never mints: it only records that the tokens arrived in its treasury, then later locks and burns them per order.
    No written consent is needed because the registry is the issuer."""
    b = one(conn, """SELECT b.*, r.lane::text AS lane FROM credit_batches b JOIN projects p ON p.id = b.project_id
                     JOIN registries r ON r.id = p.registry_id WHERE b.id = %s""", (batch_id,))
    if not b:
        raise NotFound("batch not found")
    if b["lane"] != "registry_token":
        raise Invalid("batch is not on a registry that issues its own tokens")
    if b["registry_account_id"] is None:
        raise Invalid("batch is not held in a custody account")
    if one(conn, "SELECT 1 FROM token_series WHERE batch_id = %s", (batch_id,)):
        raise Conflict("tokens for this batch were already received")
    if not hasattr(chain, "receive"):
        raise Invalid("this chain adapter cannot receive registry-issued tokens")
    units = int(b["quantity_t"])                              # 1 token = 1 tonne
    token_id = str(int(b["id"].hex[:12], 16))
    pr = one(conn, """SELECT p.registry_project_id, r.name AS registry_name FROM projects p
                      JOIN registries r ON r.id = p.registry_id WHERE p.id = %s""", (b["project_id"],))
    tx_ = chain.receive(token_id, units, {"registry": pr["registry_name"], "project_id": pr["registry_project_id"],
                                          "vintage": b["vintage_year"], "serial_from": b["serial_from"], "serial_to": b["serial_to"]})
    series_id = uuid.uuid4()
    conn.execute("""INSERT INTO token_series (id, batch_id, chain_id, contract_address, token_id, minted_units, burned_units)
                    VALUES (%s, %s, %s, %s, %s, %s, 0)""",
                 (series_id, batch_id, chain_row_id, getattr(chain, "credit_address", "unknown"), token_id, units))
    conn.execute("""INSERT INTO token_transactions (id, token_series_id, tx_type, units, tx_hash, block_number, status)
                    VALUES (%s, %s, 'receive', %s, %s, %s, 'confirmed')""",
                 (uuid.uuid4(), series_id, units, tx_.hash, tx_.block))
    return {"series_id": series_id, "token_id": token_id, "units": units}


def explain_country_gate(conn, host_country, lane_name, buyer_country) -> dict:
    """Same rules as _check_country_policy, returned step by step so a person can see why an order is allowed or refused."""
    checks = []
    host = one(conn, "SELECT * FROM country_policy WHERE country_code = %s", (host_country,))
    checks.append({"name": f"Policy row exists for host country {host_country}", "ok": bool(host),
                   "detail": host["basis"] if host else "No row: fails closed"})
    if host:
        flag = "sell_token_lane" if lane_name in TOKEN_LANES else "sell_retire_first"
        checks.append({"name": f"{host_country} projects may be sold on the {lane_name} lane", "ok": bool(host[flag]), "detail": f"{flag} = {host[flag]}"})
        need = host["authorization_required"]
        checks.append({"name": "Host-country authorization on file (if required)", "ok": (not need) or bool(host["authorization_ref"]),
                       "detail": ("not required" if not need else (host["authorization_ref"] or "required, none on file"))})
    buy = one(conn, "SELECT * FROM country_policy WHERE country_code = %s", (buyer_country,))
    checks.append({"name": f"Policy row exists for buyer country {buyer_country}", "ok": bool(buy), "detail": buy["basis"] if buy else "No row: fails closed"})
    if buy:
        checks.append({"name": f"Buyers in {buyer_country} may purchase", "ok": bool(buy["buy_allowed"]), "detail": f"buy_allowed = {buy['buy_allowed']}"})
    return {"allowed": all(c["ok"] for c in checks), "checks": checks}
