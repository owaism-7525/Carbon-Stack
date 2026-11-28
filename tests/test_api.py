"""The HTTP surface: auth, idempotency header, the full purchase over REST, and the refund case."""
import pytest
from fastapi.testclient import TestClient

from carbonstack import api
from carbonstack.seed import DEMO_KEYS

BUYER = {"X-API-Key": DEMO_KEYS["buyer"]}
BUYER2 = {"X-API-Key": DEMO_KEYS["buyer2"]}
ADMIN = {"X-API-Key": DEMO_KEYS["admin"]}


@pytest.fixture
def client(world):
    api.app.state.registry, api.app.state.chain, api.app.state.ids = world.registry, world.chain, world.ids
    return TestClient(api.app)                      # not used as a context manager, so lifespan (DB reset) does not run


def buy(client, listing, qty, key, headers=BUYER):
    q = client.post("/quotes", json={"listing_id": listing, "qty_t": qty}, headers=headers)
    assert q.status_code == 201, q.text
    o = client.post("/orders", json={"quote_id": q.json()["quote_id"], "beneficiary_name": "Acme GmbH", "retirement_reason": "Scope 3"},
                    headers={**headers, "Idempotency-Key": key})
    return q.json(), o


def test_health_and_listings_are_public(client):
    assert client.get("/health").status_code == 200
    rows = client.get("/listings").json()
    assert len(rows) == 3                                  # one listing per route: A, B, C
    assert {r["lane"] for r in rows} == {"retire_first", "registry_token", "token_allowed"}


def test_missing_or_bad_key_rejected(client, world):
    lid = str(world.ids["rice"]["listing_id"])
    assert client.post("/quotes", json={"listing_id": lid, "qty_t": 1}).status_code == 422
    assert client.post("/quotes", json={"listing_id": lid, "qty_t": 1}, headers={"X-API-Key": "nope"}).status_code in (401, 403)


def test_full_purchase_over_rest(client, world):
    lid = str(world.ids["rice"]["listing_id"])
    q, o = buy(client, lid, 2, "api-1")
    assert o.status_code == 201
    oid = o.json()["id"]

    paid = client.post(f"/orders/{oid}/pay", json={"method": "card"}, headers=BUYER)
    assert paid.status_code == 200 and paid.json()["settlement"]["status"] == "released"

    got = client.get(f"/orders/{oid}", headers=BUYER).json()
    assert got["status"] == "released"
    assert got["allocation"]["status"] == "retired" and got["certificate"]["pdf_sha256"]
    assert [e["to_status"] for e in got["events"]][-1] == "released"

    pdf = client.get(f"/orders/{oid}/certificate", headers=BUYER)
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"

    tb = client.get("/admin/ledger/trial-balance", headers=ADMIN)
    assert tb.status_code == 200
    assert client.get("/admin/ledger/trial-balance", headers=BUYER).status_code in (401, 403)


def test_replayed_idempotency_key_returns_same_order(client, world):
    lid = str(world.ids["rice"]["listing_id"])
    q, first = buy(client, lid, 1, "dup")
    second = client.post("/orders", json={"quote_id": q["quote_id"], "beneficiary_name": "Acme GmbH", "retirement_reason": "Scope 3"},
                         headers={**BUYER, "Idempotency-Key": "dup"})
    assert second.status_code == 200 and second.json()["id"] == first.json()["id"]


def test_registry_rejection_over_rest_refunds_buyer(client, world):
    assert client.post("/admin/sandbox/registry/fail-next", json={"mode": "reject"}, headers=ADMIN).status_code == 200
    lid = str(world.ids["rice"]["listing_id"])
    _, o = buy(client, lid, 3, "api-fail")
    oid = o.json()["id"]
    paid = client.post(f"/orders/{oid}/pay", json={}, headers=BUYER)
    assert paid.json()["settlement"]["status"] == "refunded"
    got = client.get(f"/orders/{oid}", headers=BUYER).json()
    assert got["status"] == "refunded" and got["certificate"] is None
    assert client.get(f"/orders/{oid}/certificate", headers=BUYER).status_code == 404


def test_other_buyer_cannot_see_order(client, world):
    _, o = buy(client, str(world.ids["rice"]["listing_id"]), 1, "mine")
    assert client.get(f"/orders/{o.json()['id']}", headers=BUYER2).status_code == 404


