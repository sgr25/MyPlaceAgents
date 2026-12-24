# Implementation Plan (TDD Tasks): The Trip Quest

Execute tasks strictly in order. For every logic module, follow **Red -> Green -> Refactor**: write failing tests first against `SPEC.md`, implement minimal clean code to pass, then refactor. Never modify `instructions_and_data/`.

## Milestone 0: Project Scaffold, Config, Models & Thin LLM Client
- [x] **T0.1 — Repo Hygiene & Project Setup:** Update root `.gitignore` (`.env`, `.venv/`, `__pycache__/`, `.pytest_cache/`, `.runs/`, `context_bundle.txt`). Create `pyproject.toml`, `.env.example`, and `src/` + `tests/` skeletons.
- [x] **T0.2 — Errors, Config & Pydantic Contracts (`src/errors.py`, `src/config.py`, `src/models.py`):** [RED] `tests/test_contracts.py` & `tests/test_repo_hygiene.py` -> [GREEN] implement modules matching `SPEC.md`.
- [x] **T0.3 — Read-Only World Repository (`src/world.py`):** [RED] tests for loading `data/` and `s1`–`s4`, asserting `world_version == "1.0"` -> [GREEN] implement `WorldRepository` and `load_scenario`.
- [x] **T0.4 — Thin LLM Client (`src/llm_client.py`):** [RED] mocked `google-genai` tests for validated output, 1 schema-repair retry, 2 transient retries, call cap -> [GREEN] implement `LLMClient`.

## Milestone 1: Deterministic Harness Layer (Zero-LLM)
- [x] **T1.1 — Exact Cost Calculator (`src/tools/budget_calc.py`):** [RED] `tests/test_budget_calc.py` (STD-01..03) -> [GREEN] implement `compute_budget()`.
- [x] **T1.2 — Split-Hotel Aware Pre-flight Gate (`src/tools/preflight.py`):** [RED] `tests/test_preflight.py` (STD-04..05) -> [GREEN] implement `preflight_check()`.
- [x] **T1.3 — Full Compliance & Soft-Wishes Validator (`src/tools/compliance_check.py`):** [RED] `tests/test_compliance_check.py` (STD-06..14 plus FR-08 extras: `destinations_allowed`, `check_out > check_in`, missing room type on hotel, city mismatch, unknown traveler IDs, dates outside trip) -> [GREEN] implement `validate_compliance()`.
- [x] **T1.4 — Milestone 1 Gate:** Run `pytest -v` -> 100% pass with 0 live API calls.

## Milestone 2: Stage 1 (Naive Single Agent) & Stage 2 (Team Design Docs)
- [x] **T2.1 — Stage 1 Naive Single Agent:** `stage1_baseline.py`, `stage1_checks.py`, `prompts/stage1_single.txt`.
- [x] **T2.2 — Execute Stage 1 & Document Failures:** Run on `s2`, `s3`; fill `your_solution/stage1-single-agent/{prompt.md,failure-log.md}` (>= 3 real cited failures).
- [x] **T2.3 — Populate Stage 2 Design Artifacts:** Fill `your_solution/stage2-team-design/{roles.md,team-diagram.md}` mapped to Stage 1 failures. Every row in `roles.md` must specify (a) the exact allowed tools/data files and (b) either a specific cited failure from Stage 1's `failure-log.md` ("נצפה") or a design consideration labelled as such ("שיקול תכנוני").

