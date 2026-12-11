# Results

Every number in this file is generated from `evals/results/` by a script; none is typed by hand.

## LangGraph agent + order-service (December 2026)

What changed: the fixed pipeline now runs as a LangGraph agent (`plan → classify → extract → validate → route →
write`), the agent writes into a Java/Spring Boot `order-service` through typed tool calls, and every run is traced
in Langfuse. This section compares the old and new versions and reports the integration eval.

**How these numbers were produced, honestly.** The environment this work was done in had no Anthropic API key, so
no new live model call was made. The agent was measured on the **replay backend**: it re-uses the production model's
(Sonnet 5.5) answers recorded during the October live run of the old pipeline. Extraction prompts and tool schemas
did not change, so the cache keys match and the agent sees exactly the answers the old pipeline saw. Calls that have
no recording (the new model planner, the model writer, all 80 dev packages) *abstain*: the planner falls back to the
fixed policy plan, the writer to the deterministic writer, and extraction to the parsers. So the tables below show
that the LangGraph rewrite **kept accuracy, safety and cost identical** on the same model answers; they do not yet
measure the new model-driven planner or writer. The full 120-case live run is one command (`make eval-agent-live`).

Parity check (`scripts/parity_check.py`): with the policy planner, the LangGraph agent and the old pipeline produce
identical results (fields, decision, flags, summary) on **120 / 120** submissions.

<!-- AGENT-RESULTS:START -->
### 1. Old pipeline vs LangGraph agent

**Test split, 40 held-out submissions.** Old = the fixed pipeline's live run on the production model (`claude-sonnet-5-5`). New = the LangGraph agent replaying those same recorded model answers.

| | Old: fixed pipeline, live | New: LangGraph agent |
|---|---|---|
| Field F1 | 99.8 | 99.8 |
| Critical-field F1 | 100.0 | 100.0 |
| Appetite decision accuracy | 100.0 | 100.0 |
| Declines predicted as accept | 0 | 0 |
| **Silent critical-error rate** | 0.0 | 0.0 |
| Review-queue rate | 67.5 | 67.5 |
| Degraded (model answer missing) | 0.0 | 0.0 |
| Conflict detection P / R | 65.5 / 95.0 | 65.5 / 95.0 |
| **Cost per submission (USD)** | 0.0727 | 0.0727 |
| Answered model calls per submission | 3.02 | 3.02 |
| Result file | `20261029T234921Z_final_test_anthropic.json` | `20261209T020725Z_langgraph_test_replay_agent.json` |

Agent routing on test: 4 auto-approved, 36 to human review. By ground truth: 4 of 13 accepts auto-approved, 0 refers/declines auto-approved. Plan source: policy 40.

**All 120 submissions, replay backend.** Recorded production-model answers exist for the 40 test packages only, so on the 80 dev packages every model call abstains and those numbers measure the deterministic parts (parsers, checks, rules) and are marked degraded.

| | Old: fixed pipeline | New: LangGraph agent | New, dev split only |
|---|---|---|---|
| Field F1 | 99.4 | 99.4 | 99.2 |
| Critical-field F1 | 99.8 | 99.8 | 99.7 |
| Appetite decision accuracy | 100.0 | 100.0 | 100.0 |
| Declines predicted as accept | 0 | 0 | 0 |
| **Silent critical-error rate** | 0.0 | 0.0 | 0.0 |
| Review-queue rate | 50.8 | 50.8 | 42.5 |
| Degraded (model answer missing) | 66.7 | 66.7 | 100.0 |
| Conflict detection P / R | 78.5 / 86.4 | 78.5 / 86.4 | 88.9 / 82.0 |
| **Cost per submission (USD)** | 0.0242 | 0.0242 | 0.0000 |
| Answered model calls per submission | 1.02 | 1.02 | 0.03 |
| Result file | `20261209T020710Z_final_all_replay_agent_baseline.json` | `20261209T020706Z_langgraph_all_replay_agent.json` | `20261209T020730Z_langgraph_dev_replay_agent.json` |

**Live production-model run on all 120 (`make eval-agent-live`).**

Not run yet: the environment these results were produced in had no Anthropic API key. `make eval-agent-live` runs it once (agent on all 120 with the production model for extraction and the Haiku planner, recorded; then the fixed pipeline on the same recorded answers). Rerun this script afterwards to fill this table.

### 2. Integration eval: records in order-service (20 cases)

- **deterministic writer** (`20261209T020345Z_integration_deterministic_replay.json`): **100% of cases pass** (20/20). Checks: one_record 100%, status_is_route 100%, no_unsafe_approve 100%, fields_match 100%, review_task 100%, idempotent 100%. 10 cases had two 503s injected on one write; 10 of them still ended with exactly one correct record. Outage scenario (nothing listening): pass. Routes: auto_approve 4, human_review 16; 3 ground-truth accepts went to review.

- **model writer (typed tool calls, Haiku)**: not run yet (needs an API key; `make integration-eval-llm`).
<!-- AGENT-RESULTS:END -->

### Cost per submission

* **Production path (test split, recorded Sonnet 5.5 answers): $0.0727 per submission**, the same as the old
  pipeline's live $0.073: 3 extraction/summary calls, ~14K input and ~4.5K output tokens. The LangGraph layer adds no
  model calls of its own when the deterministic writer is used.
* The new model planner adds 1 Haiku call per submission (and a second one when classification changes the inventory);
  the model writer adds 2–6 Haiku turns. At Haiku prices that is an estimated well under $0.01 per submission, but it
  is **not measured yet** (no recording exists).
* On the 80 dev packages every model call abstains, so they cost $0; the 120-case average ($0.024) is not a
  meaningful production cost and is only listed for completeness.

### Known limitations

1. **The new model-driven parts are not measured live.** The planner and writer run on Haiku in production, but no
   API key was available, so every eval here used the policy-plan and deterministic-writer fallbacks. The LangGraph
   numbers equal the old pipeline's *by construction* (same recorded answers), which proves the rewrite did not
   regress, not that the agent's own decisions are good. `make eval-agent-live` and `make integration-eval-llm`
   close this gap; until then the model planner and writer are covered only by unit tests with scripted model
   answers and by verification-plus-fallback at run time.
2. **Routing is conservative: 36 of 40 test submissions go to human review.** Only 4 of 13 ground-truth accepts are
   auto-approved. 6 of the other 9 carry planted cross-document conflicts (review is correct), but 3 have none:
   SUB-0104 and SUB-0113 use the unseen application template C, which is flagged as an unfamiliar layout (plus an SOV
   total that misses its stated sum by $5,000, and an effective date whose quoted evidence was not found in the
   document); SUB-0115 has a false construction conflict read from its scanned application (conflict precision is
   65.5%). That is the safe direction (0 refers or
   declines were auto-approved, silent critical errors 0%), but it means most of the volume still reaches a person.
3. **The integration eval is easier than production.** It uses recorded near-perfect answers, the deterministic
   writer and a mock service with injected faults (two 503s), against an empty H2 database. It does not cover
   concurrent writers, partial network failures after a commit (the idempotency key handles retries, but not a
   client crash between create and status update), or a real policy-admin system's validation rules. The Docker
   images were verified in this environment only with a local override (a proxy CA and a mirror for the blocked
   object-store image), so Tesseract OCR inside the agent container was not exercised.
