"""Programme accounts: half-tonne pledges, retired as whole tonnes under the sponsor's name."""
import uuid
from decimal import Decimal as D
from pathlib import Path

import psycopg
import pytest

from carbonstack import config, market, programme
from carbonstack.db import all_, tx
from tests.conftest import q1, trial

RICE_ALL = ("MOCK-GS-CUSTODY-1", "DEMO-GS3785-2022-000001", "DEMO-GS3785-2022-046714")


@pytest.fixture
def prog(world):
    with tx() as conn:
        return programme.create_programme(conn, world.ids["buyer"], "Demo Bank Green Programme", accept_terms=True)


def pledge(world, prog, qty, ref="cust-1", listing="rice", key=None, name=None):
    return programme.submit_pledge(world.ctx, world.ids["buyer"], prog["id"], world.ids[listing]["listing_id"],
                                   ref, name or f"Customer {ref}", qty, key or uuid.uuid4().hex)


def held() -> D:
    return trial().get("PLATFORM:PROGRAMME_HELD", {"credit": D(0), "debit": D(0)})["credit"] - \
           trial().get("PLATFORM:PROGRAMME_HELD", {"credit": D(0), "debit": D(0)})["debit"]


def test_one_half_tonne_retires_nothing(world, prog):
    r = pledge(world, prog, D("0.5"))
    assert r["pledge"]["status"] == "pledged" and not r["cover"]["covered"]
    assert world.registry.available(*RICE_ALL) == 46714                      # nothing touched at the registry
    assert q1("SELECT COUNT(*) AS n FROM orders")["n"] == 0
    assert held() == r["pledge"]["total_usd"]


def test_two_halves_become_one_retirement_under_the_sponsor(world, prog):
    a = pledge(world, prog, D("0.5"), "cust-1", name="Aisha Khan")
    b = pledge(world, prog, D("0.5"), "cust-2", name="Bilal Ahmed")
    assert b["cover"]["covered"] and b["cover"]["settlement"]["status"] == "released"

    assert world.registry.available(*RICE_ALL) == 46713                      # exactly 1 t retired, once
    order = q1("SELECT * FROM orders")
    assert order["qty_t"] == 1 and order["beneficiary_name"] == "Demo Buyer GmbH"
    ret = world.registry.get_retirement(q1("SELECT registry_ref FROM registry_events WHERE event_type = 'retire_verified'")["registry_ref"])
    assert ret.beneficiary == "Demo Buyer GmbH"                              # the registry names the sponsor, not the customers

    with tx() as conn:
        shares = all_(conn, "SELECT * FROM programme_pledges ORDER BY created_at")
    assert [s["status"] for s in shares] == ["covered", "covered"]
    for s in shares:
        assert s["retirement_event_id"] and len(s["share_pdf_sha256"]) == 64
        assert (Path(config.CERT_DIR) / f"{s['id']}.pdf").exists()
    assert held() == 0
    assert sum(r["net_debit"] for r in trial().values()) == 0


def test_pledges_must_add_to_whole_tonnes_before_anything_is_bought(world, prog):
    assert not pledge(world, prog, D("0.5"), "c1")["cover"]["covered"]
    assert not pledge(world, prog, D("1.0"), "c2")["cover"]["covered"]        # 1.5 t pooled: no whole-tonne prefix
    assert world.registry.available(*RICE_ALL) == 46714
    last = pledge(world, prog, D("0.5"), "c3")                                # 2.0 t pooled
    assert last["cover"]["covered"] and last["cover"]["tonnes"] == 2
    assert world.registry.available(*RICE_ALL) == 46712
    assert q1("SELECT COUNT(*) AS n FROM programme_pledges WHERE status = 'covered'")["n"] == 3


def test_leftover_half_stays_pledged_for_the_next_one(world, prog):
    pledge(world, prog, D("1.0"), "c1")                                       # whole tonne covers immediately
    assert world.registry.available(*RICE_ALL) == 46713
    r = pledge(world, prog, D("0.5"), "c2")
    assert r["pledge"]["status"] == "pledged"
    assert held() == r["pledge"]["total_usd"]                                  # only the open pledge is still held


@pytest.mark.parametrize("qty", ["0", "0.001", "0.005", "0.015", "-1"])
def test_pledges_below_the_step_or_off_the_step_are_rejected(world, prog, qty):
    with pytest.raises(market.Invalid):
        pledge(world, prog, D(qty))


def test_database_also_rejects_bad_pledge_quantity(world, prog):
    with pytest.raises(psycopg.Error):
        with tx() as conn:
            conn.execute("""INSERT INTO programme_pledges (id, programme_id, listing_id, pledger_ref, pledger_name, qty_t,
                            unit_price_usd, buyer_fee_usd, total_usd, idempotency_key)
                            VALUES (gen_random_uuid(), %s, %s, 'x', 'x', 0.005, 1, 0, 1, 'bad')""",
                         (prog["id"], world.ids["rice"]["listing_id"]))


@pytest.mark.parametrize("qty", ["0.3", "0.7", "0.01", "1.25"])
def test_direct_orders_reject_fractions_on_any_path(world, qty):
    with pytest.raises(market.Invalid):
        with tx() as conn:
            market.create_quote(conn, world.ids["buyer"], world.ids["rice"]["listing_id"], D(qty))


