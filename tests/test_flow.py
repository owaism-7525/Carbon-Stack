"""End-to-end settlement: both lanes, refund, and the awkward registry failures."""
from decimal import Decimal

import pytest

from carbonstack import settlement
from carbonstack.db import all_, tx
from tests.conftest import place_order, q1, statuses, trial


def total_net_debit() -> Decimal:
    return sum(r["net_debit"] for r in trial().values())


def test_retire_first_happy_path(world):
    o, q = place_order(world, "rice", 1)
    result = settlement.settle(o["id"], world.ctx)

    assert result == {"status": "released", "halted": False}
    assert statuses(o["id"]) == ["paid", "locked", "retire_requested", "retire_verified", "certificate_issued", "released"]

    a = q1("SELECT * FROM serial_allocations WHERE order_id = %s", (o["id"],))
    assert (a["serial_from"], a["serial_to"], a["status"]) == ("DEMO-GS3785-2022-000001", "DEMO-GS3785-2022-000001", "retired")
    rice = world.ids["rice"]
    assert world.registry.available("MOCK-GS-CUSTODY-1", "DEMO-GS3785-2022-000001", "DEMO-GS3785-2022-046714") == 46713

    cert = q1("SELECT * FROM certificates WHERE order_id = %s", (o["id"],))
    assert cert and len(cert["pdf_sha256"]) == 64
    assert (world_cert := (world_cert_path(o["id"]))).exists()
    assert q1("SELECT COUNT(*) AS n FROM token_series WHERE batch_id = %s", (rice["batch_id"],))["n"] == 0   # no token in this lane

    # 1 t at 29.00: buyer fee 4% = 1.16, buyer pays 30.16, seller fee 0%, seller nets 29.00, platform keeps 1.16
    assert q["total_usd"] == Decimal("30.16")
    tb = trial()
    assert tb["PLATFORM:ESCROW"]["net_debit"] == 0
    assert tb["PLATFORM:CASH_PSP"]["net_debit"] == Decimal("1.16")
    assert tb[f"SELLER_PAYABLE:{world.ids['seller_rice']}"]["net_debit"] == 0
    assert tb["PLATFORM:REV_BUYER_FEE"]["credit"] == Decimal("1.16")
    assert "PLATFORM:REV_COMMISSION" not in tb or tb["PLATFORM:REV_COMMISSION"]["credit"] == 0   # seller fee is 0%
    assert total_net_debit() == 0
    assert q1("SELECT amount_usd FROM payouts WHERE order_id = %s", (o["id"],))["amount_usd"] == Decimal("29.00")


def world_cert_path(order_id):
    from carbonstack import config
    return config.CERT_DIR / f"{order_id}.pdf"


def test_token_lane_happy_path(world):
    o, _ = place_order(world, "forest", 10)
    assert settlement.settle(o["id"], world.ctx)["status"] == "released"
    assert statuses(o["id"]) == ["paid", "locked", "retire_requested", "retire_verified", "burned", "certificate_issued", "released"]

    series = q1("SELECT * FROM token_series WHERE batch_id = %s", (world.ids["forest"]["batch_id"],))
    assert series["minted_units"] == 5000 and series["burned_units"] == 10      # 1 token = 1 tonne
    kinds = q1("SELECT array_agg(tx_type::text ORDER BY created_at) AS k FROM token_transactions WHERE order_id = %s", (o["id"],))["k"]
    assert kinds == ["lock", "burn"]
    assert total_net_debit() == 0


def test_registry_rejects_and_buyer_is_refunded(world):
    world.registry.fail_next("reject")
    o, q = place_order(world, "rice", 3)
    assert settlement.settle(o["id"], world.ctx) == {"status": "refunded", "halted": False}

    assert statuses(o["id"]) == ["paid", "locked", "retire_requested", "failed", "refunded"]
    assert q1("SELECT status::text AS s FROM serial_allocations WHERE order_id = %s", (o["id"],))["s"] == "released"
    assert q1("SELECT available_t FROM listings WHERE id = %s", (world.ids["rice"]["listing_id"],))["available_t"] == 46714
    assert q1("SELECT status::text AS s FROM payments WHERE order_id = %s", (o["id"],))["s"] == "refunded"
    assert q1("SELECT status::text AS s FROM escrow_holds WHERE order_id = %s", (o["id"],))["s"] == "refunded"
    assert q1("SELECT COUNT(*) AS n FROM certificates WHERE order_id = %s", (o["id"],))["n"] == 0
    assert world.registry.available("MOCK-GS-CUSTODY-1", "DEMO-GS3785-2022-000001", "DEMO-GS3785-2022-046714") == 46714

    tb = trial()                                       # everything nets back to zero, platform earned nothing
    assert tb["PLATFORM:ESCROW"]["net_debit"] == 0 and tb["PLATFORM:CASH_PSP"]["net_debit"] == 0
    assert "PLATFORM:REV_COMMISSION" not in tb or tb["PLATFORM:REV_COMMISSION"]["credit"] == 0


