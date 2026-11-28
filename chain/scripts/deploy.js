// Deploys the three contracts and writes chain/deployments/<network>.json.
//   node scripts/deploy.js local          (needs `npm run node` running; creates fresh random keys, funded by the node)
//   node scripts/deploy.js base-sepolia   (needs PRIVATE_KEY of a funded THROWAWAY wallet; optional ATTESTOR_PRIVATE_KEY, RPC_URL)
const { ethers } = require("ethers"), fs = require("fs"), path = require("path");
const art = n => JSON.parse(fs.readFileSync(path.join(__dirname, "..", "artifacts", n + ".json")));
const NETS = {
  local: { name: "local hardhat", chainId: 31337, rpc: "http://127.0.0.1:8545", explorer: null, fundFromNode: true },
  "base-sepolia": { name: "Base Sepolia (testnet)", chainId: 84532, rpc: process.env.RPC_URL || "https://sepolia.base.org", explorer: "https://sepolia.basescan.org" },
};
(async () => {
  const net = NETS[process.argv[2]]; if (!net) throw new Error("usage: deploy.js local|base-sepolia");
  const provider = new ethers.JsonRpcProvider(net.rpc, net.chainId);
  let key = process.env.PRIVATE_KEY;
  if (!key && net.fundFromNode) {
    // No key in the code: make a fresh deployer and fund it from the local node's own unlocked account.
    key = ethers.Wallet.createRandom().privateKey;
    const funder = await provider.getSigner(0);
    await (await funder.sendTransaction({ to: new ethers.Wallet(key).address, value: ethers.parseEther("10") })).wait();
  }
  if (!key) throw new Error("set PRIVATE_KEY to a funded throwaway wallet");
  const attestorKey = process.env.ATTESTOR_PRIVATE_KEY || ethers.Wallet.createRandom().privateKey;
  const wallet = new ethers.Wallet(key, provider), attestor = new ethers.Wallet(attestorKey);
  const bal = await provider.getBalance(wallet.address);
  console.log(`network ${net.name}  deployer ${wallet.address}  balance ${ethers.formatEther(bal)} ETH`);
  if (bal === 0n) throw new Error("deployer has no test ETH: use a Base Sepolia faucet first");
  let nonce = await provider.getTransactionCount(wallet.address, "pending");
  const dep = async (n, ...a) => { const f = new ethers.ContractFactory(art(n).abi, art(n).bytecode, wallet); const c = await f.deploy(...a, { nonce: nonce++ }); await c.waitForDeployment(); const addr = await c.getAddress(); console.log(" ", n, addr); return addr; };
  const credit = await dep("CarbonCredit", wallet.address, wallet.address, attestor.address);
  const certificate = await dep("RetirementCertificate", wallet.address);
  const anchor = await dep("ReconciliationAnchor", wallet.address);
  const out = { name: net.name, chainId: net.chainId, rpc: net.rpc, explorer: net.explorer, deployer: wallet.address, attestor: attestor.address,
    contracts: { credit, certificate, anchor }, deployedAt: new Date().toISOString() };
  fs.mkdirSync(path.join(__dirname, "..", "deployments"), { recursive: true });
  const file = path.join(__dirname, "..", "deployments", process.argv[2] + ".json");
  fs.writeFileSync(file, JSON.stringify(out, null, 2));
  fs.writeFileSync(path.join(__dirname, "..", "deployments", process.argv[2] + ".env"),
    `# THROWAWAY TESTNET KEYS. Never reuse for real funds.\nCHAIN=web3\nCHAIN_DEPLOYMENT=${file}\nCHAIN_RPC_URL=${net.rpc}\nOPERATOR_PRIVATE_KEY=${key}\nATTESTOR_PRIVATE_KEY=${attestorKey}\n`);
  console.log("wrote", file);
  if (net.explorer) console.log(`view: ${net.explorer}/address/${credit}`);
})().catch(e => { console.error(e.message); process.exit(1); });
