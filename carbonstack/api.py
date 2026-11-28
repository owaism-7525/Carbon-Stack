"""HTTP API. Run: uvicorn carbonstack.api:app"""
import hashlib
import json
import os
from contextlib import asynccontextmanager
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import psycopg.errors
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config, ledger, market, programme, reconcile, seed as seed_mod, settlement
from .chain import SimulatedChain, make_chain
from .db import all_, init_schema, one, truncate_all, tx
from .registry import FAIL_MODES, MockRegistry


def _plain(x):
    if isinstance(x, dict):
        return {k: _plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_plain(v) for v in x]
    if isinstance(x, (Decimal, UUID)):
        return str(x)
    if isinstance(x, (datetime, date)):
        return x.isoformat()
    return x


def ok(payload, status=200):
    return JSONResponse(_plain(payload), status_code=status)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.registry = MockRegistry()
    app.state.chain = make_chain()
    if os.environ.get("RESET_ON_START", "1") == "1":     # the mock registry lives in memory, so DB and registry reset together
        with tx() as conn:
            conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
            init_schema(conn)
            app.state.ids = seed_mod.seed(conn, app.state.registry, app.state.chain)
    yield


app = FastAPI(title="CarbonStack sandbox API", version="0.1", lifespan=lifespan)


def actor(x_api_key: str = Header(...)) -> dict:
    with tx() as conn:
        row = one(conn, "SELECT org_id, scope FROM api_keys WHERE key_hash = %s AND revoked_at IS NULL",
                  (hashlib.sha256(x_api_key.encode()).hexdigest(),))
    if not row:
        raise HTTPException(401, "invalid API key")
    return row


def admin(a: dict = Depends(actor)) -> dict:
    if a["scope"] != "admin":
        raise HTTPException(403, "admin key required")
    return a


@app.exception_handler(market.MarketError)
async def market_error(_, exc: market.MarketError):
    return ok({"error": str(exc)}, exc.status)


def ctx() -> settlement.Ctx:
    return settlement.Ctx(registry=app.state.registry, chain=app.state.chain)


class QuoteIn(BaseModel):
    listing_id: UUID
    qty_t: Decimal


class OrderIn(BaseModel):
    quote_id: UUID
    beneficiary_name: str
    retirement_reason: str | None = None


class PayIn(BaseModel):
    method: str = "card"
    sandbox_outcome: str = "succeeded"


class ProgrammeIn(BaseModel):
    name: str
    accept_terms: bool = False
    window_days: int | None = None


class TopupIn(BaseModel):
    listing_id: UUID


class SweepIn(BaseModel):
    as_of: datetime | None = None


class PledgeIn(BaseModel):
    listing_id: UUID
    pledger_ref: str
    pledger_name: str
    qty_t: Decimal


class FailIn(BaseModel):
    mode: str


@app.get("/health")
def health():
    return {"ok": True, "sandbox": config.SANDBOX}


UI_DIR = Path(__file__).resolve().parent.parent / "ui"


@app.get("/", include_in_schema=False)
def ui_index():
    return FileResponse(UI_DIR / "index.html")


@app.get("/policy")
def policy():
    with tx() as conn:
        return ok(all_(conn, "SELECT country_code, sell_token_lane, sell_retire_first, buy_allowed, authorization_required, authorization_ref, basis, reviewed_on FROM country_policy ORDER BY country_code"))


@app.get("/gate")
def gate(host: str, lane: str, buyer: str):
    if lane not in ("token_allowed", "retire_first", "registry_token"):
        raise HTTPException(400, "lane must be token_allowed, retire_first or registry_token")
    with tx() as conn:
        return ok(market.explain_country_gate(conn, host.upper(), lane, buyer.upper()))


@app.get("/market/summary")
def market_summary():
    f = Path(config.ROOT) / "data" / "market_summary.json"
    if not f.exists():
        raise HTTPException(404, "run scripts/build_market_summary.py")
    return JSONResponse(json.loads(f.read_text()))


