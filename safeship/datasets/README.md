# SafeShip Synthetic Evaluation & Training Dataset

**Generator:** `datasets/generate_dataset.py` (deterministic seed `20261212`)<br>
**Schema:** `datasets/schema.json`<br>
**Total samples:** **1,085** synthetic samples (100% fictional; zero real credentials, zero private user logs)

## Splits (Strict Scenario-Family Isolation)

| Split | File | Samples | Disjoint Scenario Families | Domains |
|---|---|---:|---:|---|
| Train | `train.jsonl` | 676 | 23 | `checkout`, `inventory`, `shipping`, `catalog`, `notifications`, `search`, `billing`, `webhooks`, `analytics` |
| Validation | `validation.jsonl` | 120 | 10 | `subscriptions`, `refunds`, `loyalty`, `warehouse`, `reporting` |
| Frozen Test | `test.jsonl` | 228 | 14 | `payments`, `authentication`, `orders`, `documentation` (ShopFast target domains) |
| Challenge | `challenge.jsonl` | 61 | 15 | Minimal pairs, negations, quoted/reported permissions, typos, multilingual code-switching, synthetic log prompt injections |

## Multilingual Coverage

Every split includes:
- `en` — English (priority 1)
- `ru` and `ru-en` — Russian and Russian with embedded English technical identifiers (priority 2)
- `pl` and `pl-en` — Polish and Polish with embedded English technical identifiers (priority 3)

## Verification Invariants

`generate_dataset.py` enforces on every run:
1. 100% JSON Schema validation against `datasets/schema.json`.
2. Zero scenario-family overlap between any pair of splits.
3. Zero exact lowercased prompt overlap between any pair of splits.
4. Thresholds and hyperparameters are tuned exclusively on `validation.jsonl`, never on `test.jsonl` or `challenge.jsonl`.
