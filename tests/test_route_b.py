"""Route B: the registry issues its own tokens; the platform receives, locks and burns them, and never mints."""
import pytest

from carbonstack import market, settlement
from carbonstack.db import tx
from tests.conftest import place_order, q1, statuses, trial


def test_registry_issued_tokens_are_received_not_minted(world):
    series = q1("SELECT * FROM token_series WHERE batch_id = %s", (world.ids["biochar"]["batch_id"],))
    assert series["minted_units"] == 800                                    # supply the registry issued; 1 token = 1 tonne
    kinds = [r["kind"] for r in world.chain.log if r.get("token_id") == series["token_id"]]
    assert kinds == ["registry_issue"]                                      # no 'mint' call from the platform
    tt = q1("SELECT array_agg(tx_type::text) AS k FROM token_transactions WHERE token_series_id = %s", (series["id"],))["k"]
    assert tt == ["receive"]


def test_route_b_needs_no_platform_consent(world):
    reg = q1("SELECT lane::text AS lane, consent_status::text AS consent FROM registries WHERE id = %s", (world.ids["registry_c"],))
    assert reg == {"lane": "registry_token", "consent": "none"}
    o, _ = place_order(world, "biochar", 5)                                 # a quote and an order succeed with consent = none
    assert o["id"] is not None


def test_route_b_happy_path_burns_after_registry_retirement(world):
    o, q = place_order(world, "biochar", 5)
    assert settlement.settle(o["id"], world.ctx)["status"] == "released"
    assert statuses(o["id"]) == ["paid", "locked", "retire_requested", "retire_verified", "burned", "certificate_issued", "released"]
    series = q1("SELECT * FROM token_series WHERE batch_id = %s", (world.ids["biochar"]["batch_id"],))
    assert series["minted_units"] == 800 and series["burned_units"] == 5
    kinds = q1("SELECT array_agg(tx_type::text ORDER BY created_at) AS k FROM token_transactions WHERE order_id = %s", (o["id"],))["k"]
    assert kinds == ["lock", "burn"]
    assert sum(r["net_debit"] for r in trial().values()) == 0


def test_route_b_registry_rejection_unlocks_tokens(world):
    world.registry.fail_next("reject")
    o, _ = place_order(world, "biochar", 3)
    settlement.settle(o["id"], world.ctx)
    kinds = q1("SELECT array_agg(tx_type::text ORDER BY created_at) AS k FROM token_transactions WHERE order_id = %s", (o["id"],))["k"]
    assert kinds == ["lock", "unlock"]
    series = q1("SELECT * FROM token_series WHERE batch_id = %s", (world.ids["biochar"]["batch_id"],))
    assert series["burned_units"] == 0


def test_platform_refuses_to_mint_registry_issued_batches(world):
    with pytest.raises(market.Invalid):
        with tx() as conn:
            market.tokenize_batch(conn, world.chain, world.ids["biochar"]["batch_id"], world.ids["chain_row"])


def test_receiving_twice_is_refused(world):
    with pytest.raises(market.Conflict):
        with tx() as conn:
            market.receive_registry_tokens(conn, world.chain, world.ids["biochar"]["batch_id"], world.ids["chain_row"])


def test_route_a_batches_cannot_receive_tokens(world):
    with pytest.raises(market.Invalid):
        with tx() as conn:
            market.receive_registry_tokens(conn, world.chain, world.ids["rice"]["batch_id"], world.ids["chain_row"])


def test_route_b_follows_the_token_lane_country_gate(world):
    with tx() as conn:
        conn.execute("UPDATE country_policy SET sell_token_lane = false WHERE country_code = 'KE'")
    with pytest.raises(market.Invalid):
        place_order(world, "biochar", 1)