def test_fractions_through_the_partner_api_add_up(world, prog):
    a = pledge(world, prog, D("0.3"), "c1")
    assert not a["cover"]["covered"]
    b = pledge(world, prog, D("0.7"), "c2")
    assert b["cover"]["covered"] and b["cover"]["tonnes"] == 1
    assert world.registry.available(*RICE_ALL) == 46713


def test_one_hundred_tiny_pledges_still_cover_despite_cent_rounding(world, prog):
    last = None
    for i in range(100):
        last = pledge(world, prog, D("0.01"), f"c{i}")
    assert last["cover"]["covered"] and last["cover"]["settlement"]["status"] == "released"
    assert q1("SELECT COUNT(*) AS n FROM programme_pledges WHERE status = 'covered'")["n"] == 100
    assert held() == 0 and sum(r["net_debit"] for r in trial().values()) == 0


def test_status_says_how_much_more_is_needed(world, prog):
    pledge(world, prog, D("0.3"), "c1")
    with tx() as conn:
        s = programme.status(conn, world.ids["buyer"], prog["id"])
    assert s["pledged_not_yet_retired_t"] == D("0.3")
    assert s["waiting"][0]["needed_for_next_tonne_t"] == D("0.7")


def test_direct_buyers_still_whole_tonnes(world):
    with pytest.raises(market.Invalid):
        with tx() as conn:
            market.create_quote(conn, world.ids["buyer"], world.ids["rice"]["listing_id"], D("0.5"))


def test_registry_rejection_refunds_and_pledges_can_be_covered_again(world, prog):
    pledge(world, prog, D("0.5"), "c1")
    world.registry.fail_next("reject")
    r = pledge(world, prog, D("0.5"), "c2")
    assert r["cover"]["settlement"]["status"] == "refunded"

    with tx() as conn:
        rows = all_(conn, "SELECT status::text AS s, order_id FROM programme_pledges")
    assert [x["s"] for x in rows] == ["pledged", "pledged"] and all(x["order_id"] is None for x in rows)
    assert world.registry.available(*RICE_ALL) == 46714
    assert held() == q1("SELECT SUM(total_usd) AS t FROM programme_pledges")["t"]       # money is back in holding
    assert trial()["PLATFORM:ESCROW"]["net_debit"] == 0

    with tx() as conn:                                                           # retry the cover
        c = programme.cover(conn, world.ids["buyer"], prog["id"], world.ids["rice"]["listing_id"])
    assert c["covered"]
    from carbonstack import settlement
    assert settlement.settle(c["order_id"], world.ctx)["status"] == "released"
    assert q1("SELECT COUNT(*) AS n FROM programme_pledges WHERE status = 'covered'")["n"] == 2
    assert held() == 0 and sum(r["net_debit"] for r in trial().values()) == 0


def test_price_rise_blocks_cover_instead_of_undercharging(world, prog):
    pledge(world, prog, D("0.5"), "c1")
    with tx() as conn:
        conn.execute("UPDATE listings SET ask_price_usd = 35 WHERE id = %s", (world.ids["rice"]["listing_id"],))
    r = pledge(world, prog, D("0.5"), "c2")
    assert not r["cover"]["covered"] and "price moved" in r["cover"]["reason"]
    assert world.registry.available(*RICE_ALL) == 46714


def test_token_lane_programme_burns_whole_tonnes(world, prog):
    pledge(world, prog, D("0.5"), "c1", listing="forest")
    r = pledge(world, prog, D("0.5"), "c2", listing="forest")
    assert r["cover"]["settlement"]["status"] == "released"
    series = q1("SELECT * FROM token_series WHERE batch_id = %s", (world.ids["forest"]["batch_id"],))
    assert series["minted_units"] == 5000 and series["burned_units"] == 1      # one token = one tonne


def test_same_pledge_key_does_not_double_charge(world, prog):
    k = uuid.uuid4().hex
    a = pledge(world, prog, D("0.5"), "c1", key=k)
    b = pledge(world, prog, D("0.5"), "c1", key=k)
    assert b["pledge"]["id"] == a["pledge"]["id"]
    assert q1("SELECT COUNT(*) AS n FROM programme_pledges")["n"] == 1
    assert held() == a["pledge"]["total_usd"]


def test_other_org_cannot_use_my_programme(world, prog):
    with pytest.raises(market.NotFound):
        programme.submit_pledge(world.ctx, world.ids["buyer2"], prog["id"], world.ids["rice"]["listing_id"], "x", "X", D("0.5"), uuid.uuid4().hex)


def test_cannot_pledge_more_than_the_listing_can_cover(world, prog):
    with tx() as conn:
        conn.execute("UPDATE listings SET available_t = 1 WHERE id = %s", (world.ids["rice"]["listing_id"],))
    pledge(world, prog, D("0.5"), "c1")
    with pytest.raises(market.InsufficientInventory):
        pledge(world, prog, D("1.0"), "c2")                                    # 0.5 outstanding + 1.0 > 1
