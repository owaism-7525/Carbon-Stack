"""Narrated run of the vertical slice. Needs DATABASE_URL (see README). Resets the database."""
import uuid

from carbonstack import config, market, programme, reconcile, seed, settlement
from carbonstack.chain import SimulatedChain
from carbonstack.db import all_, init_schema, one, tx
from carbonstack.registry import MockRegistry
from carbonstack.settlement import Ctx

registry, chain = MockRegistry(), SimulatedChain()
ctx = Ctx(registry, chain)


def say(t=""):
    print(t)


def order(ids, listing, qty, beneficiary):
    org = ids["buyer"]
    with tx() as c:
        q = market.create_quote(c, org, ids[listing]["listing_id"], qty)
    with tx() as c:
        o = market.create_order(c, q["quote_id"], org, beneficiary, "Scope 3 offset", uuid.uuid4().hex)
    with tx() as c:
        market.pay_order(c, o["id"], org, "card")
    return o, q


def trail(oid):
    with tx() as c:
        return " -> ".join(r["to_status"] for r in all_(c, "SELECT to_status::text AS to_status FROM order_events WHERE order_id=%s ORDER BY id", (oid,)))


def money(oid):
    with tx() as c:
        tb = {r["code"]: r["net_debit"] for r in __import__("carbonstack.ledger", fromlist=["x"]).trial_balance(c)}
    return {k.split(":")[-1][:12]: str(v) for k, v in tb.items() if v}


with tx() as c:
    c.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    init_schema(c)
    ids = seed.seed(c, registry, chain)

say("CarbonStack vertical slice (sandbox: mock registries, simulated chain, sandbox payments)\n")

say("1. Lane B, retire-first. Buyer pays for 2 t, registry retires the serials, certificate issued.")
o, q = order(ids, "rice", 2, "Acme GmbH")
say(f"   buyer pays {q['total_usd']} USD")
say(f"   result: {settlement.settle(o['id'], ctx)}")
say(f"   trail:  {trail(o['id'])}")
with tx() as c:
    a = one(c, "SELECT * FROM serial_allocations WHERE order_id=%s", (o["id"],))
    say(f"   serials {a['serial_from']} .. {a['serial_to']} are {a['status']}")

say("\n2. Lane A, token allowed. 10 t = 10 tokens (1 token = 1 tonne): locked, retired at the registry, burned.")
o, _ = order(ids, "forest", 10, "Acme GmbH")
say(f"   result: {settlement.settle(o['id'], ctx)}")
say(f"   trail:  {trail(o['id'])}")

say("\n3. Registry REJECTS the retirement. Buyer must get the money back, serials return to stock.")
registry.fail_next("reject")
o, q = order(ids, "rice", 3, "Acme GmbH")
say(f"   result: {settlement.settle(o['id'], ctx)}")
say(f"   trail:  {trail(o['id'])}")
with tx() as c:
    say(f"   payment: {one(c, 'SELECT status::text AS s FROM payments WHERE order_id=%s', (o['id'],))['s']}, "
        f"listing back to {one(c, 'SELECT available_t FROM listings WHERE id=%s', (ids['rice']['listing_id'],))['available_t']} t")

say("\n4. Registry retires but the reply is LOST. A refund here would lose the buyer's credit, so it must complete.")
registry.fail_next("timeout_after_retire")
o, _ = order(ids, "rice", 1, "Acme GmbH")
say(f"   result: {settlement.settle(o['id'], ctx)}")
say(f"   trail:  {trail(o['id'])}")

say("\n5. Registry retires for the WRONG beneficiary. Money stays in escrow, a person must decide.")
registry.fail_next("wrong_beneficiary")
o, _ = order(ids, "rice", 1, "Acme GmbH")
say(f"   result: {settlement.settle(o['id'], ctx)}")

say("\n6. Programme: a bank's customers pledge fractions through the API (0.3 t and 0.7 t). Nothing is retired until they add up to a whole tonne.")
with tx() as c:
    prog = programme.create_programme(c, ids["buyer"], "Demo Bank Green Programme", accept_terms=True)
for ref, name, qty in (("cust-1", "Aisha Khan", "0.3"), ("cust-2", "Bilal Ahmed", "0.7")):
    r = programme.submit_pledge(ctx, ids["buyer"], prog["id"], ids["rice"]["listing_id"], ref, name, qty, uuid.uuid4().hex)
    say(f"   {name} pledges {qty} t -> pledge {r['pledge']['status']}, whole-tonne order bought: {r['cover']['covered']}")
with tx() as c:
    ret = one(c, "SELECT beneficiary_name FROM orders WHERE idempotency_key LIKE 'programme-cover:%%'")
    say(f"   registry retirement is recorded under: {ret['beneficiary_name']} (one beneficiary, one whole tonne)")
    say(f"   each customer gets a share certificate pointing at that retirement: "
        f"{[x['pledger_name'] + ' ' + x['status'] for x in all_(c, 'SELECT pledger_name, status::text AS status FROM programme_pledges ORDER BY created_at')]}")

say("\n6b. A stranded fraction: Chen pledges 0.3 t and nobody else does. 90-day rule: warn at day 60, refund at day 90.")
from datetime import datetime, timedelta, timezone
r = programme.submit_pledge(ctx, ids["buyer"], prog["id"], ids["rice"]["listing_id"], "cust-3", "Chen Wei", "0.3", uuid.uuid4().hex)
t0 = datetime.now(timezone.utc)
rep = programme.sweep(ctx, t0 + timedelta(days=61))
say(f"   day 61: flagged stranded = {rep['stranded_flagged']}, sponsor notice written")
rep = programme.sweep(ctx, t0 + timedelta(days=91))
say(f"   day 91: refund batches = {[(b['pledges'], str(b['amount_usd'])) for b in rep['refund_batches']]} (one batch to the sponsor, per-customer list in the notice)")
with tx() as c:
    v = programme.verify(c, one(c, "SELECT id FROM programme_pledges WHERE status = 'covered' ORDER BY created_at LIMIT 1")["id"])
say(f"   public verify (no customer names): shares {v['shares_total_t']} t of {v['retired_t']} t retired, claim holder {v['claim_holder']}, registry ref {v['registry_retirement_ref']}")

say("\n7. Books and registry agree?")
with tx() as c:
    rec = reconcile.run(c, ctx)
    from carbonstack import ledger
    total = sum(r["net_debit"] for r in ledger.trial_balance(c))
say(f"   reconciliation: {rec['status']} ({rec['mismatch_count']} mismatches), root {rec['merkle_root'][:18]}..., anchor {rec['anchor_tx_hash'][:18]}...")
if rec["mismatch_count"]:
    say("   (expected: case 5 left serials retired at the registry for an order the platform is holding. That is exactly what reconciliation exists to surface.)")
say(f"   trial balance nets to {total} (debits equal credits)")
