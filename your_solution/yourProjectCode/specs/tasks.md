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
- [x] **T4.1 — Trace Recorder, Alternatives & Orchestrator (`src/orchestrator/{trace.py,alternatives.py,travel_agent.py}`):** The spec follows `docs/stage4-debate/decisions.md`; its wording is approved before RED. [RED] `tests/test_orchestrator_mock.py` (STD-15..18, 26..28, 30, 31, 41..43, 56..58, 60) and the existing tests that pass `days=[]` as a valid alternative or expect a non-convergence narrative -> [GREEN] implement full State Machine + `HardOutputGuard`, with changes in `guard.py`, `best_draft.py`, `runs.py`, `narrative.py`, `agent_inputs.py` and `cache.py`. Every mock trace is also checked against `check_trace` of `validate.py`, in tests only.
- [x] **T4.2 — CLI Full Run & Summary Printer (`src/cli.py`):** `run` with the exit codes and summary of SPEC §4 (STD-59).
- [x] **T4.3 — Live E2E Execution & Self-Validation:** Real runs, no isolated experiments, because their answers would be thrown away. No live call before 10:00 Israel time, when the daily quota resets (midnight Pacific).
  1. **Capped runs, separate approval:** `s2`, then `s4`, with `itinerary` at `low`. At most 6 HTTP requests each (`max_logical_calls=5`, `max_http_retries=1`). Output under `.runs/`, answers in the regular `.runs/cache/`. Then `s1` and `s3`.
  2. **`low` passes** only if the scenario converges, `validate.py` accepts it, the human reading below finds nothing, and a fresh review of the final plan (of every alternative in `s4`) has no `SOFT_WISH`, `EMPTY_DAY`, `QUIET_NIGHTLIFE` or `DUPLICATE_SAME_DAY` note and at most one activity id with `REPEAT_ACTIVITY`. Only `QUALITY_REVISE` counts; a `WARNING` that code proved unavoidable does not.
  3. **If `low` fails:** `medium` for `itinerary` only (`LLM_THINKING_LEVEL` stays empty, because it overrides every role) with `LLM_TIMEOUT_SEC=600`. The switch is one-way, never a choice of the nicer result. Streaming only if that is also cut near 300 seconds.
  4. **If `low` passes:** make it the default in `config.py` and SPEC §7 before the final outputs, so that the cache keys match. Then `cli run` writes `your_solution/outputs/` from the cache.
  5. **Human reading, closed list:** a false statement of fact in the text, or in `s4` a question that does not match the alternatives. Nothing else rejects a plan that passes `validate.py`. At most one more run per scenario, and the switch from `low` to `medium` is that run. Every run and its reason is listed in `travel-agent.md`.
  6. Prompts are locked from the evening of 2026-12-26.
  7. Done when all 8 files exist and `python3 instructions_and_data/selfValidationTool/validate.py` exits `0`.
  - **Done 2026-12-26.** `cli run` wrote the 8 files from the 13 saved answers with the network blocked and exit code `0`; `validate.py` exits `0`. `check_trace` has 0 failures, and one warning in `s1` and in `s3`: no `veto`, because both passed in round 1.
  - **Runs:** one logical run per scenario. No saved answer was asked for again; a run that the server cut was continued from the cache. `low` was kept throughout.

    | Scenario | Activations | Requests (answered) | Caps, calls + retries | Timeout | Continued because of |
    |---|---|---|---|---|---|
    | `s2` | 3 | 3 (1), 2 (0), 5 (2) | 5+1, 5+1, 3+3 | 300 | `503`, `503` |
    | `s4` | 3 | 6 (2), 5 (1), 5 (3) | 5+3, 4+4, 4+4 | 300, 300, 600 | `503`, daily quota |
    | `s3` | 1 | 3 (2) | 4+3 | 600 | - |
    | `s1` | 1 | 2 (2) | 4+3 | 600 | - |

  - **Approved departures from the plan above:**
    - Caps up to 8 requests per activation instead of 6, and more than one activation, because 17 of the 31 requests got `503` or timed out and one got `429`.
    - 600 seconds together with `low` (step 3 tied it to `medium`), after one request was cut at 300. No later request took more than 178 seconds, so it is not shown that 600 helped.
    - Human reading (step 5): "afternoon" for a 19:30 flight in the `budget` reason of `s2` (trace step 2), and budget claims in drafts that were vetoed (`s2` step 3, `s4` step 3), stay in the traces. So do two wordings about the traveler with the step limit in `s4`: "full accessibility" for a hotel with 6 steps and no elevator (step 8), and "walking limits" instead of steps (step 9). The invented medical reason in `s4` was fixed by code (`fd50209`), not by the `medium` run of step 3, because `medium` would get the same input without step counts.
