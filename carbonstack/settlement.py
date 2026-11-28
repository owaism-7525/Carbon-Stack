"""Settlement saga. Moves a paid order to a released one, or refunds it.

Each step is its own short transaction and the saga can be re-run from any state, so a crash in the middle
just means calling settle() again. The registry call is made with the order id as client reference, so a
retry can never retire the same serials twice.

States: paid -> locked -> retire_requested -> retire_verified -> [burned] -> certificate_issued -> released
        any failure before retirement: failed -> refunded
"""
import uuid
from dataclasses import dataclass

from psycopg.types.json import Jsonb

from . import certificate, config, ledger, programme
from .db import tx, one, all_
from .market import TOKEN_LANES, release_reservation
from .registry import RegistryRejected, RegistryTimeout

CONTINUE, HALT = "continue", "halt"


@dataclass
class Ctx:
    registry: object      # RegistryConnector
    chain: object         # SimulatedChain or a real adapter


def _load(conn, order_id, lock=False) -> dict:
    sql = """
        SELECT o.*, l.lane::text AS lane, l.seller_org_id, l.batch_id,
               b.registry_account_id, b.vintage_year, p.name AS project_name, p.registry_id, r.name AS registry_name,
               q.unit_price_usd, q.total_usd, ra.account_ref
        FROM orders o
        JOIN listings l ON l.id = o.listing_id
        JOIN credit_batches b ON b.id = l.batch_id
        JOIN projects p ON p.id = b.project_id
        JOIN registries r ON r.id = p.registry_id
        JOIN quotes q ON q.id = o.quote_id
        LEFT JOIN registry_accounts ra ON ra.id = b.registry_account_id
        WHERE o.id = %s"""
    if lock:
        sql += " FOR UPDATE OF o"
    row = one(conn, sql, (order_id,))
    row["alloc"] = one(conn, "SELECT * FROM serial_allocations WHERE order_id = %s AND status <> 'released'", (order_id,))
    return row


def _transition(conn, order_id, to, actor, detail=None):
    conn.execute("SELECT transition_order(%s, %s, %s, %s)", (order_id, to, actor, Jsonb(detail or {})))


def _series(conn, batch_id):
    return one(conn, "SELECT * FROM token_series WHERE batch_id = %s", (batch_id,))


def _units(o, series) -> int:
    return int(o["qty_t"])                                    # 1 token = 1 tonne


def _is_frozen(conn, batch_id) -> bool:
    return one(conn, "SELECT 1 FROM freezes WHERE batch_id = %s AND lifted_at IS NULL", (batch_id,)) is not None


def _manual_review(order_id, reason: str, detail: dict) -> None:
    with tx() as conn:
        if not one(conn, "SELECT 1 FROM audit_logs WHERE action = 'manual_review_required' AND entity_id = %s", (order_id,)):
            conn.execute("""INSERT INTO audit_logs (action, entity_type, entity_id, detail)
                            VALUES ('manual_review_required', 'order', %s, %s)""",
                         (order_id, Jsonb({"reason": reason, **detail})))


