"""Daily reconciliation. Does the registry hold what we think it holds, and does the token supply match?"""
import hashlib
import uuid
from datetime import date
from decimal import Decimal

from .db import one, all_


def merkle_root(leaves: list[str]) -> str:
    level = sorted(hashlib.sha256(x.encode()).hexdigest() for x in leaves) or [hashlib.sha256(b"").hexdigest()]
    while len(level) > 1:
        if len(level) % 2:
            level.append(level[-1])
        level = [hashlib.sha256((level[i] + level[i + 1]).encode()).hexdigest() for i in range(0, len(level), 2)]
    return "0x" + level[0]


def run(conn, ctx, run_date: date | None = None) -> dict:
    run_date = run_date or date.today()
    items, leaves = [], []
    batches = all_(conn, """SELECT b.*, ra.account_ref FROM credit_batches b
                            JOIN registry_accounts ra ON ra.id = b.registry_account_id ORDER BY b.id""")
    for b in batches:
        retired = one(conn, "SELECT COALESCE(SUM(qty_t), 0) AS t FROM serial_allocations WHERE batch_id = %s AND status = 'retired'", (b["id"],))["t"]
        expected = b["quantity_t"] - retired                      # what should still sit in custody
        observed = Decimal(ctx.registry.available(b["account_ref"], b["serial_from"], b["serial_to"]))
        items.append((b["id"], "registry_custody", expected, observed))
        series = one(conn, "SELECT * FROM token_series WHERE batch_id = %s", (b["id"],))
        if series:
            supply = Decimal(series["minted_units"] - series["burned_units"])
            items.append((b["id"], "token_supply", expected, supply))

    mismatches = sum(1 for _, _, e, o in items if e != o)
    for bid, kind, e, o in items:
        leaves.append(f"{bid}|{kind}|{e}|{o}")
    root = merkle_root(leaves)
    anchor = ctx.chain.anchor(root, mismatches)

    locked_t = sum((o for _, k, _, o in items if k == "registry_custody"), Decimal(0))
    supply_t = sum((o for _, k, _, o in items if k == "token_supply"), Decimal(0))
    status = "balanced" if mismatches == 0 else "mismatch"

    old = one(conn, "SELECT id FROM reconciliation_runs WHERE run_date = %s", (run_date,))
    if old:
        conn.execute("DELETE FROM reconciliation_items WHERE run_id = %s", (old["id"],))
        conn.execute("DELETE FROM reconciliation_runs WHERE id = %s", (old["id"],))
    run_id = uuid.uuid4()
    conn.execute("""INSERT INTO reconciliation_runs (id, run_date, status, locked_t, token_supply_t, mismatch_count, merkle_root, anchor_tx_hash)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                 (run_id, run_date, status, locked_t, supply_t, mismatches, root, anchor.hash))
    for bid, kind, e, o in items:
        conn.execute("""INSERT INTO reconciliation_items (id, run_id, batch_id, expected_t, observed_t, diff_t, status, check_type)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                     (uuid.uuid4(), run_id, bid, e, o, o - e, "balanced" if e == o else "mismatch", kind))
    return {"run_id": run_id, "run_date": run_date, "status": status, "mismatch_count": mismatches,
            "locked_t": locked_t, "token_supply_t": supply_t, "merkle_root": root, "anchor_tx_hash": anchor.hash,
            "items": [{"batch_id": b, "check": k, "expected_t": e, "observed_t": o} for b, k, e, o in items]}
