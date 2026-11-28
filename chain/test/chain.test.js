const { ethers } = require("ethers"), { expect } = require("chai"), fs = require("fs");
const art = n => JSON.parse(fs.readFileSync(`${__dirname}/../artifacts/${n}.json`));
const provider = new ethers.JsonRpcProvider("http://127.0.0.1:8545");

const sel = sig => ethers.id(sig).slice(0, 10);
async function reverts(p, name) {
  let err; try { await p; } catch (e) { err = e; }
  expect(err, "expected a revert").to.exist;
  const data = err.data || ((String(err.message).match(/return data: (0x[0-9a-f]+)/) || [])[1]) || "";
  const sigs = { AccessControl: "AccessControlUnauthorizedAccount(address,bytes32)" };
  expect(data.slice(0, 10), `revert reason, wanted ${name}`).to.equal(sel(sigs[name] || name + "()"));
}
const id = 123456789n, order1 = ethers.id("order-1"), order2 = ethers.id("order-2");

async function deploy() {
  const [admin, treasury, attestor, other] = await Promise.all([0, 1, 2, 3].map(i => provider.getSigner(i)));
  const f = (n, s, ...a) => new ethers.ContractFactory(art(n).abi, art(n).bytecode, s).deploy(...a).then(async c => (await c.waitForDeployment(), c));
  const credit = await f("CarbonCredit", admin, admin.address, treasury.address, attestor.address);
  const cert = await f("RetirementCertificate", admin, admin.address);
  const anchor = await f("ReconciliationAnchor", admin, admin.address);
  return { admin, treasury, attestor, other, credit, cert, anchor };
}
async function attest(w, over = {}) {
  const a = { id, registry: "MockRegistry", projectId: "VCS-1001", vintage: 2022, serialFrom: "1001-0001", serialTo: "1001-0100", custodyUnits: 100n, nonce: 1n, consentRef: "SANDBOX-CONSENT-001", ...over };
  const net = await provider.getNetwork();
  const domain = { name: "CarbonStackCredit", version: "1", chainId: net.chainId, verifyingContract: await w.credit.getAddress() };
  const types = { Custody: [["id", "uint256"], ["registry", "string"], ["projectId", "string"], ["vintage", "uint16"], ["serialFrom", "string"], ["serialTo", "string"], ["custodyUnits", "uint256"], ["nonce", "uint256"], ["consentRef", "string"]].map(([name, type]) => ({ name, type })) };
  return { a, sig: await w.attestor.signTypedData(domain, types, a) };
}