@app.get("/chain")
def chain_info():
    c = app.state.chain
    live = hasattr(c, "live_supply")
    with tx() as conn:
        series = all_(conn, """SELECT s.token_id, s.contract_address, s.minted_units, s.burned_units, p.name AS project, b.vintage_year, b.serial_from, b.serial_to,
                                      r.name AS registry, r.consent_status::text AS consent_status, r.consent_ref
                               FROM token_series s JOIN credit_batches b ON b.id = s.batch_id JOIN projects p ON p.id = b.project_id
                               JOIN registries r ON r.id = p.registry_id""")
    for s in series:
        if live:
            on = c.series(s["token_id"])
            s["onchain"] = {"custodyUnits": on["custodyUnits"], "minted": on["minted"], "burned": on["burned"], "liveSupply": c.live_supply(s["token_id"])}
    return ok({"name": c.name, "chain_id": c.chain_id, "explorer_url": getattr(c, "explorer_url", None), "simulated": not live,
               "contracts": ({"credit": c.credit_address, "certificate": c.cert_address, "anchor": c.anchor_address} if live else None),
               "series": series})


@app.get("/chain/transactions")
def chain_transactions():
    with tx() as conn:
        txs = all_(conn, """SELECT 'token ' || t.tx_type::text AS kind, t.units, t.tx_hash, t.block_number, t.order_id, t.created_at
                            FROM token_transactions t ORDER BY t.created_at DESC LIMIT 40""")
        certs = all_(conn, "SELECT 'certificate' AS kind, NULL AS units, tx_hash, NULL AS block_number, order_id, issued_at AS created_at FROM certificates ORDER BY issued_at DESC LIMIT 20")
        runs = all_(conn, "SELECT 'reconciliation anchor' AS kind, NULL AS units, anchor_tx_hash AS tx_hash, NULL AS block_number, NULL AS order_id, created_at FROM reconciliation_runs WHERE anchor_tx_hash IS NOT NULL ORDER BY created_at DESC LIMIT 10")
    rows = sorted(txs + certs + runs, key=lambda r: r["created_at"], reverse=True)[:50]
    return ok(rows)


@app.get("/listings")
def listings():
    with tx() as conn:
        return ok(market.list_listings(conn))


@app.post("/quotes")
def quote(body: QuoteIn, a: dict = Depends(actor)):
    with tx() as conn:
        return ok(market.create_quote(conn, a["org_id"], body.listing_id, body.qty_t), 201)


@app.post("/orders")
def create_order(body: OrderIn, idempotency_key: str = Header(...), a: dict = Depends(actor)):
    try:
        with tx() as conn:
            order = market.create_order(conn, body.quote_id, a["org_id"], body.beneficiary_name, body.retirement_reason, idempotency_key)
    except psycopg.errors.UniqueViolation:               # two identical requests raced; return the winner
        with tx() as conn:
            order = {**one(conn, "SELECT * FROM orders WHERE idempotency_key = %s", (idempotency_key,)), "replayed": True}
    return ok(order, 200 if order.get("replayed") else 201)


def _own_order(conn, order_id, a):
    o = one(conn, "SELECT * FROM orders WHERE id = %s", (order_id,))
    if not o or (a["scope"] != "admin" and o["buyer_org_id"] != a["org_id"]):
        raise HTTPException(404, "order not found")
    return o


@app.post("/orders/{order_id}/pay")
def pay(order_id: UUID, body: PayIn, a: dict = Depends(actor)):
    with tx() as conn:
        result = market.pay_order(conn, order_id, a["org_id"], body.method, body.sandbox_outcome)
    if result["payment_status"] == "succeeded":
        result["settlement"] = settlement.settle(order_id, ctx())    # a background worker in production
    return ok(result)


@app.get("/orders/{order_id}")
def get_order(order_id: UUID, a: dict = Depends(actor)):
    with tx() as conn:
        o = _own_order(conn, order_id, a)
        o["allocation"] = one(conn, "SELECT serial_from, serial_to, qty_t, status::text AS status FROM serial_allocations WHERE order_id = %s ORDER BY created_at DESC", (order_id,))
        o["certificate"] = one(conn, "SELECT soulbound_token_id, tx_hash, pdf_sha256, issued_at FROM certificates WHERE order_id = %s", (order_id,))
        o["events"] = all_(conn, "SELECT from_status::text AS from_status, to_status::text AS to_status, actor, detail, created_at FROM order_events WHERE order_id = %s ORDER BY id", (order_id,))
        return ok(o)


@app.post("/programmes")
def create_programme(body: ProgrammeIn, a: dict = Depends(actor)):
    with tx() as conn:
        return ok(programme.create_programme(conn, a["org_id"], body.name, body.accept_terms, body.window_days), 201)


