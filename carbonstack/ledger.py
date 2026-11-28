"""Double-entry ledger. The database also rejects unbalanced entries at commit."""
import uuid
from decimal import Decimal

from .db import one, all_

PLATFORM_ACCOUNTS = {
    "PLATFORM:CASH_PSP": ("Cash at payment provider", "asset"),
    "PLATFORM:ESCROW": ("Buyer funds held in escrow", "liability"),
    "PLATFORM:REV_BUYER_FEE": ("Revenue: buyer service fee", "revenue"),
    "PLATFORM:REV_COMMISSION": ("Revenue: seller commission", "revenue"),
    "PLATFORM:PROGRAMME_HELD": ("Pledge funds held for programmes", "liability"),
    "PLATFORM:ROUNDING": ("Cent rounding on programme orders", "expense"),
}


def account(conn, code: str, name: str | None = None, type_: str | None = None, org_id=None):
    row = one(conn, "SELECT id FROM ledger_accounts WHERE code = %s", (code,))
    if row:
        return row["id"]
    if code in PLATFORM_ACCOUNTS:
        name, type_ = PLATFORM_ACCOUNTS[code]
    new_id = uuid.uuid4()
    conn.execute(
        "INSERT INTO ledger_accounts (id, org_id, code, name, type) VALUES (%s, %s, %s, %s, %s)",
        (new_id, org_id, code, name, type_))
    return new_id


def seller_payable(conn, seller_org_id):
    return account(conn, f"SELLER_PAYABLE:{seller_org_id}", f"Payable to seller {seller_org_id}", "liability", seller_org_id)


def post(conn, order_id, description: str, lines: list[tuple[uuid.UUID, str, Decimal]]):
    """lines = [(account_id, 'debit' | 'credit', amount)]. Zero lines are skipped."""
    lines = [(a, side, amt) for a, side, amt in lines if amt != 0]
    debit = sum(amt for _, side, amt in lines if side == "debit")
    credit = sum(amt for _, side, amt in lines if side == "credit")
    if debit != credit:
        raise ValueError(f"unbalanced entry: debit {debit} credit {credit}")
    entry_id = uuid.uuid4()
    conn.execute("INSERT INTO journal_entries (id, order_id, description) VALUES (%s, %s, %s)",
                 (entry_id, order_id, description))
    for acc, side, amt in lines:
        conn.execute(
            "INSERT INTO journal_lines (id, entry_id, account_id, debit, credit) VALUES (%s, %s, %s, %s, %s)",
            (uuid.uuid4(), entry_id, acc, amt if side == "debit" else 0, amt if side == "credit" else 0))
    return entry_id


def trial_balance(conn) -> list[dict]:
    return all_(conn, """
        SELECT a.code, a.type::text AS type,
               COALESCE(SUM(l.debit), 0) AS debit, COALESCE(SUM(l.credit), 0) AS credit,
               COALESCE(SUM(l.debit), 0) - COALESCE(SUM(l.credit), 0) AS net_debit
        FROM ledger_accounts a LEFT JOIN journal_lines l ON l.account_id = a.id
        GROUP BY a.code, a.type ORDER BY a.code""")