def test_token_lane_refund_unlocks_tokens(world):
    world.registry.fail_next("reject")
    o, _ = place_order(world, "forest", 5)
    assert settlement.settle(o["id"], world.ctx)["status"] == "refunded"
    kinds = q1("SELECT array_agg(tx_type::text ORDER BY created_at) AS k FROM token_transactions WHERE order_id = %s", (o["id"],))["k"]
    assert kinds == ["lock", "unlock"]
    assert q1("SELECT burned_units FROM token_series WHERE batch_id = %s", (world.ids["forest"]["batch_id"],))["burned_units"] == 0


def test_timeout_after_registry_retired_does_not_refund(world):
    """The registry did the work but the reply was lost. Refunding here would lose the buyer's credit."""
    world.registry.fail_next("timeout_after_retire")
    o, _ = place_order(world, "rice", 2)
    assert settlement.settle(o["id"], world.ctx)["status"] == "released"
    assert "failed" not in statuses(o["id"])
    assert world.registry.available("MOCK-GS-CUSTODY-1", "DEMO-GS3785-2022-000001", "DEMO-GS3785-2022-046714") == 46712   # retired once, not twice


def test_timeout_before_registry_acted_refunds(world):
    world.registry.fail_next("timeout_before_retire")
    o, _ = place_order(world, "rice", 2)
    assert settlement.settle(o["id"], world.ctx)["status"] == "refunded"
    assert world.registry.available("MOCK-GS-CUSTODY-1", "DEMO-GS3785-2022-000001", "DEMO-GS3785-2022-046714") == 46714


def test_wrong_beneficiary_is_held_for_a_person(world):
    world.registry.fail_next("wrong_beneficiary")
    o, _ = place_order(world, "rice", 1)
    assert settlement.settle(o["id"], world.ctx) == {"status": "retire_requested", "halted": True}

    assert q1("SELECT status::text AS s FROM escrow_holds WHERE order_id = %s", (o["id"],))["s"] == "held"   # money stays put
    assert q1("SELECT status::text AS s FROM serial_allocations WHERE order_id = %s", (o["id"],))["s"] == "locked"
    assert q1("SELECT COUNT(*) AS n FROM certificates WHERE order_id = %s", (o["id"],))["n"] == 0
    review = q1("SELECT detail FROM audit_logs WHERE action = 'manual_review_required' AND entity_id = %s", (o["id"],))
    assert "UNKNOWN HOLDER" in str(review["detail"])

    settlement.settle(o["id"], world.ctx)              # running again must not spam the review queue
    assert q1("SELECT COUNT(*) AS n FROM audit_logs WHERE action = 'manual_review_required'")["n"] == 1


def test_crash_between_registry_call_and_database_write(world):
    """Registry retired the serials, then we crashed. Resume must reuse that retirement, not retire again."""
    o, _ = place_order(world, "rice", 4)
    settlement.step_lock(o["id"], world.ctx)
    settlement.step_request(o["id"], world.ctx)
    a = q1("SELECT * FROM serial_allocations WHERE order_id = %s", (o["id"],))
    world.registry.retire("MOCK-GS-CUSTODY-1", a["serial_from"], a["serial_to"], "Acme GmbH", "Scope 3 offset", str(o["id"]))
    # ... crash happens here. A fresh worker picks the order up:
    assert settlement.settle(o["id"], world.ctx)["status"] == "released"
    assert world.registry.available("MOCK-GS-CUSTODY-1", "DEMO-GS3785-2022-000001", "DEMO-GS3785-2022-046714") == 46710


def test_batch_frozen_between_payment_and_lock_refunds(world):
    o, _ = place_order(world, "rice", 1)
    with tx() as conn:
        conn.execute("INSERT INTO freezes (id, batch_id, reason, created_by) VALUES (gen_random_uuid(), %s, 'registry notice', %s)",
                     (world.ids["rice"]["batch_id"], world.ids["admin_user"]))
    assert settlement.settle(o["id"], world.ctx)["status"] == "refunded"
    assert world.registry.available("MOCK-GS-CUSTODY-1", "DEMO-GS3785-2022-000001", "DEMO-GS3785-2022-046714") == 46714
