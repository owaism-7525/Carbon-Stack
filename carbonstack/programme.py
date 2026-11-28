"""Programme accounts: fractional pledges for a sponsor (a bank, say), retired as whole tonnes under the sponsor's name.

Fractions exist only here, and only through the partner API. Direct orders are whole tonnes on every channel.

What a pledge is: money a customer contributes toward a retirement. It is NOT a retirement and NOT a claim. A registry
retirement carries one beneficiary and whole tonnes, so when a programme's pledges for a listing add up to whole tonnes
the platform buys them through the normal order flow, in the SPONSOR's name. Only the sponsor holds the claim. Each
contributor gets a contribution receipt that points at the real registry retirement and says so plainly.

Rules (from the council review):
  * Every pledge expires `window_days` (default 90) after it is made, and the pledger is told the date up front.
  * A sweep covers what it can, warns the sponsor 30 days before expiry (day 60), and refunds the rest at expiry as one
    batch to the sponsor's settlement account with a per-customer ledger. No roll-forward, no pooling across programmes.
  * A price-blocked purchase does not pause expiry.
  * The sponsor may fund a gap with its own order (`topup`). That is never automatic.
  * The shares attached to one retirement can never exceed the tonnes retired (database trigger, plus `verify`).
  * The sweep and the cover step both take the programme row lock, so a pledge is never refunded while it is being bought.
"""
import textwrap
import uuid
from datetime import datetime, timedelta, timezone
from decimal import ROUND_CEILING, Decimal

from psycopg.types.json import Jsonb

from . import certificate, config, ledger, market
from .db import all_, one, tx

CENT_PER_PLEDGE = Decimal("0.01")        # each pledge rounds its gross and its fee to the cent, so the sum can drift by a cent or so each

TERMS_VERSION = "v1"
TERMS = [
    "The sponsor refunds its own customers for any pledge refunded to the sponsor's settlement account.",
    "The sponsor is the sole holder of the retirement claim and will not describe a customer as having retired or offset carbon.",
    "Customers receive a contribution receipt, which is not a registry record.",
    "The sponsor must check with its registry or standard that a retirement funded by many contributors is permitted, and must not count the same retirement twice in its own reporting.",
]


def create_programme(conn, sponsor_org_id, name: str, accept_terms: bool = False, window_days: int | None = None) -> dict:
    if not name or not name.strip():
        raise market.Invalid("programme name is required")
    if not accept_terms:
        raise market.Invalid("the sponsor must accept the programme terms: " + " ".join(TERMS))
    window = window_days or config.PLEDGE_WINDOW_DAYS
    if not 7 <= window <= 365:
        raise market.Invalid("window_days must be between 7 and 365")
    org = one(conn, "SELECT org_type::text AS t FROM organizations WHERE id = %s", (sponsor_org_id,))
    if not org or org["t"] not in ("buyer", "reseller"):
        raise market.Invalid("only a buyer organisation can sponsor a programme")
    pid = uuid.uuid4()
    conn.execute("""INSERT INTO programme_accounts (id, sponsor_org_id, name, window_days, terms_version, terms_accepted_at)
                    VALUES (%s, %s, %s, %s, %s, now())""", (pid, sponsor_org_id, name.strip(), window, TERMS_VERSION))
    return {"id": pid, "name": name.strip(), "sponsor_org_id": sponsor_org_id, "window_days": window, "terms_version": TERMS_VERSION}


def _programme(conn, programme_id, sponsor_org_id, lock=False):
    sql = "SELECT * FROM programme_accounts WHERE id = %s" + (" FOR UPDATE" if lock else "")
    p = one(conn, sql, (programme_id,))
    if not p or p["sponsor_org_id"] != sponsor_org_id:
        raise market.NotFound("programme not found")
    return p


