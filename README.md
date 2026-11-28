# CarbonStack: vertical slice

One purchase, from quote to certificate, against a mock registry, on the real 41-table schema. Includes the
failure paths that decide whether money and credits stay consistent. Three routes share one back end:

- **Route A, retire first.** The registry retires the credit, then an on-chain certificate is issued. No token. Used for registries that do not allow tokens (modelled on Gold Standard).
- **Route B, registry-issued token, burn only.** The registry issued the token itself (modelled on native tokens at ICR or Puro.earth). The platform receives it, locks it per order, burns it after the registry retirement is confirmed. The platform never mints. Demonstrated on the simulated chain; the EVM adapter has no registry-issued token contract yet.
- **Route C, platform-minted token with registry consent.** The `CarbonCredit` contract mints only with a registry attestation that carries a written consent reference, and never above attested custody.

## What is real and what is not

| Part | Status |
|---|---|
| Postgres schema (41 tables), double-entry ledger, append-only audit tables | Real. Rules enforced in the database (`db/constraints.sql`), not only in Python |
| Order state machine (`transition_order`, trigger blocks direct status updates) | Real |
| Serial reservation, oversell protection, idempotency keys | Real, tested with concurrent threads |
| Settlement, refund, timeout recovery, manual-review halt | Real code |
| Reconciliation (registry custody, token supply, Merkle root) | Real logic |
| Certificate PDF | Real file, stamped SANDBOX |
| Registry | **Mock.** In-memory, modelled on retire-first and token-allowed registries. No Verra, Gold Standard or ICR connection |
| Blockchain | **Two adapters.** Simulated chain (`sim:` hashes) for fast tests and Route B. Real EVM adapter (`carbonstack/chain_web3.py`) drives three Solidity contracts, tested on a local node. **Not deployed to Base Sepolia yet** |
| Smart contracts | Real, three contracts (`CarbonCredit`, `RetirementCertificate`, `ReconciliationAnchor`), 12 passing tests on a local node |
| Route B (registry-issued tokens) | Real logic and tests on the simulated chain; no EVM contract for registry-issued tokens |
| Payments | **Sandbox.** No PSP, no real money |
| Worker | Settlement runs inline after payment. A production system needs a queue and retries |

## Run

    pip install -r requirements.txt
    export DATABASE_URL=postgresql://postgres:<your-password>@localhost:5432/carbonstack
    python demo.py                                  # narrated run of both lanes and the failure cases
    jupyter notebook demo.ipynb                     # same walkthrough as a notebook (needs pandas, jupyter)
    uvicorn carbonstack.api:app                     # REST API, resets and seeds the DB on start
    cp .env.example .env                            # then set your own POSTGRES_PASSWORD in .env
    docker compose up                               # Postgres + API together

Sandbox API keys: `demo-buyer-key`, `demo-buyer2-key`, `demo-admin-key` (header `X-API-Key`).
Orders need an `Idempotency-Key` header. `POST /admin/sandbox/registry/fail-next {"mode": "reject"}` makes the
next retirement fail (`reject`, `timeout_before_retire`, `timeout_after_retire`, `wrong_beneficiary`).

## Tests

    pytest

Starts a throwaway Postgres 16 itself (needs the server binaries and root for `su postgres`), or set
`TEST_DATABASE_URL` to an empty database. Run `cd chain && npm ci` first: without it the on-chain tests are skipped and pytest reports fewer than 90. 90 backend tests (plus 12 contract tests, see below): all three routes, refund, timeout-after-retire recovery, wrong beneficiary, crash resume,
oversell race, 8 concurrent orders never sharing a serial, database rules, programme pledges, API.

## Programme accounts (fractions, API only)

A registry retirement has one beneficiary and whole tonnes, so two customers cannot each retire 0.5 t of the same tonne.
We do not claim a fractional retirement exists. A sponsor (a bank) opens a programme and its customers fund a retirement in
pieces through the partner API (0.01 t steps). When the pledges add up to whole tonnes, the platform buys them through the
normal order flow **in the sponsor's name**. Only the sponsor holds the retirement claim.

Rules:

- **Contribution receipt, not a claim.** Each customer gets a receipt: "You contributed 0.30 t toward the 1.00 t retirement recorded by [Registry] for [Sponsor] (ref, serials). Only [Sponsor] holds this retirement claim. This receipt is not a registry record and is not an offset or retirement claim by you. It cannot be resold or separately claimed. Verify: [URL]."
- **90-day expiry** (sponsor can set 7 to 365 days at creation). Every pledge shows its expiry date. The daily sweep covers first, flags pledges as stranded 30 days before expiry and writes a sponsor notice, then refunds the rest in one batch to the sponsor's settlement account with a per-customer list. No roll-forward. A price-blocked purchase does not pause expiry.
- **Top-up is optional and never automatic.** The sponsor can fund the gap to the next whole tonne in its own name.
- **Shares never exceed the retirement.** A database trigger refuses it, and the public verify endpoint shows the sum.
- **Sponsor terms** must be accepted when the programme is created (sponsor refunds its own customers, does not describe customers as having offset, checks registry rules, does not double count).
- The sweep and the cover step both lock the programme row, so a pledge is never refunded while it is being bought.

    POST /programmes                      {"name", "accept_terms": true, "window_days": 90}
    POST /programmes/{id}/pledges         {"listing_id", "pledger_ref", "pledger_name", "qty_t": "0.3"}   (Idempotency-Key)
    POST /programmes/{id}/topup           {"listing_id"}   (Idempotency-Key)  sponsor funds the gap
    GET  /programmes/{id}                 pledges with expiry, stranded flags, how much more each listing needs
    GET  /programmes/{id}/notices         stranded warnings and refund batches
    GET  /pledges/{id}/certificate        receipt PDF (sponsor)
    GET  /certificates/{pledge_id}        PUBLIC verify: registry ref, shares total vs retired, no customer names
    POST /admin/programmes/sweep          {"as_of": optional, sandbox only}

