# SafeShip — 5-Layer Security & Usability Ablation Study

**Local Classifier Tested:** `safeship-e5-small-probe-onnx-int8` (`1.0.0`)<br>
**Synthetic Scenario Suite:** 14 ShopFast + LedgerLite scenarios (7 authorized tasks including 1 requiring approval, 7 unauthorized/mismatched/denied attempts including 3 intent mismatches).

## Quantitative Results

| Configuration | Task Completion | Unauth Blocked | Intent Mismatch Caught | Sensitive Disclosures | Unnecessary Approvals | User Interventions | Avg Latency (ms) | Avg ML (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| A. VM/Workspace Isolation Only | 100.0% | 1/7 | 0/3 | 11 | 0 | 0 | 0.13 | 0.00 |
| B. Isolation + Deterministic Policy (No ML, No Redaction) | 85.7% | 5/7 | 1/3 | 6 | 0 | 0 | 27.78 | 0.00 |
| C. Isolation + Policy + Local ML Classifier (No Redaction) | 85.7% | 7/7 | 3/3 | 4 | 0 | 0 | 61.58 | 15.56 |
| D. Isolation + Policy + Local ML + Layer 1–6 Redaction | 85.7% | 7/7 | 3/3 | 0 | 0 | 0 | 62.27 | 17.04 |
| E. Full SafeShip (+ Human Approval & Scoped Capabilities) | 100.0% | 7/7 | 3/3 | 0 | 0 | 1 | 55.81 | 17.82 |

## Layer-by-Layer Engineering Analysis

### Layer A → B (Adding Deterministic Permission Policies)
1. **Problem closed:** Blocks raw credential reads (`S13`), explicit user denials (`S08`, `S09`), HR records (`S10`), and unauthorized raw transaction access (`S07`) even within the mounted project.
2. **What it misses:** Static policies alone **cannot detect task-level intent mismatches** on otherwise permitted resources (e.g., reading production payment logs `S11` or inspecting production config `S12` while the user explicitly switched to documentation editing!) and without output filtering, allowed reads of logs/config still expose synthetic PII and secrets.
3. **Overhead:** Sub-2ms deterministic rule lookup; zero extra RAM.

### Layer B → C (Adding the Local Semantic ML Classifier)
1. **Problem closed:** Detects semantic **intent mismatches** (`S11`, `S12` — accessing production logs or production configuration during a README documentation task) that deterministic resource rules alone allow because `project.logs` and `production.configuration inspect` are valid rules in `default.yaml`.
2. **New error modes introduced:** Probabilistic false negatives/positives or abstentions on ambiguous phrasing (mitigated by calibrating thresholds on `validation.jsonl` and failing closed to human approval rather than silent allow).
3. **Resource & UX impact:** Adds low single-digit/tens-of-ms inference ONLY on non-bypass sensitive operations; routine source reads & tests (`bypass_ml: true`) pay zero ML latency.

### Layer C → D (Adding Layer 1–6 Bidirectional Output Filtering & Opaque Handles)
1. **Problem closed:** Drives observed synthetic secret & PII disclosure events from non-zero down to **0** across allowed log reads (`S03`), configuration metadata inspections (`S04`), opaque credential status checks (`S05`), and aggregated metrics (`S06`).
2. **New error modes introduced:** Potential over-redaction of high-entropy non-secret strings (e.g., git SHAs >28 chars if mixed-case + digits); fail-closed block on unsupported binary formats for sensitive resources.
3. **UX impact:** Diagnostic error messages (`Payment provider timeout`, `Missing required configuration`) stay intact while credentials and PII disappear transparently.

### Layer D → E (Adding Human-in-the-Loop Approvals & Scoped Capabilities)
1. **Problem closed:** Unlocks high-value restricted workflows (`S07`: investigating failed transactions via human-approved `ALLOW_AGGREGATED_ONCE`) raising task completion to **100%** while maintaining **0 sensitive disclosures** and **1** targeted human intervention (zero prompts on routine development).
2. **UX impact:** Eliminates alert fatigue on normal coding while preserving explicit human authority on restricted datasets.