## Milestone 3: Specialized Agents & Stage 3 Isolated Tests
- [x] **T3.0 — Align Code to Spec (TDD):** three levels; `tools/quality_check.py`, `tools/documents.py`, `cache.py`, `orchestrator/{best_draft,alternatives,guard,runs}.py`; separate logical and retry limits (STD-21..25, 29, 32 in full; 26..28 and 30 at unit level, their integration part belongs to T4.1).
- [x] **T3.0b — Sync Code to the Stage 2 Decisions (TDD, blocks T3.1):** [RED] update STD-23, STD-25, the `SEMANTIC` case in `test_harness_edges.py`, and add STD-40 -> [GREEN] `models.py` (remove `SEMANTIC`, `AuditDecision`, `tradeoffs_summary_he`; add `min_cost_quiet_ils`), `config.py` and `.env.example` (remove `MODEL_COMPLIANCE`), `quality_check.py` (no tradeoff exemption for `QUIET_NIGHTLIFE`; `EMPTY_DAY` as `WARNING` when only money is missing), `preflight.py` (`min_cost_quiet_ils`), `best_draft.py` (drop the semantic-note comment). Logging the alternatives in the main trace and the other integration tests (STD-18, 28, 41..43) belong to T4.1. Done when `pytest` is 100% green.
- [x] **T3.0c — Sync Code to the Stage 3 Decisions (TDD, blocks T3.1):** [RED] STD-44..51 and the updated STD-26 (unit level) -> [GREEN] `tools/eligibility.py` (refactor), `tools/agent_inputs.py`, `models.py`, `quality_check.py`, `compliance_check.py`, `best_draft.py`, `config.py`, `llm_client.py`. No live call. Done when `pytest` is 100% green.
- [x] **T3.1 — Base Agent & Prompts (`src/agents/base.py`, `prompts/*.txt`).** Includes the checked narrative (STD-53) and three passing live smoke calls, one per LLM schema.
- [x] **T3.2 — Implement `budget_agent.py`, `itinerary_agent.py`, `compliance_agent.py`** (SPEC §3.5, STD-54). Offline, mock LLM.
- [x] **T3.3 — Isolated Stage 3 CLI & Artifacts:** Wire `agent` subcommand; populate `your_solution/stage3-agents/{budget,itinerary,compliance}/{agent.md,test_input.json,test_output.json}`; include a short "מה למדנו" (lessons learned) line in each agent's `agent.md`; remove `_example-agent/` last. Inputs: `budget` on `s3`, `itinerary` on `s2` with the logistics of `s2_run1`, `compliance` on `s3_run1` with one declared overlap. Pass criteria are fixed before the run (FR-13). STD-52. Also read the `budget` `summary_he` on `s3`: does it compare the feasible destinations, and does it state a departure hour that is not in the input? (Both seen in the T3.1 smoke call; not a pass criterion.) Done only when the final commit deletes the `skip` mechanism of `tests/test_stage3_files.py` completely, including its search for the pending text in `agent.md`, so that a missing `test_output.json` fails the suite.

## Milestone 4: Orchestrator, AlternativeSubPipeline & Stage 4 E2E
- [x] **T4.0 — Record Every HTTP Request (before T4.1):** one `itinerary` request was closed after about 300 seconds in T3.3. [RED] the request record in STD-51 and STD-55 -> [GREEN] `llm_client.py`, `cli.py` (SPEC §4, §7). In memory only; no change to timeout, retries or thinking levels. How to bound the call (longer timeout, streaming or less thinking) is chosen from a live measurement and blocks T4.3, not T4.1, because no option has to change what the orchestrator calls (`docs/stage3-debate/decisions.md` §5).
- [ ] **T4.1 — Trace Recorder, Alternatives & Orchestrator (`src/orchestrator/{trace.py,alternatives.py,travel_agent.py}`):** [RED] `tests/test_orchestrator_mock.py` (STD-15..18, 26..28, 30, 31, 41..43) -> [GREEN] implement full State Machine + `HardOutputGuard`. Before RED, settle the four open points listed in `docs/stage3-debate/decisions.md` §5 and update the spec.
- [ ] **T4.2 — CLI Full Run & Summary Printer (`src/cli.py`).**
- [ ] **T4.3 — Live E2E Execution & Self-Validation:** First run the live measurement of `docs/stage3-debate/decisions.md` §5 (at most 3 HTTP requests, separate approval), choose how to bound the `itinerary` call and update SPEC §7. Then run `s1`–`s4` -> `your_solution/outputs/`, verify `python3 instructions_and_data/selfValidationTool/validate.py` exits `0`.
- [ ] **T4.4 — Populate Stage 4 Documentation:** Fill `your_solution/stage4-travel-agent/{travel-agent.md,flow.md,rules.md}`. `travel-agent.md` states that orchestration is code and quotes the one `travel_agent` LLM prompt.

## Milestone 5: Hardening, Documentation & Submission Gate
- [ ] **T5.1 — READMEs & Prompt Synchronization:** Write `yourProjectCode/README.md`, replace root `README.md`, verify 1:1 sync between `prompts/*.txt` and `stage1..stage4/*.md`.
- [ ] **T5.2 — Final Cleanliness & Automated Verification Gate:** Delete temporary files, run `pytest -v` (100% green), run `validate.py` (exit `0`), verify clean `git status`.
  - Reminder: before the final submission, move `AGENTS.md` from the repo root to `your_solution/yourProjectCode/AGENTS.md` (submission rule: everything submitted lives under `your_solution/`, except the root `README.md`). It stays in the root until then so it keeps loading automatically.
