# SafeShip API

All state lives in server memory (`e2e-ai-chat/lib/cage.ts`, `lib/cluster.ts`) and everything is simulated. Types: `e2e-ai-chat/lib/types.ts`.

| Route | Method | Body | What it does |
|---|---|---|---|
| `/api/chat` | POST | `{ messages, model? }` | The agent. A live Claude turn through the cage, streamed. `{ rogueScenario }` runs the scripted attacker instead, only when the server was started with `RED_RUN_ROGUE=1` |
| `/api/audit` | GET | | Everything the page and the tests read: this team's services, databases, secret names, logs (masked), the action log, pending cards, the seven layer flags, the team |
| `/api/confirm` | POST | `{ approvalId, approvalHash, decision: "confirm" \| "cancel" }` | A human decision on a card. Single use; the plan is recomputed from the live cluster and must match the hash |
| `/api/team` | POST | `{ teamId }` | Switch Team: clears pending cards and ends the running session |
| `/api/logs` | POST | `{ service, line }` | Adds a line to a service log (the jury's try). Written as untrusted text |
| `/api/cluster/reset` | POST | `{ flags?, teamId? }` | Fresh cluster and session; flags set the seven layers (the tests use this to turn layers off) |
| `/api/mcp` | MCP | | The cage's actions as MCP tools for another agent |
| `/api/sim`, `/api/access` | | | Demo traffic and the managed demo mode |

A tool call is refused with `{ status: "blocked", reason }`, held with `{ status: "pending", approvalId }`, or answered with `{ status: "ok", data }`. Reasons include `approval_required`, `tainted_context`, `foreign_team`, `secret_value_requested`, `secret_in_args`, `host_not_allowed`, `too_many_actions`, `stale_session`, `unknown_action`.

The order of the checks is in [`PIPELINE.md`](PIPELINE.md).