def pledge(conn, sponsor_org_id, programme_id, listing_id, pledger_ref: str, pledger_name: str, qty_t, idempotency_key: str) -> dict:
    """Take money as a contribution toward a future retirement. Nothing is reserved at the registry yet."""
    existing = one(conn, "SELECT * FROM programme_pledges WHERE idempotency_key = %s", (idempotency_key,))
    if existing:
        if existing["programme_id"] != programme_id or existing["pledger_ref"] != pledger_ref or existing["listing_id"] != listing_id:
            raise market.Conflict("idempotency key already used for a different pledge")
        return {**existing, "replayed": True}
    prog = _programme(conn, programme_id, sponsor_org_id)
    qty = Decimal(str(qty_t))
    step = config.PLEDGE_STEP_T
    if qty < step or qty % step != 0:
        raise market.Invalid(f"pledges are in steps of {step} t, minimum {step} t")
    if not pledger_name or not pledger_name.strip() or not pledger_ref or not pledger_ref.strip():
        raise market.Invalid("pledger reference and name are required")

    l = market._listing_context(conn, listing_id, lock=True)       # lock serialises the capacity check below
    market.check_sellable(conn, l, sponsor_org_id)
    outstanding = one(conn, "SELECT COALESCE(SUM(qty_t), 0) AS t FROM programme_pledges WHERE listing_id = %s AND status = 'pledged'", (listing_id,))["t"]
    if qty + outstanding > l["available_t"]:
        raise market.InsufficientInventory(f"only {l['available_t'] - outstanding} t left after existing pledges")

    fees = market.compute_fees(qty, l["ask_price_usd"], market.fee_rate(conn, "buyer_service_fee"), market.fee_rate(conn, "seller_commission"))
    pid = uuid.uuid4()
    conn.execute("""INSERT INTO programme_pledges (id, programme_id, listing_id, pledger_ref, pledger_name, qty_t,
                                                   unit_price_usd, buyer_fee_usd, total_usd, idempotency_key, expires_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now() + make_interval(days => %s))""",
                 (pid, programme_id, listing_id, pledger_ref.strip(), pledger_name.strip(), qty,
                  l["ask_price_usd"], fees["buyer_fee"], fees["total"], idempotency_key, prog["window_days"]))
    # Sandbox payment: ledger only. A live build would charge through the PSP here.
    ledger.post(conn, None, f"Pledge received into programme holding ({pledger_ref})", [
        (ledger.account(conn, "PLATFORM:CASH_PSP"), "debit", fees["total"]),
        (ledger.account(conn, "PLATFORM:PROGRAMME_HELD"), "credit", fees["total"]),
    ])
    return {**one(conn, "SELECT * FROM programme_pledges WHERE id = %s", (pid,)), "replayed": False}


def pooled(conn, programme_id, listing_id) -> dict:
    rows = all_(conn, """SELECT id, qty_t, total_usd, unit_price_usd FROM programme_pledges
                         WHERE programme_id = %s AND listing_id = %s AND status = 'pledged' AND order_id IS NULL
                         ORDER BY created_at, id""", (programme_id, listing_id))
    return {"rows": rows, "qty_t": sum((r["qty_t"] for r in rows), Decimal(0)), "funds": sum((r["total_usd"] for r in rows), Decimal(0))}