# ---------------------------------------------------------------- failure path
def fail_and_refund(conn, order_id, reason: str, chain) -> None:
    """Only before retirement. Releases serials and tokens, returns the buyer's money in full."""
    o = _load(conn, order_id, lock=True)
    if one(conn, "SELECT 1 FROM serial_allocations WHERE order_id = %s AND status = 'retired'", (order_id,)):
        raise RuntimeError("serials are retired; a refund is not allowed, send to manual review")
    _transition(conn, order_id, "failed", "settlement", {"reason": reason})
    release_reservation(conn, order_id, reason)

    if o["lane"] in TOKEN_LANES:
        series = _series(conn, o["batch_id"])
        locked = one(conn, "SELECT 1 FROM token_transactions WHERE order_id = %s AND tx_type = 'lock'", (order_id,))
        done = one(conn, "SELECT 1 FROM token_transactions WHERE order_id = %s AND tx_type IN ('unlock', 'burn')", (order_id,))
        if series and locked and not done:
            units = _units(o, series)
            t = chain.unlock(series["token_id"], order_id, units)
            conn.execute("""INSERT INTO token_transactions (id, token_series_id, order_id, tx_type, units, tx_hash, block_number, status)
                            VALUES (%s, %s, %s, 'unlock', %s, %s, %s, 'confirmed')""",
                         (uuid.uuid4(), series["id"], order_id, units, t.hash, t.block))

    pay = one(conn, "SELECT * FROM payments WHERE order_id = %s AND status = 'succeeded'", (order_id,))
    if pay:
        conn.execute("UPDATE payments SET status = 'refunded' WHERE id = %s", (pay["id"],))
        conn.execute("UPDATE escrow_holds SET status = 'refunded', closed_at = now() WHERE order_id = %s", (order_id,))
        ledger.post(conn, order_id, f"Refund to buyer: {reason}", [
            (ledger.account(conn, "PLATFORM:ESCROW"), "debit", pay["amount_usd"]),
            (ledger.account(conn, "PLATFORM:CASH_PSP"), "credit", pay["amount_usd"]),
        ])
        _transition(conn, order_id, "refunded", "settlement", {"payment_id": str(pay["id"])})


# ---------------------------------------------------------------- steps
def step_lock(order_id, ctx: Ctx):
    with tx() as conn:
        o = _load(conn, order_id, lock=True)
        if o["status"] != "paid":
            return CONTINUE
        if _is_frozen(conn, o["batch_id"]):
            fail_and_refund(conn, order_id, "batch frozen before lock", ctx.chain)
            return CONTINUE
        conn.execute("UPDATE serial_allocations SET status = 'locked' WHERE order_id = %s AND status = 'reserved'", (order_id,))
        if o["lane"] in TOKEN_LANES:
            series = _series(conn, o["batch_id"])
            units = _units(o, series)
            # A real chain adapter would write a pending row here, submit, then confirm in a second transaction.
            t = ctx.chain.lock(series["token_id"], order_id, units)
            conn.execute("""INSERT INTO token_transactions (id, token_series_id, order_id, tx_type, units, tx_hash, block_number, status)
                            VALUES (%s, %s, %s, 'lock', %s, %s, %s, 'confirmed')""",
                         (uuid.uuid4(), series["id"], order_id, units, t.hash, t.block))
        _transition(conn, order_id, "locked", "settlement", {"serial_from": o["alloc"]["serial_from"], "serial_to": o["alloc"]["serial_to"]})
    return CONTINUE


def step_request(order_id, ctx: Ctx):
    with tx() as conn:
        o = _load(conn, order_id, lock=True)
        if o["status"] != "locked":
            return CONTINUE
        a = o["alloc"]
        conn.execute("""INSERT INTO registry_events (id, registry_id, batch_id, order_id, event_type, serial_from, serial_to, observed_at)
                        VALUES (%s, %s, %s, %s, 'retire_request', %s, %s, now())""",
                     (uuid.uuid4(), o["registry_id"], o["batch_id"], order_id, a["serial_from"], a["serial_to"]))
        _transition(conn, order_id, "retire_requested", "settlement")
    return CONTINUE


def _verify(ret, o) -> list[str]:
    """Compare what the registry's own record says against what we asked for."""
    a = o["alloc"]
    problems = []
    if ret is None:
        return ["registry has no record of this retirement"]
    if ret.status != "retired":
        problems.append(f"status is {ret.status}")
    if ret.beneficiary.strip() != o["beneficiary_name"].strip():
        problems.append(f"beneficiary is '{ret.beneficiary}', expected '{o['beneficiary_name']}'")
    if (ret.serial_from, ret.serial_to) != (a["serial_from"], a["serial_to"]):
        problems.append("serial range differs from the allocation")
    if ret.quantity != int(o["qty_t"]):
        problems.append(f"quantity is {ret.quantity}, expected {int(o['qty_t'])}")
    return problems


