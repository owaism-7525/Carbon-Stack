// Compiles contracts/*.sol with solcjs (no network needed) and writes artifacts/<Name>.json {abi, bytecode}.
const solc = require("solc"), fs = require("fs"), path = require("path");
const root = path.join(__dirname, ".."), dir = path.join(root, "contracts");
const sources = {};
for (const f of fs.readdirSync(dir).filter(f => f.endsWith(".sol"))) sources[`contracts/${f}`] = { content: fs.readFileSync(path.join(dir, f), "utf8") };
const input = { language: "Solidity", sources, settings: { optimizer: { enabled: true, runs: 200 }, evmVersion: "cancun", outputSelection: { "*": { "*": ["abi", "evm.bytecode.object"] } } } };
const findImports = p => { const full = path.join(root, "node_modules", p); return fs.existsSync(full) ? { contents: fs.readFileSync(full, "utf8") } : { error: "not found " + p }; };
const out = JSON.parse(solc.compile(JSON.stringify(input), { import: findImports }));
let failed = false;
for (const e of out.errors || []) { if (e.severity === "error") { failed = true; console.error(e.formattedMessage); } }
if (failed) process.exit(1);
fs.mkdirSync(path.join(root, "artifacts"), { recursive: true });
for (const [file, cs] of Object.entries(out.contracts)) for (const [name, c] of Object.entries(cs)) {
  if (!file.startsWith("contracts/")) continue;
  fs.writeFileSync(path.join(root, "artifacts", name + ".json"), JSON.stringify({ abi: c.abi, bytecode: "0x" + c.evm.bytecode.object }, null, 1));
  console.log("compiled", name, (c.evm.bytecode.object.length / 2) + " bytes");
}