What to say if an examiner asks: "We don't claim a fractional retirement exists. Registries retire whole tonnes for one beneficiary.
We offer verifiable fractional funding of one, and prove shares never exceed the tonne. We are not a verifier, and the chain is not our trust anchor.
The registry is. Our value is the allocation and expiry ledger, which the registry doesn't provide. A mock registry and sandbox payments mean the demo
proves the logic, not legal custody of money."

## Known gaps

- Units: 1 token = 1 tonne. Direct orders are whole tonnes (registries retire whole tonnes for one beneficiary; Carbonmark's public API page says most credit classes retire from 0.001 t and some only in whole tonnes, which we have not verified in production).
- Fractions exist only as **programme pledges** through the partner API, down to 0.01 t (`PLEDGE_STEP_T`). Direct orders are whole tonnes on every channel. Customers' pledge payments are ledger-only in the sandbox, and customer identity is whatever the sponsor sends (no customer KYC here).
- If the ask price changes between pledge and cover, the cover is blocked and the pledges stay held. Cent rounding across many small pledges is absorbed in a `ROUNDING` ledger account.
- Holding customer money may need a licence in a real jurisdiction. Disclosed, not solved.
- Price can drift between pledge and purchase (cover is blocked, pledge still expires). Refunds go only to the sponsor, because customers have no KYC here.
- A registry's terms may not allow a retirement funded by many contributors, and a bank could double count it in ESG reporting. Both are sponsor-terms items, not enforced.
- Freezes block a whole batch, not a serial range.
- Real registry adapters, a real chain contract and a real PSP are not built.
- Reconciliation reports a mismatch while an order is held for manual review. That is intended.

## Data and demo notebook

`demo.ipynb` runs the retire-first and token routes, the failure cases, programme pledges, reconciliation, then the fee model (section 8) and the market data analysis (section 9). Run it from this folder with `DATABASE_URL` set.

- `data/verra_retirements_2018_to_2026-11-25.csv`: 30,410 public Verra retirement records (25 Jan 2018 to 25 Nov 2026) with our sector and project-type classification columns.
- `data/sector_quality.csv`: per-sector summary used for the market slide (median retirement size and quality-label shares).

Demo fee schedule: 0% seller commission, 4% buyer service fee (`carbonstack/seed.py`).

## Prototype: marketplace with on-chain tokens (Base Sepolia, dummy data)

Academic scope: dummy data, mock registry, test network. Production would add a real registry API, real KYC and payments, an audit and legal sign-off.

Model (tokenize and sync): the registry holds the real credit in custody. The registry's API signer attests the custody amount; the attestation carries the registry's written consent reference (modelled on the consent Verra and Gold Standard would have to give; sandbox value `SANDBOX-CONSENT-001`). The `CarbonCredit` contract (ERC-1155, 1 token = 1 tonne) refuses to mint without a consent reference and mints at most the attested amount; it can mint in several steps, but the total never exceeds the attested custody and each step needs a fresh attestation. The platform mints here, which is acceptable on a testnet with dummy data; in production it is allowed only where the registry has consented. To retire, the platform locks tokens, the registry retires the serials through its API, then the contract burns the locked tokens and stores the registry's retirement reference. A non-transferable certificate (ERC-5192) records the retirement, and each reconciliation Merkle root is anchored on-chain. Tokens cannot be sent to outside wallets.

    chain/contracts/CarbonCredit.sol, RetirementCertificate.sol, ReconciliationAnchor.sol
    carbonstack/chain_web3.py        same interface as the simulator, drives the contracts
    ui/index.html                    marketplace page, served at http://localhost:8000/

Run everything locally (no wallet needed):

    cd chain && npm ci && npm test                  # compiles with solcjs, starts its own local node, runs 12 contract tests
    cd chain && npm run node                        # terminal 1: local test chain
    cd chain && node scripts/deploy.js local        # terminal 2: deploy, writes chain/deployments/local.env
    set -a; . chain/deployments/local.env; set +a
    export DATABASE_URL=postgresql://postgres:<your-password>@localhost:5432/carbonstack
    uvicorn carbonstack.api:app                     # open http://localhost:8000/

Deploy to Base Sepolia (public test network):

1. Make a NEW throwaway wallet (for example in MetaMask). Never use a wallet that holds real money.
2. Get free Base Sepolia test ETH from a faucet (search "Base Sepolia faucet") and send it to that wallet.
3. `cd chain && export PRIVATE_KEY=0x<throwaway key> && node scripts/deploy.js base-sepolia`
4. `set -a; . chain/deployments/base-sepolia.env; set +a` then start the API as above. The page now links every transaction to sepolia.basescan.org.

Notes: each API restart reseeds dummy data and mints a new token series (costs a little test ETH). Set `RESET_ON_START=0` to keep data across restarts. `ATTESTOR_PRIVATE_KEY` stands in for the registry's API signing key. Tests: `pytest` (90 tests, the on-chain ones run against a local node).
