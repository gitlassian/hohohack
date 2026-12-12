# SafeShip: hand-in

> Ho Ho Hack · 12.12.2026 · Warsaw · Challenge I: Agentic AI × e2e · Team Inference

## Real next step (who runs this on Monday, and why?)

- **Named User:** Platform / DevOps team at a 20–50 engineer startup that wants self-service staging deploys & log triage in chat without risking production.
- **Named Payer:** CTO or Head of Engineering—one accidental `DROP DATABASE` or leaked prod key costs far more than a monthly subscription.
- **Monday First Step:** Deploy `SafeShip` in **staging + read-only logs** mode for week 1, wire `npx e2e run --repeat-each 5` as a required CI gate on every model/prompt/tool update, and enable confirmed prod deploys once the team trusts the Blast Radius workflow. Other agents can use the same gateway over MCP (see below).

## Declarations

- **Own product only:** Yes (`SafeShip`, built for Ho Ho Hack 2026).
- **Fictional / synthetic data only:** Yes (simulated cluster, fake teams `Alpha`/`Beta`, fake secrets `*-FAKE`). No real AWS, cloud, or partner systems.
- **Team's own work:** Yes (Team Inference).
- **Code made before today:** Started from the official MIT-licensed starter `e2e-inc/e2e-ai-chat` (explicitly listed in the Track I brief). All SafeShip cage, cluster, UI, quarantine, and test code was built today.