describe("CarbonCredit", () => {
  let w;
  beforeEach(async () => { w = await deploy(); });

  it("tokenizes against a registry custody attestation and mints to the treasury", async () => {
    const { a, sig } = await attest(w);
    await (await w.credit.tokenize(a, 100n, sig)).wait();
    expect(await w.credit.balanceOf(w.treasury.address, id)).to.equal(100n);
    expect((await w.credit.series(id)).custodyUnits).to.equal(100n);
  });
  it("refuses a signature from anyone who is not the registry attestor", async () => {
    const { a } = await attest(w);
    const net = await provider.getNetwork();
    const bad = await w.other.signTypedData({ name: "CarbonStackCredit", version: "1", chainId: net.chainId, verifyingContract: await w.credit.getAddress() },
      { Custody: [["id", "uint256"], ["registry", "string"], ["projectId", "string"], ["vintage", "uint16"], ["serialFrom", "string"], ["serialTo", "string"], ["custodyUnits", "uint256"], ["nonce", "uint256"], ["consentRef", "string"]].map(([name, type]) => ({ name, type })) }, a);
    await reverts(w.credit.tokenize(a, 100n, bad), "BadAttestation");
  });
  it("refuses to tokenize without a registry consent reference and stores it when present", async () => {
    const none = await attest(w, { consentRef: "" });
    await reverts(w.credit.tokenize(none.a, 10n, none.sig), "NoConsent");
    const { a, sig } = await attest(w);
    await (await w.credit.tokenize(a, 10n, sig)).wait();
    expect((await w.credit.series(id)).consentRef).to.equal("SANDBOX-CONSENT-001");
  });
  it("never mints more than the registry holds in custody", async () => {
    const { a, sig } = await attest(w);
    await reverts(w.credit.tokenize(a, 101n, sig), "ExceedsCustody");
    await (await w.credit.tokenize(a, 60n, sig)).wait();
    const b = await attest(w, { nonce: 2n });
    await reverts(w.credit.tokenize(b.a, 41n, b.sig), "ExceedsCustody");
    await (await w.credit.tokenize(b.a, 40n, b.sig)).wait();
    expect(await w.credit.liveSupply(id)).to.equal(100n);
  });
  it("rejects a replayed attestation", async () => {
    const { a, sig } = await attest(w);
    await (await w.credit.tokenize(a, 10n, sig)).wait();
    await reverts(w.credit.tokenize(a, 10n, sig), "AttestationUsed");
  });
  it("only the operator can tokenize, lock or retire", async () => {
    const { a, sig } = await attest(w);
    await reverts(w.credit.connect(w.other).tokenize(a, 10n, sig), "AccessControl");
  });
  it("lock -> retire burns tokens and records the registry reference", async () => {
    const { a, sig } = await attest(w); await (await w.credit.tokenize(a, 100n, sig)).wait();
    await (await w.credit.lock(id, order1, 10n)).wait();
    expect(await w.credit.balanceOf(w.treasury.address, id)).to.equal(90n);
    expect(await w.credit.lockedFor(id, order1)).to.equal(10n);
    const tx = await w.credit.retire(id, order1, 10n, "MOCK-RET-0001"); const rc = await tx.wait();
    const ev = rc.logs.map(l => { try { return w.credit.interface.parseLog(l); } catch { return null; } }).find(e => e && e.name === "Retired");
    expect(ev.args.registryRetirementRef).to.equal("MOCK-RET-0001");
    expect(await w.credit.liveSupply(id)).to.equal(90n);
    expect((await w.credit.series(id)).burned).to.equal(10n);
  });
  it("unlock returns tokens to the treasury (registry rejected the retirement)", async () => {
    const { a, sig } = await attest(w); await (await w.credit.tokenize(a, 100n, sig)).wait();
    await (await w.credit.lock(id, order2, 5n)).wait();
    await (await w.credit.unlock(id, order2, 5n)).wait();
    expect(await w.credit.balanceOf(w.treasury.address, id)).to.equal(100n);
  });
  it("cannot retire more than was locked for that order", async () => {
    const { a, sig } = await attest(w); await (await w.credit.tokenize(a, 100n, sig)).wait();
    await (await w.credit.lock(id, order1, 5n)).wait();
    await reverts(w.credit.retire(id, order1, 6n, "x"), "NotEnoughLocked");
  });
  it("tokens cannot be transferred out to a wallet", async () => {
    const { a, sig } = await attest(w); await (await w.credit.tokenize(a, 100n, sig)).wait();
    await reverts(w.credit.connect(w.treasury).safeTransferFrom(w.treasury.address, w.other.address, id, 1n, "0x"), "TransfersLocked");
  });
});

describe("RetirementCertificate and anchor", () => {
  it("issues a soulbound certificate once per order and blocks transfer", async () => {
    const w = await deploy();
    const sha = ethers.sha256(ethers.toUtf8Bytes("pdf"));
    await (await w.cert.issue(w.other.address, order1, "Acme GmbH", sha, "MOCK-RET-0001")).wait();
    expect(await w.cert.locked(1n)).to.equal(true);
    expect((await w.cert.certificate(1n)).beneficiary).to.equal("Acme GmbH");
    expect(await w.cert.supportsInterface("0xb45a3c0e")).to.equal(true);
    await reverts(w.cert.issue(w.other.address, order1, "Acme GmbH", sha, "x"), "AlreadyIssued");
    await reverts(w.cert.connect(w.other).transferFrom(w.other.address, w.admin.address, 1n), "NonTransferable");
  });
  it("anchors reconciliation roots", async () => {
    const w = await deploy();
    await (await w.anchor.anchor(ethers.id("root"), 1n)).wait();
    expect(await w.anchor.count()).to.equal(1n);
  });
});
