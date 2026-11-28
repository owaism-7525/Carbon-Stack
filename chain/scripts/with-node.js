// Starts a local hardhat node, waits for it, runs the given command, stops the node.
const { spawn, spawnSync } = require("child_process");
const node = spawn("npx", ["hardhat", "node", "--port", "8545"], { stdio: "ignore", cwd: __dirname + "/..", shell: process.platform === "win32" });
const wait = async () => { for (let i = 0; i < 60; i++) { try { const r = await fetch("http://127.0.0.1:8545", { method: "POST", headers: { "content-type": "application/json" }, body: '{"jsonrpc":"2.0","method":"eth_chainId","params":[],"id":1}' }); if (r.ok) return; } catch {} await new Promise(r => setTimeout(r, 500)); } throw new Error("node did not start"); };
wait().then(() => { const r = spawnSync(process.argv[2], process.argv.slice(3), { stdio: "inherit", cwd: __dirname + "/..", shell: process.platform === "win32" }); node.kill(); process.exit(r.status ?? 1); }).catch(e => { console.error(e); node.kill(); process.exit(1); });