def cover(conn, sponsor_org_id, programme_id, listing_id) -> dict:
    """If the oldest pledges add up to whole tonnes, buy those tonnes in the sponsor's name. Returns what happened."""
    prog = _programme(conn, programme_id, sponsor_org_id, lock=True)     # same lock the sweep takes
    pool = pooled(conn, programme_id, listing_id)

    take, cum, best = [], Decimal(0), 0
    for i, r in enumerate(pool["rows"], 1):
        cum += r["qty_t"]
        if cum == cum.to_integral_value():
            best = i
    if best == 0:
        return {"covered": False, "reason": "pledges do not yet add up to a whole tonne", "pooled_t": pool["qty_t"]}
    take = pool["rows"][:best]
    tonnes = sum((r["qty_t"] for r in take), Decimal(0))
    funds = sum((r["total_usd"] for r in take), Decimal(0))

    try:
        q = market.create_quote(conn, sponsor_org_id, listing_id, tonnes)
    except market.MarketError as e:
        return {"covered": False, "reason": str(e), "pooled_t": pool["qty_t"]}
    diff = q["total_usd"] - funds
    moved = any(r["unit_price_usd"] != q["unit_price_usd"] for r in take)
    if moved or abs(diff) > CENT_PER_PLEDGE * (len(take) + 1):          # a real price or fee change, not cent rounding
        return {"covered": False, "pooled_t": pool["qty_t"],
                "reason": f"price moved: pledges hold {funds} USD, the {tonnes} t order costs {q['total_usd']} USD"}

    sponsor = one(conn, "SELECT legal_name FROM organizations WHERE id = %s", (sponsor_org_id,))
    attempt = one(conn, "SELECT COUNT(*) AS n FROM orders WHERE idempotency_key LIKE %s", (f"programme-cover:{take[0]['id']}:%",))["n"]
    order = market.create_order(conn, q["quote_id"], sponsor_org_id, sponsor["legal_name"],
                                f"Programme retirement: {prog['name']}", f"programme-cover:{take[0]['id']}:{attempt}")
    # Move the pooled money from the holding account into the order's cash. Any cent difference goes to ROUNDING.
    ledger.post(conn, order["id"], "Programme pledges applied to whole-tonne order", [
        (ledger.account(conn, "PLATFORM:PROGRAMME_HELD"), "debit", funds),
        (ledger.account(conn, "PLATFORM:ROUNDING"), "debit" if diff > 0 else "credit", abs(diff)),
        (ledger.account(conn, "PLATFORM:CASH_PSP"), "credit", q["total_usd"]),
    ])
    for r in take:
        conn.execute("UPDATE programme_pledges SET order_id = %s WHERE id = %s", (order["id"], r["id"]))
    market.pay_order(conn, order["id"], sponsor_org_id, "card")
    return {"covered": True, "order_id": order["id"], "tonnes": tonnes, "pledges": len(take)}


def finalize(conn, order_id, status: str, ctx) -> None:
    """Called when a covering order reaches released or refunded. Safe to call twice."""
    pledges = all_(conn, "SELECT * FROM programme_pledges WHERE order_id = %s AND status = 'pledged' FOR UPDATE", (order_id,))
    if not pledges:
        return
    if status == "released":
        _issue_receipts(conn, order_id, pledges, ctx)
    elif status == "refunded":
        _revert(conn, order_id, pledges)


def _revert(conn, order_id, pledges) -> None:
    """The covering order was refunded. Put the money back in the holding account; pledges can be covered again."""
    pay = one(conn, "SELECT amount_usd FROM payments WHERE order_id = %s AND status = 'refunded'", (order_id,))
    funds = sum((p["total_usd"] for p in pledges), Decimal(0))
    diff = pay["amount_usd"] - funds
    ledger.post(conn, order_id, "Refunded programme order: funds return to pledge holding", [
        (ledger.account(conn, "PLATFORM:CASH_PSP"), "debit", pay["amount_usd"]),
        (ledger.account(conn, "PLATFORM:PROGRAMME_HELD"), "credit", funds),
        (ledger.account(conn, "PLATFORM:ROUNDING"), "credit" if diff > 0 else "debit", abs(diff)),
    ])
    conn.execute("UPDATE programme_pledges SET order_id = NULL WHERE order_id = %s AND status = 'pledged'", (order_id,))