@app.post("/programmes/{programme_id}/pledges")
def create_pledge(programme_id: UUID, body: PledgeIn, idempotency_key: str = Header(...), a: dict = Depends(actor)):
    """Fractions allowed here only (smallest step: config.PLEDGE_STEP_T). Retires nothing until pledges add up to whole tonnes."""
    res = programme.submit_pledge(ctx(), a["org_id"], programme_id, body.listing_id, body.pledger_ref, body.pledger_name,
                                  body.qty_t, idempotency_key)
    return ok(res, 200 if res["pledge"].get("replayed") else 201)


@app.get("/programmes/{programme_id}")
def get_programme(programme_id: UUID, a: dict = Depends(actor)):
    with tx() as conn:
        p = programme._programme(conn, programme_id, a["org_id"])
        return ok({**p, **programme.status(conn, a["org_id"], programme_id)})


@app.post("/programmes/{programme_id}/topup")
def topup(programme_id: UUID, body: TopupIn, idempotency_key: str = Header(...), a: dict = Depends(actor)):
    """Sponsor funds the gap to the next whole tonne itself. Never automatic."""
    return ok(programme.topup(ctx(), a["org_id"], programme_id, body.listing_id, idempotency_key), 201)


@app.get("/programmes/{programme_id}/notices")
def get_notices(programme_id: UUID, a: dict = Depends(actor)):
    with tx() as conn:
        return ok(programme.notices(conn, a["org_id"], programme_id))


@app.get("/certificates/{pledge_id}")
def verify_certificate(pledge_id: UUID):
    """Public. No customer names. Shows the registry reference and that the shares never exceed the retirement."""
    with tx() as conn:
        return ok(programme.verify(conn, pledge_id))


@app.post("/admin/programmes/sweep")
def sweep(body: SweepIn, _: dict = Depends(admin)):
    """Daily job. `as_of` advances the clock and is honoured in sandbox only."""
    now = body.as_of if (body.as_of and config.SANDBOX) else None
    return ok(programme.sweep(ctx(), now))


@app.get("/pledges/{pledge_id}/certificate")
def get_pledge_certificate(pledge_id: UUID, a: dict = Depends(actor)):
    with tx() as conn:
        row = one(conn, """SELECT pp.status::text AS status FROM programme_pledges pp
                           JOIN programme_accounts pa ON pa.id = pp.programme_id
                           WHERE pp.id = %s AND pa.sponsor_org_id = %s""", (pledge_id, a["org_id"]))
    path = Path(config.CERT_DIR) / f"{pledge_id}.pdf"
    if not row or row["status"] != "covered" or not path.exists():
        raise HTTPException(404, "certificate not issued yet")
    return FileResponse(path, media_type="application/pdf")


@app.get("/orders/{order_id}/certificate")
def get_certificate(order_id: UUID, a: dict = Depends(actor)):
    with tx() as conn:
        _own_order(conn, order_id, a)
    path = Path(config.CERT_DIR) / f"{order_id}.pdf"
    if not path.exists():
        raise HTTPException(404, "certificate not issued yet")
    return FileResponse(path, media_type="application/pdf")


@app.post("/admin/reconcile")
def run_reconciliation(_: dict = Depends(admin)):
    with tx() as conn:
        return ok(reconcile.run(conn, ctx()))


@app.get("/admin/ledger/trial-balance")
def trial_balance(_: dict = Depends(admin)):
    with tx() as conn:
        return ok(ledger.trial_balance(conn))


@app.post("/admin/orders/expire-stale")
def expire(_: dict = Depends(admin)):
    with tx() as conn:
        return ok({"expired": market.expire_stale_orders(conn)})


@app.post("/admin/sandbox/registry/fail-next")
def fail_next(body: FailIn, _: dict = Depends(admin)):
    if not config.SANDBOX:
        raise HTTPException(404)
    if body.mode not in FAIL_MODES:
        raise HTTPException(422, f"mode must be one of {sorted(FAIL_MODES)}")
    app.state.registry.fail_next(body.mode)
    return {"armed": body.mode}


@app.post("/admin/orders/{order_id}/resume")
def resume(order_id: UUID, _: dict = Depends(admin)):
    return ok(settlement.settle(order_id, ctx()))
