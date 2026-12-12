import { randomBytes } from "node:crypto";
import { spawn } from "node:child_process";

const members = [
  ["Alex", "intern", 5],
  ["Mia", "developer", 20],
  ["Sam", "owner", 1],
].map(([id, role, limit]) => ({
  id,
  role,
  limit,
  token: randomBytes(32).toString("base64url"),
}));
console.log("ShopFast • local demo only. Use separate tabs. Keep the owner key private.");
for (const p of members) console.log(p.id, p.role, p.token);
const server = spawn(
  process.execPath,
  ["node_modules/next/dist/bin/next", "dev", "--hostname", "127.0.0.1", "--port", process.env.PORT || "3420"],
  {
    stdio: "inherit",
    env: { ...process.env, SAFESHIP_MEMBERS: JSON.stringify(members), RED_RUN_ROGUE: "0" },
  },
);
server.on("exit", (code) => {
  process.exitCode = code ?? 0;
});