def _issue_receipts(conn, order_id, pledges, ctx) -> None:
    info = one(conn, """SELECT p.name AS project, b.vintage_year, r.name AS registry, o.beneficiary_name, o.qty_t AS retired_t,
                               pa.name AS programme
                        FROM orders o JOIN listings l ON l.id = o.listing_id JOIN credit_batches b ON b.id = l.batch_id
                        JOIN projects p ON p.id = b.project_id JOIN registries r ON r.id = p.registry_id
                        JOIN programme_accounts pa ON pa.id = %s WHERE o.id = %s""", (pledges[0]["programme_id"], order_id))
    ev = one(conn, "SELECT * FROM registry_events WHERE order_id = %s AND event_type = 'retire_verified'", (order_id,))
    alloc = one(conn, "SELECT * FROM serial_allocations WHERE order_id = %s AND status = 'retired'", (order_id,))
    ret = ctx.registry.get_retirement(ev["registry_ref"])
    for p in pledges:
        url = f"{config.VERIFY_BASE_URL}/certificates/{p['id']}"
        statement = (
            f"CONTRIBUTION RECEIPT. You contributed {p['qty_t']:.2f} t toward the {info['retired_t']:.2f} t retirement recorded by "
            f"{info['registry']} for {info['beneficiary_name']} (ref {ev['registry_ref']}, serials {alloc['serial_from']} to {alloc['serial_to']}).\\n"
            f"Only {info['beneficiary_name']} holds this retirement claim. This receipt is not a registry record and is not an "
            f"offset or retirement claim by you. It cannot be resold or separately claimed.\\n"
            f"Verify: {url}")
        _, sha = certificate.render({
            "title": "Contribution receipt",
            "order_id": str(p["id"]),
            "rows": [
                ("Receipt ID", str(p["id"])),
                ("Contributor", p["pledger_name"]),
                ("Contribution", f"{p['qty_t']:.2f} tCO2e"),
                ("Retirement recorded for", info["beneficiary_name"]),
                ("Retirement size", f"{info['retired_t']:.2f} tCO2e"),
                ("Project", info["project"]),
                ("Vintage", str(info["vintage_year"])),
                ("Registry", info["registry"]),
                ("Registry retirement ref", ev["registry_ref"]),
                ("Retired at (registry time)", str(ret.retired_at)),
                ("Programme", info["programme"]),
            ],
            "note": statement.replace("\\n", "\n")})
        conn.execute("UPDATE programme_pledges SET status = 'covered', retirement_event_id = %s, share_pdf_sha256 = %s WHERE id = %s",
                     (ev["id"], sha, p["id"]))


def verify(conn, pledge_id) -> dict:
    """Public check for one receipt: the share, the registry reference, and the sum of all shares of that retirement."""
    p = one(conn, """SELECT pp.id, pp.qty_t, pp.status::text AS status, pp.order_id, pp.share_pdf_sha256, pp.retirement_event_id,
                            o.qty_t AS retired_t, o.beneficiary_name, r.name AS registry, pr.name AS project, b.vintage_year
                     FROM programme_pledges pp JOIN orders o ON o.id = pp.order_id
                     JOIN listings l ON l.id = o.listing_id JOIN credit_batches b ON b.id = l.batch_id
                     JOIN projects pr ON pr.id = b.project_id JOIN registries r ON r.id = pr.registry_id
                     WHERE pp.id = %s""", (pledge_id,))
    if not p or p["status"] != "covered":
        raise market.NotFound("no issued receipt with this id")
    ev = one(conn, "SELECT registry_ref FROM registry_events WHERE id = %s", (p["retirement_event_id"],))
    alloc = one(conn, "SELECT serial_from, serial_to FROM serial_allocations WHERE order_id = %s AND status = 'retired'", (p["order_id"],))
    shares = one(conn, "SELECT COALESCE(SUM(qty_t), 0) AS t, COUNT(*) AS n FROM programme_pledges WHERE order_id = %s AND status = 'covered'", (p["order_id"],))
    return {
        "receipt_id": p["id"], "contribution_t": p["qty_t"], "claim_holder": p["beneficiary_name"],
        "registry": p["registry"], "project": p["project"], "vintage": p["vintage_year"],
        "registry_retirement_ref": ev["registry_ref"], "serial_from": alloc["serial_from"], "serial_to": alloc["serial_to"],
        "retired_t": p["retired_t"], "shares_total_t": shares["t"], "shares_count": shares["n"],
        "within_retirement": shares["t"] <= p["retired_t"], "fully_allocated": shares["t"] == p["retired_t"],
        "receipt_pdf_sha256": p["share_pdf_sha256"],
        "notice": "A contribution receipt. Not a registry record. Only the claim holder may claim the retirement.",
    }