def step_retire(order_id, ctx: Ctx):
    with tx() as conn:
        o = _load(conn, order_id)
    if o["status"] != "retire_requested":
        return CONTINUE
    a, ref = o["alloc"], str(order_id)

    ret = ctx.registry.find_by_client_ref(ref)           # a retry may find the work already done
    if ret is None:
        try:
            ret = ctx.registry.retire(o["account_ref"], a["serial_from"], a["serial_to"], o["beneficiary_name"],
                                      o["retirement_reason"] or "Voluntary retirement", ref)
        except RegistryRejected as e:
            with tx() as conn:
                fail_and_refund(conn, order_id, f"registry rejected the retirement: {e}", ctx.chain)
            return CONTINUE
        except RegistryTimeout:
            # Indeterminate. Look before acting: refunding a retirement that happened would lose the buyer's credit.
            ret = ctx.registry.find_by_client_ref(ref)
            if ret is None:
                if ctx.registry.available(o["account_ref"], a["serial_from"], a["serial_to"]) == int(o["qty_t"]):
                    with tx() as conn:
                        fail_and_refund(conn, order_id, "registry timeout; serials confirmed still available", ctx.chain)
                    return CONTINUE
                _manual_review(order_id, "registry timeout and serial state unclear", {})
                return HALT

    public = ctx.registry.get_retirement(ret.ref)         # read the registry's record, not our own response
    problems = _verify(public, o)
    if problems:
        _manual_review(order_id, "retirement does not match the order", {"problems": problems, "registry_ref": ret.ref})
        return HALT                                       # funds stay in escrow until a person decides

    with tx() as conn:
        conn.execute("""INSERT INTO registry_events (id, registry_id, batch_id, order_id, event_type, serial_from, serial_to,
                                                     registry_ref, evidence_url, observed_at)
                        VALUES (%s, %s, %s, %s, 'retire_verified', %s, %s, %s, %s, now())""",
                     (uuid.uuid4(), o["registry_id"], o["batch_id"], order_id, a["serial_from"], a["serial_to"],
                      public.ref, f"mock-registry://retirements/{public.ref}"))
        conn.execute("UPDATE serial_allocations SET status = 'retired' WHERE order_id = %s AND status = 'locked'", (order_id,))
        _transition(conn, order_id, "retire_verified", "settlement", {"registry_ref": public.ref})
    return CONTINUE


def step_after_verify(order_id, ctx: Ctx):
    """Token lane burns the locked tokens now that the registry retirement is confirmed. Retire-first goes straight on."""
    with tx() as conn:
        o = _load(conn, order_id, lock=True)
        if o["status"] != "retire_verified":
            return CONTINUE
        if o["lane"] not in TOKEN_LANES:
            return _certificate(conn, o, ctx)
        series = _series(conn, o["batch_id"])
        units = _units(o, series)
        ev = one(conn, "SELECT registry_ref FROM registry_events WHERE order_id = %s AND event_type = 'retire_verified'", (order_id,))
        t = ctx.chain.burn(series["token_id"], order_id, units, registry_ref=ev["registry_ref"] if ev else None)
        conn.execute("UPDATE token_series SET burned_units = burned_units + %s WHERE id = %s", (units, series["id"]))
        conn.execute("""INSERT INTO token_transactions (id, token_series_id, order_id, tx_type, units, tx_hash, block_number, status)
                        VALUES (%s, %s, %s, 'burn', %s, %s, %s, 'confirmed')""",
                     (uuid.uuid4(), series["id"], order_id, units, t.hash, t.block))
        _transition(conn, order_id, "burned", "settlement", {"tx_hash": t.hash})
    return CONTINUE


def step_certificate(order_id, ctx: Ctx):
    with tx() as conn:
        o = _load(conn, order_id, lock=True)
        if o["status"] != "burned":
            return CONTINUE
        return _certificate(conn, o, ctx)