- [x] **T4.4 — Populate Stage 4 Documentation:** Fill `your_solution/stage4-travel-agent/{travel-agent.md,flow.md,rules.md}`. `travel-agent.md` states that orchestration is code and quotes the one `travel_agent` LLM prompt. `rules.md` states the closing rule for quality notes. Also bring `stage2-team-design/` in line with SPEC §6: `team-diagram.md` still says the schedule is rebuilt after every logistics change, and `roles.md` that `compliance` sees only the complete draft.
  - **Done 2026-12-26**, no live call. The prompt in `travel-agent.md` equals `prompts/infeasible_narrative.txt`; this was compared once, no test guards it. The three Mermaid diagrams render locally.
  - **Checked against the code:** exit codes, the call limit, `EMPTY_DAY` at closing, the `BestDraft` order and the rounds of `trace_s4.json`.
  - **Wording left as is:** `design.md` §4.3 says that only alternatives that pass `HardOutputGuard` are kept. In the code each alternative first passes the hard rules and the empty-plan gate (`select_alternatives`), and `HardOutputGuard` runs once on the finished output. `stage3-agents/compliance/agent.md` still says "the full draft", which is true of the end-of-round review only.

## Milestone 5: Hardening, Documentation & Submission Gate
- [x] **T5.1 — READMEs & Prompt Synchronization:** Write `yourProjectCode/README.md`, replace root `README.md`, verify 1:1 sync between `prompts/*.txt` and `stage1..stage4/*.md`.
  - **Done 2026-12-27.** STD-52 guards the prompts of Stage 3 and STD-63 those of Stage 1 and Stage 4. `design.md` §4.3 now describes the two checks of an alternative as the code does them, which closes that part of "Wording left as is" in T4.4.
- [x] **T5.2 — Final Cleanliness & Automated Verification Gate:** Delete temporary files, run `pytest -v` (100% green), run `validate.py` (exit `0`), verify clean `git status`.
  - `AGENTS.md` was moved from the repo root to `your_solution/yourProjectCode/AGENTS.md` in M5 (submission rule: everything submitted lives under `your_solution/`, except the root `README.md`). It no longer loads automatically from the root.
  - **Done 2026-12-27.** The local gate passed: 377 tests with `-W error`, `validate.py` exit `0`, a clean clone, the public scan of the files and the git history, and the move of `AGENTS.md`. `stage4-orchestrator` was merged into `main` with `--ff-only` and pushed to `origin` (`868ca37`).
  - **Checked by hand on GitHub in a private window, by the project owner:** the repo is public, the three Mermaid diagrams render, the Hebrew anchor and the links work, and `outputs/` holds 9 files.
  - The repo is closed and ready for the external submission form. The form is a separate step outside the repo and is not recorded here as sent.

## Milestone 6: Fixes After the Review (2026-12-27)
Reasons: `docs/stage4-debate/decisions.md` §11.
- [x] **T6.1 — Third Alternative, Exact Numbers & Destination Tradeoff (offline):** [RED] STD-18, STD-31, STD-41, STD-53, STD-57, STD-61 and STD-62 as updated in SPEC §5 -> [GREEN] `alternatives.py`, `narrative.py`, `tradeoffs.py`, `travel_agent.py`, `preflight.py`. No change to a prompt, to `NarrativeInput` or to any other model input, so the saved answers still match. Done when `pytest -W error` and `verify_quotes.py` pass, a replay of `s1`-`s3` with the network blocked changes only the `tradeoffs` of `s1` and `s3`, and a simulated `s4` keeps its first two alternatives and first 10 trace events.
  - **Done 2026-12-27**, no live call. 404 tests pass with `-W error` and 7/7 quotes are verified. The replay used 2, 3 and 2 saved answers and no request: every trace and the plan of `s2` are identical, and `s1` and `s3` gain one tradeoff each. The simulated `s4` used 5 saved answers and 3 mock calls, kept the first two alternatives and the first 10 trace events, and `validate.py` gave it no error and no warning.
- [x] **T6.2 — Live Run of `s4`, separate approval:** output under `.runs/`. The 5 saved answers must be replayed before the first request; 3 new calls are expected. At most 5 calls and 3 retries, `LLM_TIMEOUT_SEC=600`. An output whose narrative is the template is not accepted without the approval of the project owner.
  - **Done 2026-12-27**, in 4 activations, each approved separately. All had the caps 5+3 and a timeout of 600 seconds:

    | Activation | Saved answers used | Requests (answered) | Ended with |
    |---|---|---|---|
    | 1 | 5 | 5 (1) | `503` |
    | 2 | 6 | 4 (1) | `503` |
    | 3 | 7 | 3 (0) | daily quota |
    | 4 | 7 | 3 (2) | done |

  - **Result:** 3 alternatives. The third is Athens for all five travelers, relaxes `passport`, 16,640 of 17,000 ILS, approved in round 2 after a veto on 17,640. The first two alternatives and the first 10 trace events are unchanged, the trace has 17 events, and the narrative is the model's, not the template.
  - **Departures from the plan:** 4 new calls were needed instead of 3, because the first Athens schedule was over the budget. More than one activation was needed, because 10 of the 15 requests got `503` and one got `429`.