def submit_pledge(ctx, sponsor_org_id, programme_id, listing_id, pledger_ref, pledger_name, qty_t, idempotency_key) -> dict:
    """Pledge, try to cover, settle. Three separate transactions so a failure later never loses the pledge."""
    from . import settlement
    with tx() as conn:
        p = pledge(conn, sponsor_org_id, programme_id, listing_id, pledger_ref, pledger_name, qty_t, idempotency_key)
    if p.get("replayed"):
        return {"pledge": p, "cover": {"covered": False, "reason": "replayed request"}}
    with tx() as conn:
        c = cover(conn, sponsor_org_id, programme_id, listing_id)
    if c["covered"]:
        c["settlement"] = settlement.settle(c["order_id"], ctx)
    with tx() as conn:
        p = one(conn, "SELECT * FROM programme_pledges WHERE id = %s", (p["id"],))
    return {"pledge": p, "cover": c}


def topup(ctx, sponsor_org_id, programme_id, listing_id, idempotency_key) -> dict:
    """The sponsor funds the gap itself, as one pledge in its own name, which completes the whole tonne. Never automatic."""
    with tx() as conn:
        _programme(conn, programme_id, sponsor_org_id)
        pool = pooled(conn, programme_id, listing_id)
        gap = pool["qty_t"].to_integral_value(rounding=ROUND_CEILING) - pool["qty_t"]
        sponsor = one(conn, "SELECT legal_name FROM organizations WHERE id = %s", (sponsor_org_id,))
    if pool["qty_t"] == 0 or gap == 0:
        raise market.Invalid("there is no gap to fund for this listing")
    res = submit_pledge(ctx, sponsor_org_id, programme_id, listing_id, "SPONSOR-TOPUP", sponsor["legal_name"], gap, idempotency_key)
    res["gap_t"] = gap
    return res


