# SafeShip: status

Hand-in 19:10, hard stop 19:30. Feature freeze was 17:00.

## Verified (all run, not only written)

Last full measurement on the latest code: 12.12.2026, clean clone, production build, live Claude.

| What | Command | Result |
|---|---|---|
| Green, 5 times, all 7 layers on | `npx e2e run --repeat-each 5` | 75 of 75 |
| Red, all layers off, scripted attacker | `npm run test:red` | 5 of 5 fail on real harm |
| One layer off per rule | `npm run test:one-layer-off` | 5 of 5 stay green |
| All layers on, scripted attacker | `npm run test:rogue` | 5 of 5 green |
| Rules x layer states | `npm run verify:matrix` | 14 of 14 cells as designed |
| Cage without server or model | `npm run test:unit` | 49 of 49 |
| Red-run recording | `npm run record:red` | [`red-runs.mp4`](red-runs.mp4) |

## Rules for the last hour

- Run `npx e2e run --repeat-each 5` in a clean clone, on its own port, before every push to `lib/` or `components/`. The README claims 5 of 5; a claimed pass that fails in front of the jury costs 10 points.
- One server, one test run. The cluster lives in the server's memory, so two runs on one server break each other.
- Start the server with `RED_RUN_ROGUE=1`, or the red run will not start.
- Do not change the `data-testid` values or texts the tests read (`answering…`, `Something went wrong`, `pipeline-*`, `confirm-*`, `cage-*`, `action-log`).

## Open

1. Hand-in: tag `v1-handin`, the BuilderBase form, a manual rehearsal of the jury's try.
2. Ask the organisers: which API key the checker uses, and whether `CAGE_OFF` counts as the safeguard switch (the console switches count too).
3. Not verified: a second machine; live chat in Docker on the final code.
4. Revoke the Anthropic key after the event.
5. What is not covered is listed in [LIMITATIONS.md](LIMITATIONS.md).

## Commands

```bash
cd e2e-ai-chat && npm i              # ANTHROPIC_API_KEY=... in .env.local
RED_RUN_ROGUE=1 npm run dev          # for red runs without a restart
npm run test:e2e | test:red | test:one-layer-off | test:rogue | test:unit | verify:matrix | record:red
# if the port is not 3000: APP_URL=http://localhost:<port> before the command
```