- [x] **T6.3 — Outputs & Dependent Documents, after T6.2:** human reading, `validate.py`, then `trip_plan_s1`, `trip_plan_s3`, `trip_plan_s4` and `trace_s4` in `outputs/`, and the documents that describe them.
  - **Done 2026-12-27**, no live call. The project owner accepted the output of `s4` as it is, with two weaknesses that break no rule and are listed in `travel-agent.md`: in Athens the traveler with the step limit is alone on 9 and 10 March and has no activity on the departure day, and the passport sentence comes after the question. `trip_plan_s2` and the traces of `s1`-`s3` are unchanged.
- [x] **T6.4 — Blocked Destinations, Question Last & `--demo` (offline):** reasons in `docs/stage4-debate/decisions.md` §12. [RED] STD-41, STD-61, STD-62 and STD-64 as updated in SPEC §5 -> [GREEN] `tradeoffs.py`, `narrative.py`, `travel_agent.py`, `runs.py`, `cli.py`. No change to a prompt or to a model input, so the saved answers still match.
  - **Done 2026-12-27**, no live call. A replay with the network blocked changed exactly 5 values in 5 files: the destination tradeoff of `s1`, `s2` and `s3`, and the place of the passport sentence in the plan and the trace of `s4`. Only these 5 files were copied to `outputs/`.
  - `demo_cache/` holds the 16 saved answers that the outputs use. The 17th file of the local cache is an older answer that nothing reads, so it was left out.
- [x] **T6.5 — Documents & Final Offline Gate:** the Stage 4 documents, FR-09, `design.md` §4.3, both READMEs and `decisions.md` §12. Deleted: the four `*.proposed.md` drafts, which were already applied to the official files, and `stage3-agents/.gitkeep`.
  - **Done 2026-12-27**, no live call. 426 tests pass with `-W error`, 7/7 quotes are verified, and `validate.py` exits `0` with the same two warnings (no `veto` in `s1` and `s3`). A clean clone with a new virtual environment, no `.env`, no key and the network blocked gives the submitted outputs with `run --demo`.

## Milestone 7: Control Room Site (Part 1)
Scope: FR-22, SPEC §8, `design.md` §9. All work is on the branch `part-1-replay`; `main` stays ready for submission until the last gate. Baseline before the first change: `main` at `7b9fa66`, 426 tests pass with `-W error`. Locked: `instructions_and_data/`, `src/`, `prompts/`, `demo_cache/`, `outputs/` and the Stage 1-4 folders. No live call.
- [x] **M7.1 — Site Data Export:** [RED] STD-65 -> [GREEN] `scripts/export_site_data.py` and the generated `web/data/site_data.json`. Done when the whole suite passes with `-W error` and the script gives the same file from the repo root and from `yourProjectCode`.
  - **Done 2026-12-27**, no live call. The 29 new tests failed first because the script and the file did not exist. 455 tests pass with `-W error`.
- [x] **M7.2 — Page Skeleton & `s2`:** [RED] STD-66, the part about `web/` -> [GREEN] `web/{index.html,styles.css,app.js}`: scenario cards, agent stage, replay with keyboard, step card, and the full result of `s2` with the documented gaps at its bottom. Done when the project owner has checked `s2` in a browser and approved the design.
  - **Done 2026-12-28**, no live call. After the review of the project owner: free time in the day board (computed by the export, SPEC §8), the weekday next to every date, what remains of the budgets on top of the budget card, the notes on the wording of the model in a closed box, and `favicon.svg` in STD-66. 470 tests pass with `-W error`.
- [x] **M7.3 — `s1`, `s3`, `s4` & Stage 1 Comparison:** switching between the scenarios, the three alternatives of `s4` with the passport and personal cap warnings, the comparison for `s2` and `s3`, mobile layout and keyboard access. Done when the numbers on the screen match `outputs/` in all four scenarios, with no console error, at a width of 375 pixels and at full width.
  - **Done 2026-12-28**, no live call. 471 tests pass with `-W error`. A script drove Edge through all four scenarios at 1360 and 375 pixels: totals, categories, activity times and the question equal `outputs/`, every scenario plays to its end, the keyboard and `prefers-reduced-motion` work, and there is no console, CSP or network error. Not checked: a screen reader, a real phone, Firefox and Safari.
- [ ] **M7.4 — Review, Pages & Final Gate:** [RED] STD-66, the part about the workflow -> [GREEN] `.github/workflows/pages.yml` with the paths of SPEC §8. Review of the whole diff (XSS, paths under `/MyPlaceAgents/`, secrets), and both READMEs with the link and the new number of tests. Done when `pytest -W error`, `validate.py` (exit `0`) and `verify_quotes.py` (7/7) pass and the diff of the locked folders is empty. Then, each with the approval of the project owner: Pages set to "GitHub Actions" in the repo settings (by hand, before the push), `merge --ff-only` into `main`, push, and a check of the public page in a private window and on a phone.
  - **Local part done 2026-12-28**, no live call: the workflow, the review of the diff, both READMEs and the offline gate. The 4 new tests failed first because `pages.yml` did not exist. 475 tests pass with `-W error`, `validate.py` exits `0`, 7/7 quotes are verified, a fresh export changes nothing, and the diff of the locked folders is empty.
  - **Still open:** the Pages setting, the merge and push, the first run of the workflow, and the check of the public page. Until then the link in the READMEs does not work.