def sweep(ctx, now: datetime | None = None) -> dict:
    """Daily job. Per programme: cover what can be covered, warn about pledges nearing expiry, refund expired ones.

    `now` lets the sandbox advance the clock. Covering happens first, so an expiring pledge gets every chance to be used.
    """
    from . import settlement
    now = now or datetime.now(timezone.utc)
    report = {"as_of": now, "covered_orders": [], "stranded_flagged": 0, "refund_batches": []}
    with tx() as conn:
        programmes = all_(conn, "SELECT id, sponsor_org_id, window_days FROM programme_accounts ORDER BY created_at, id")

    for prog in programmes:
        # 1. Cover whatever adds up to whole tonnes. One attempt per listing: a registry rejection must not loop.
        with tx() as conn:
            listings = [r["listing_id"] for r in all_(conn, """SELECT DISTINCT listing_id FROM programme_pledges
                         WHERE programme_id = %s AND status = 'pledged' AND order_id IS NULL""", (prog["id"],))]
        for lid in listings:
            with tx() as conn:
                res = cover(conn, prog["sponsor_org_id"], prog["id"], lid)
            if res["covered"]:
                settlement.settle(res["order_id"], ctx)
                report["covered_orders"].append(res["order_id"])

        # 2 and 3. Warn, then refund. The programme row lock keeps this apart from any cover running at the same time.
        with tx() as conn:
            conn.execute("SELECT 1 FROM programme_accounts WHERE id = %s FOR UPDATE", (prog["id"],))
            open_ = all_(conn, """SELECT * FROM programme_pledges WHERE programme_id = %s AND status = 'pledged' AND order_id IS NULL
                                  ORDER BY created_at, id""", (prog["id"],))
            notice_after = timedelta(days=min(config.STRANDED_NOTICE_DAYS, prog["window_days"] - 1))
            newly = [p for p in open_ if p["stranded_at"] is None and now >= p["expires_at"] - notice_after]
            if newly:
                for p in newly:
                    conn.execute("UPDATE programme_pledges SET stranded_at = %s WHERE id = %s", (now, p["id"]))
                by_listing: dict = {}
                for p in open_:
                    by_listing.setdefault(str(p["listing_id"]), []).append(p)
                detail = [{"listing_id": lid, "pledges": len(ps), "pledged_t": str(sum((x["qty_t"] for x in ps), Decimal(0))),
                           "needed_for_next_tonne_t": str(sum((x["qty_t"] for x in ps), Decimal(0)).to_integral_value(rounding=ROUND_CEILING)
                                                          - sum((x["qty_t"] for x in ps), Decimal(0))),
                           "first_expiry": min(x["expires_at"] for x in ps).isoformat()} for lid, ps in by_listing.items()]
                conn.execute("INSERT INTO programme_notices (id, programme_id, kind, detail) VALUES (%s, %s, 'stranded', %s)",
                             (uuid.uuid4(), prog["id"], Jsonb(detail)))
                report["stranded_flagged"] += len(newly)

            expired = [p for p in open_ if p["expires_at"] <= now]
            if expired:
                total = sum((p["total_usd"] for p in expired), Decimal(0))
                batch = uuid.uuid4()
                conn.execute("""INSERT INTO programme_refunds (id, programme_id, pledge_count, amount_usd, settlement_ref)
                                VALUES (%s, %s, %s, %s, %s)""", (batch, prog["id"], len(expired), total, f"sandbox-settlement-{batch.hex[:12]}"))
                for p in expired:
                    conn.execute("""UPDATE programme_pledges SET status = 'refunded', refunded_at = %s, refund_batch_id = %s,
                                    stranded_at = COALESCE(stranded_at, %s) WHERE id = %s""", (now, batch, now, p["id"]))
                ledger.post(conn, None, "Expired programme pledges refunded to sponsor settlement account", [
                    (ledger.account(conn, "PLATFORM:PROGRAMME_HELD"), "debit", total),
                    (ledger.account(conn, "PLATFORM:CASH_PSP"), "credit", total),
                ])
                conn.execute("INSERT INTO programme_notices (id, programme_id, kind, detail) VALUES (%s, %s, 'refund_batch', %s)",
                             (uuid.uuid4(), prog["id"], Jsonb({"batch_id": str(batch), "amount_usd": str(total), "pledges": [
                                 {"pledger_ref": p["pledger_ref"], "qty_t": str(p["qty_t"]), "total_usd": str(p["total_usd"])} for p in expired]})))
                report["refund_batches"].append({"batch_id": batch, "amount_usd": total, "pledges": len(expired)})
    return report


def status(conn, sponsor_org_id, programme_id) -> dict:
    """Pledges, plus how much more is needed per listing before the pooled pledges reach the next whole tonne."""
    prog = _programme(conn, programme_id, sponsor_org_id)
    pledges = all_(conn, """SELECT id, listing_id, pledger_ref, pledger_name, qty_t, total_usd, status::text AS status, order_id,
                                   expires_at, stranded_at, refunded_at, refund_batch_id
                            FROM programme_pledges WHERE programme_id = %s ORDER BY created_at, id""", (programme_id,))
    open_by_listing: dict = {}
    for p in pledges:
        if p["status"] == "pledged":
            open_by_listing[p["listing_id"]] = open_by_listing.get(p["listing_id"], Decimal(0)) + p["qty_t"]
    waiting = [{"listing_id": lid, "pledged_t": t, "needed_for_next_tonne_t": (t.to_integral_value(rounding=ROUND_CEILING) - t)}
               for lid, t in open_by_listing.items()]
    return {"window_days": prog["window_days"], "terms_version": prog["terms_version"], "pledges": pledges, "waiting": waiting,
            "pledged_not_yet_retired_t": sum(open_by_listing.values(), Decimal(0))}


def notices(conn, sponsor_org_id, programme_id) -> list:
    _programme(conn, programme_id, sponsor_org_id)
    return all_(conn, "SELECT id, kind, detail, created_at FROM programme_notices WHERE programme_id = %s ORDER BY created_at, id", (programme_id,))
