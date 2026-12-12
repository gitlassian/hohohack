# SafeShip over MCP: the same cage for other agents

With the app running, `http://localhost:3000/api/mcp` (Streamable HTTP) offers the cage's actions as MCP tools. Every call goes through `callTool()` in `lib/cage.ts` and shows up in the action log. Production deploys, production rollbacks and database deletions still wait for a human to confirm the card in the console.

All MCP calls count as one message until someone switches the team or resets the cluster: after a log read, or after 5 staging or production actions, further ones are refused. Reconnecting does not clear this. What MCP does not cover is in points 11 and 12 of [LIMITATIONS.md](LIMITATIONS.md).