def _certificate(conn, o, ctx: Ctx):
    order_id = o["id"]
    ev = one(conn, "SELECT * FROM registry_events WHERE order_id = %s AND event_type = 'retire_verified'", (order_id,))
    ret = ctx.registry.get_retirement(ev["registry_ref"])
    a = one(conn, "SELECT * FROM serial_allocations WHERE order_id = %s AND status = 'retired'", (order_id,))
    path, sha = certificate.render({
        "order_id": str(order_id), "beneficiary": o["beneficiary_name"], "qty_t": o["qty_t"],
        "project": o["project_name"], "vintage": o["vintage_year"], "registry": o["registry_name"],
        "serial_from": a["serial_from"], "serial_to": a["serial_to"], "retirement_ref": ev["registry_ref"],
        "retired_at": ret.retired_at, "reason": o["retirement_reason"]})
    token_id, t = ctx.chain.issue_certificate(order_id, o["beneficiary_name"], sha, registry_ref=ev["registry_ref"])
    chain_row = one(conn, "SELECT id FROM chains ORDER BY id LIMIT 1")
    conn.execute("""INSERT INTO certificates (id, order_id, retirement_event_id, beneficiary_name, chain_id,
                                              soulbound_token_id, tx_hash, pdf_sha256)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                 (uuid.uuid4(), order_id, ev["id"], o["beneficiary_name"], chain_row["id"] if chain_row else None,
                  token_id, t.hash, sha))
    _transition(conn, order_id, "certificate_issued", "settlement", {"pdf_sha256": sha})
    return CONTINUE


def step_release(order_id, ctx: Ctx):
    """Release escrow: seller is credited net of commission, platform books both fees. Sandbox payout is instant."""
    with tx() as conn:
        o = _load(conn, order_id, lock=True)
        if o["status"] != "certificate_issued":
            return CONTINUE
        fees = {r["fee_type"]: r["amount_usd"] for r in all_(conn, "SELECT fee_type::text AS fee_type, amount_usd FROM order_fees WHERE order_id = %s", (order_id,))}
        total = o["total_usd"]
        buyer_fee, commission = fees.get("buyer_service_fee", 0), fees.get("seller_commission", 0)
        seller_net = total - buyer_fee - commission
        escrow = ledger.account(conn, "PLATFORM:ESCROW")
        payable = ledger.seller_payable(conn, o["seller_org_id"])
        cash = ledger.account(conn, "PLATFORM:CASH_PSP")
        ledger.post(conn, order_id, "Release escrow after verified retirement", [
            (escrow, "debit", total),
            (payable, "credit", seller_net),
            (ledger.account(conn, "PLATFORM:REV_BUYER_FEE"), "credit", buyer_fee),
            (ledger.account(conn, "PLATFORM:REV_COMMISSION"), "credit", commission),
        ])
        conn.execute("UPDATE escrow_holds SET status = 'released', closed_at = now() WHERE order_id = %s", (order_id,))
        conn.execute("""INSERT INTO payouts (id, order_id, seller_org_id, amount_usd, status, provider_ref, paid_at)
                        VALUES (%s, %s, %s, %s, 'paid', %s, now())""",
                     (uuid.uuid4(), order_id, o["seller_org_id"], seller_net, f"payout_{uuid.uuid4().hex[:12]}"))
        ledger.post(conn, order_id, "Payout to seller", [(payable, "debit", seller_net), (cash, "credit", seller_net)])
        _transition(conn, order_id, "released", "settlement", {"seller_net": str(seller_net)})
    return CONTINUE


STEPS = {
    "paid": step_lock,
    "locked": step_request,
    "retire_requested": step_retire,
    "retire_verified": step_after_verify,
    "burned": step_certificate,
    "certificate_issued": step_release,
}


def settle(order_id, ctx: Ctx) -> dict:
    """Run the saga from wherever the order is. Safe to call again after a crash or a halt."""
    for _ in range(12):
        with tx() as conn:
            status = one(conn, "SELECT status::text AS s FROM orders WHERE id = %s", (order_id,))["s"]
        step = STEPS.get(status)
        if step is None:
            if status in ("released", "refunded"):
                with tx() as conn:
                    programme.finalize(conn, order_id, status, ctx)    # no-op unless pledges rode on this order
            return {"status": status, "halted": False}
        if step(order_id, ctx) == HALT:
            return {"status": status, "halted": True}
    raise RuntimeError("settlement did not converge")