def test_validation_errors_map_to_4xx(client, world):
    lid = str(world.ids["rice"]["listing_id"])
    r = client.post("/quotes", json={"listing_id": lid, "qty_t": "1.5"}, headers=BUYER)
    assert r.status_code == 422
    r = client.post("/quotes", json={"listing_id": str(world.ids["forest"]["listing_id"]), "qty_t": 999999}, headers=BUYER)
    assert r.status_code == 409


def test_reconcile_endpoint(client, world):
    r = client.post("/admin/reconcile", headers=ADMIN)
    assert r.status_code == 200 and r.json()["status"] == "balanced"


def test_programme_over_rest_fractions_make_one_retirement(client, world):
    lid = str(world.ids["rice"]["listing_id"])
    prog = client.post("/programmes", json={"name": "Bank Green Programme", "accept_terms": True}, headers=BUYER)
    assert prog.status_code == 201
    pid = prog.json()["id"]

    def pledge(ref, qty, key):
        return client.post(f"/programmes/{pid}/pledges",
                           json={"listing_id": lid, "pledger_ref": ref, "pledger_name": f"Customer {ref}", "qty_t": qty},
                           headers={**BUYER, "Idempotency-Key": key})

    first = pledge("c1", "0.3", "p1")
    assert first.status_code == 201 and first.json()["cover"]["covered"] is False
    second = pledge("c2", "0.7", "p2")
    assert second.json()["cover"]["settlement"]["status"] == "released"

    summary = client.get(f"/programmes/{pid}", headers=BUYER).json()
    assert [p["status"] for p in summary["pledges"]] == ["covered", "covered"]
    assert float(summary["pledged_not_yet_retired_t"]) == 0 and summary["waiting"] == []

    cert = client.get(f"/pledges/{second.json()['pledge']['id']}/certificate", headers=BUYER)
    assert cert.status_code == 200 and cert.content[:4] == b"%PDF"
    assert client.get(f"/programmes/{pid}", headers=BUYER2).status_code == 404

    assert pledge("c3", "0.005", "p3").status_code == 422                     # below the 0.01 t step
    assert pledge("c2", "0.7", "p2").status_code == 200                      # same key replays, no second charge


def test_programme_terms_expiry_verify_and_sweep_over_rest(client, world):
    from datetime import datetime, timedelta, timezone
    lid = str(world.ids["rice"]["listing_id"])
    assert client.post("/programmes", json={"name": "P"}, headers=BUYER).status_code == 422 or \
        client.post("/programmes", json={"name": "P"}, headers=BUYER).status_code == 400   # terms not accepted
    prog = client.post("/programmes", json={"name": "P", "accept_terms": True, "window_days": 30}, headers=BUYER).json()
    h = {**BUYER, "Idempotency-Key": "k1"}
    r = client.post(f"/programmes/{prog['id']}/pledges", json={"listing_id": lid, "pledger_ref": "c1", "pledger_name": "Aisha", "qty_t": "0.3"}, headers=h)
    assert r.status_code == 201

    assert client.post("/admin/programmes/sweep", json={}, headers=BUYER).status_code in (401, 403)
    gap = client.post(f"/programmes/{prog['id']}/topup", json={"listing_id": lid}, headers={**BUYER, "Idempotency-Key": "k2"})
    assert gap.status_code == 201 and gap.json()["cover"]["covered"]
    pid = r.json()["pledge"]["id"]
    v = client.get(f"/certificates/{pid}")                      # public: no key
    assert v.status_code == 200 and "Aisha" not in v.text and v.json()["within_retirement"]

    # a second, unmatched pledge expires and is refunded by the admin sweep
    client.post(f"/programmes/{prog['id']}/pledges", json={"listing_id": lid, "pledger_ref": "c2", "pledger_name": "Bilal", "qty_t": "0.2"},
                headers={**BUYER, "Idempotency-Key": "k3"})
    as_of = (datetime.now(timezone.utc) + timedelta(days=31)).isoformat()
    s = client.post("/admin/programmes/sweep", json={"as_of": as_of}, headers=ADMIN)
    assert s.status_code == 200 and len(s.json()["refund_batches"]) == 1
    kinds = [n["kind"] for n in client.get(f"/programmes/{prog['id']}/notices", headers=BUYER).json()]
    assert "refund_batch" in kinds
