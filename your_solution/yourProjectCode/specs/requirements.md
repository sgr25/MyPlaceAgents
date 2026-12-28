# Requirements: The Trip Quest — Multi-Agent Group Travel Planner

## 1. Executive Summary & Objective
Build an automated, deterministic-guarded multi-agent system ("The Trip Quest") that plans a 5-day group trip for 5 travelers within a closed travel catalog (`instructions_and_data/data/`). The system must enforce strict data grounding (zero hallucinated IDs or prices), exact cost computation (0 ILS deviation), bounded multi-agent review/revision loops (max 3 rounds), and honest human-in-the-loop escalation (`status: "infeasible"`) with validated complete alternatives when constraints cannot all be satisfied.

## 2. Scope

### 2.1 In-Scope (MVP)
- **Stage 1 (Baseline Single Agent):** Standalone naive single-agent runner (`s2`, `s3`) without deterministic tools or revision loops, plus documented `prompt.md` and `failure-log.md` (>= 3 concrete cited failures).
- **Stage 2 (Team Design):** 4-agent Hub-and-Spoke architecture (`travel_agent`, `budget`, `itinerary`, `compliance`) documented in `roles.md` and `team-diagram.md`.
- **Stage 3 (Isolated Agents):** Individual implementation, prompts, and isolated unit test runs (`agent.md`, `test_input.json`, `test_output.json`) for `budget`, `itinerary`, and `compliance`.
- **Stage 4 (Orchestrator & E2E Execution):** Fully automated end-to-end orchestration (`travel_agent`) generating 8 output files (`trip_plan_s1..s4.json`, `trace_s1..s4.json`) in `your_solution/outputs/` that pass `instructions_and_data/selfValidationTool/validate.py` with exit code `0`.
- **Code & Quality:** Clean Python 3.11+ codebase in `your_solution/yourProjectCode/` using Pydantic v2, direct `google-genai` SDK, `python-dotenv`, Pytest suite (unit, contract, mock-integration, repo hygiene), CLI trace/cost summary printer, `README.md`, and `.env.example`.
- **Part 1 (Control Room Site):** One static, read-only Hebrew page that replays the submitted runs (FR-22).

### 2.2 Out-of-Scope (Non-Goals)
- Agent frameworks (LangGraph, CrewAI, AutoGen, etc.).
- REST API server, external database, or any web UI other than the static, read-only site of FR-22. The site does not run agents, call a model, accept input or need a build step.
- External web search, real-time travel pricing, or destinations outside `ETH`, `ATH`, `LON`.
- Multi-model hybrid routing at MVP launch (keep unified default model with config hooks for future per-role overrides).

## 3. Functional Requirements

### P0 — Mandatory
- **FR-01 (Closed-World Data Loading):** Load `rules.json`, `transport.json`, `hotels.json`, and `activities.json` as read-only ground truth. Assert `world_version == "1.0"`. Never modify files under `instructions_and_data/`.
- **FR-02 (No Scenario Hardcoding):** Production code under `src/` MUST NOT branch on `scenario_id` (`s1`..`s4`) or hardcoded traveler IDs/names (`noa`, `dana`, etc.). All logic must be derived purely from scenario fields, traveler attributes, and `rules.json`.
- **FR-03 (Stage 1 Naive Runner):** Done. Implemented by `yourProjectCode/stage1_baseline.py` (prompt in `prompts/stage1_single.txt`), not by a `src.cli` subcommand. Results: `stage1-single-agent/failure-log.md`.
- **FR-04 (Pre-flight Feasibility Gate):** Before planning details in Round 1, deterministically evaluate every destination in `destinations_allowed` against:
  1. `abroad_only` constraint.
  2. Transport availability on `start_date` (outbound) and `end_date` (return) day-of-week (`days`).
  3. Passport validity rules (`schengen`: `passport_expires >= add_months(end_date, 3)`; `valid_through_stay`: `passport_expires >= end_date`).
  4. True minimum cost (cheapest valid outbound+return transport, mandatory documents, `local_transport_pp_per_day * (nights + 1)`, and minimum valid lodging allowing hotel splitting between travelers with `max_steps` and travelers without `max_steps`) checked against both `group_budget_ils` and each traveler's `personal_budget_ils`.
- **FR-05 (Hub-and-Spoke 4-Agent Orchestration):** Route all messages exclusively through `travel_agent`. Specialized agents (`budget`, `itinerary`, `compliance`) never communicate directly with each other.
- **FR-06 (Hybrid Responsibility Split):** LLMs make semantic decisions (destination choice among feasible options, hotel/room allocation, daily schedule, group splits, Hebrew `tradeoffs`, `question_for_human`). Deterministic tools perform all arithmetic, grounding checks, and hard/soft rule validation.
- **FR-07 (Exact Deterministic Costing):** Compute `budget.total` and `budget.by_category` strictly via deterministic code (`0` ILS delta against `validate.py`):
  - `transport`: `price_pp` per traveler.
  - `lodging`: `room_price_per_night[room_type] * nights_in_hotel` per room (split equally among room occupants `price / max(len(occupants), 1)` for personal budget checks).
  - `activities`: `price_pp` per participating traveler.
  - `documents`: `fee_pp_ils` per traveler listed in `documents`.
  - `local_transport`: `local_transport_pp_per_day * (nights + 1)` per traveler.
- **FR-08 (Full Hard-Constraint Compliance):** Deterministically enforce all rules checked by `validate.py`: ID grounding, destination match, `abroad_only`, `everyone_travels`, passports, required documents, 1 outbound + 1 return ticket per traveler on exact start/end dates & valid weekdays, room capacity (`single: 1`, `double: 2`), exactly 1 bed per traveler per night, `max_steps` on hotels and activities, `dietary == "vegetarian"` requiring `vegetarian_ok == True` for `category == "food"`, activity weekday availability, `open`/`close` with `hours_override`, minimum `duration_min`, arrival timing (`arrive + transfer_min`), departure timing (`depart - buffer - transfer_min` where `flight=180`, `bus=30`), and zero time overlap per traveler.
- **FR-09 (Soft Wishes & Tradeoffs):** Deterministically detect unmet wishes (`"טבע"` -> `category == "nature"`, `"חיי לילה"` -> `category == "nightlife"`, `"שקט"` -> `hotel.quiet == True` and no nightlife). An unmet wish the catalog could satisfy is `QUALITY_REVISE`; after the last allowed round it becomes `WARNING`. Every wish still unmet in the returned plan, also one the catalog cannot satisfy, gets a Hebrew `tradeoffs` entry written by code (SPEC §6). Code also writes the entries about activities a traveler misses because of steps or diet, and about a group split between hotels, and drops the model's own reasons for those exclusions. When more than one destination was possible, or at least one was blocked, code also writes which one was chosen, what each possible one costs and why the others were blocked, as catalog facts and not as the model's reason (SPEC §6).
- **FR-10 (Bounded Revision Loop & Cumulative Memory):** Limit main orchestration to `MAX_ROUNDS = 3`. An alternative has at most 2 attempts. Inject cumulative rejection history across rounds to prevent oscillation. A hard violation in the logistics is rejected before `itinerary` is called and uses the round; a schedule that stays clean after a logistics revision is kept (SPEC §6). Never fabricate artificial vetoes: a `HARD_VETO` comes only from deterministic tools. `compliance` is code only and makes no LLM call.
- **FR-11 (Hard Output Gate & Honest Escalation):** Never emit `status: "feasible"` if any `HARD_VETO` remains or the plan fails the empty-plan gate (SPEC §6). Emit `status: "infeasible"` only when Pre-flight returns 0 feasible destinations. When a destination is feasible but no draft passed, planning did not converge: log `escalate`, write nothing to `outputs/` and exit `1`. `QUALITY_REVISE` and `WARNING` never cause `infeasible`. The infeasible payload contains:
  - `violated_constraints` (clear Hebrew list),
  - `question_for_human` (one clear Hebrew decision question that addresses the trip organizer, derived from the scenario `travelers` data, with a generic form if none is marked; `src/` MUST NOT hardcode organizer names),
  - `alternatives` (aim for 3, never fewer than 2 complete plans, each specifying non-empty `relaxes` subset of `{"budget", "passport", "abroad_only", "everyone_travels"}` and passing full deterministic validation for all non-relaxed constraints).
- **FR-12 (Valid Trace Logging):** Emit `trace_<scenario_id>.json` with sequential `step` (1..N), `agent`, `action` in `{"propose", "veto", "revise", "approve", "escalate"}`, Hebrew `summary`, and `round` strictly within `1..3`. Include at least 2 distinct agents and an `escalate` event whenever `status == "infeasible"`. Every `compliance` rejection, hard or quality, is logged as `veto` with the cause in the summary; in the last allowed round only a hard one, or a chosen draft that fails the empty-plan gate, is a rejection. A `travel_agent` `revise` sends the draft back in the next round; a revised proposal, or a return to an earlier draft, is also `revise`. Closing events stay in the last round and `compliance` approves the returned plan once (SPEC §6). The first event is a `travel_agent` `propose` that names the destinations Pre-flight blocked and why; a blocked destination is not a `veto`, because no agent proposed it. Messages of the alternatives are logged too, and `escalate` is the last event of an infeasible run.
- **FR-13 (Isolated Stage 3 Execution):** Support running each specialized agent standalone via CLI with a fixed JSON input to generate `test_output.json`. Each agent's `agent.md` in `stage3-agents/<agent>/` must include a short "מה למדנו" (lessons learned) line based on its isolated test run. The prompt section of `compliance/agent.md` states openly that the agent is deterministic code and lists its rules instead of a prompt. `test_input.json` holds the exact input the agent sees. Pass criteria, fixed before the run: `budget` has no violation and leaves each capped traveler the middle-day minimum; `itinerary` has no hard violation, empty middle day, `QUIET_NIGHTLIFE` or wish that could have been met, and at most one repeated activity (our choice; counted as distinct activity ids that `compliance` reports as repeated); `compliance` returns 5 violations and 12 notes, identical on a rerun (16 until 4 identical duplicates were removed from the code). At most 2 attempts per LLM agent; a failed attempt is kept and reported in "מה למדנו".
- **FR-14 (Submission Completeness):** Populate all required files across `your_solution/stage1-single-agent/`, `stage2-team-design/`, `stage3-agents/`, `stage4-travel-agent/`, `outputs/`, `yourProjectCode/`, and root `README.md`.

- **FR-17 (Three Check Levels):** Every finding is `HARD_VETO`, `QUALITY_REVISE` or `WARNING`, as defined in SPEC §6.
- **FR-18 (Best Hard-Valid Draft):** Keep `best_hard_valid_plan` across rounds and return to it when the last allowed round ends with a worse draft or a hard violation. A draft that passes the empty-plan gate is always preferred to one that fails it.
- **FR-19 (Code-Owned Documents):** `documents` is built by code from the destination rules and the traveler list. No model returns it.
- **FR-20 (Quota-Safe Execution):** Cap real API attempts per scenario, run scenario by scenario, resume, and cache responses during development (SPEC §7).
- **FR-21 (Narrative Fallback):** If the `travel_agent` LLM call fails for any reason, or its answer fails the code checks (SPEC §6), code writes `violated_constraints` and `question_for_human` from templates.

### P1 — Secondary
- **FR-15 (CLI Trace & Cost Summary):** Print a concise terminal summary per scenario showing status, destination, rounds used, total cost vs. budget, personal budget utilization, and LLM call count.
- **FR-16 (Per-Role Model Config Hook):** Support optional env vars (`MODEL_BUDGET`, `MODEL_ITINERARY`, `MODEL_TRAVEL_AGENT`) falling back to `GEMINI_MODEL`.
- **FR-22 (Static Control Room Site):** `yourProjectCode/web/` is one RTL Hebrew page in plain HTML, CSS and JavaScript that replays the traces and shows the plans in `your_solution/outputs/`.
  - **Data:** the page reads only `web/data/site_data.json`, which `scripts/export_site_data.py` builds from the submitted files and the existing functions of `src/` (SPEC §8). The JavaScript holds no price, scenario id or traveler name and computes no cost. `src/`, `prompts/`, `demo_cache/`, `outputs/` and the Stage 1-4 documents do not change for the site.
  - **Replay:** the page opens on `s2`, stopped at step 1. Play/pause, step forward and back, and a jump to any step, by mouse and keyboard (`Space`; `←` forward and `→` back, because time runs right to left). Text written by code and text written by a model are shown apart and labelled.
  - **Result:** days with who takes part and who does not, group and personal budget, tradeoffs and blocked destinations. For `s4`: the question to the organizer and the three alternatives side by side. The passport alternative is shown as a management decision and not as a plan ready to book, and a personal cap that an alternative exceeds is marked.
  - **Honesty:** the page says that it is a recording of a real run. The gaps listed in `travel-agent.md` appear in a quiet section, "פערים ומגבלות מתועדים", at the bottom of the result: the gaps of the plan are open, and the reading notes on the wording of the model in the trace are in a closed `<details>` below them. The comparison with Stage 1 (`s2`, `s3`) shows one measure computed the same way on both sides, and claims no more than it shows: repeated activities in `s3` were reduced, not eliminated.
  - **Publishing:** GitHub Pages serves only `your_solution/yourProjectCode/web`. The page credits © Place IL, and only catalog items that appear in a submitted plan are exported.

## 4. Non-Functional Requirements (NFRs)
- **Latency:** Timeout per LLM API call from `LLM_TIMEOUT_SEC`, default 300 (Stage 1 calls on `gemini-3.8-flash` took 71-148 seconds and the Stage 3 `itinerary` smoke call took 183, so no per-scenario latency target is set).
- **Determinism:** `temperature = 0.2` and a `thinking_level` per role (SPEC §7) for all LLM calls. The SDK is pinned to `google-genai>=1.73.1,<2`: 2.x and later are untested, and 3.12.0 raises network errors of another library (`httpx2`) that the retry logic does not recognise. Every call sends a `response_json_schema` and every response is validated with Pydantic. The API accepted all three schemas in live smoke calls on 2026-12-24, one per schema.
- **Resilience & Cost Cap:** Per scenario, `MAX_LOGICAL_CALLS=15` model calls and, separately, `MAX_HTTP_RETRIES=8` retries of transient errors (`429`, `500`, `502`, `503`, `504`, timeout, `httpx.TransportError`, `ConnectionError`) with backoff (`30s`, `60s`, at most 2 per call); any other error is fatal and not retried; max 1 schema-repair call on invalid JSON, and none in `cli agent` (SPEC §4, §7). The free tier of `gemini-3.8-flash` was observed to allow 20 requests per day.
- **Atomic File Writes:** Write output JSON files via `.tmp` + `os.replace` only after passing `HardOutputGuard`.
- **Security & Repo Hygiene:** Public repository. Never commit `.env`, API keys, `.venv/`, `__pycache__/`, `.runs/`, or `context_bundle.txt`. Commit `.env.example` with key names only.

## Implementation Status
Everything specified here is implemented and tested. The last code changes in `src/` were made in T6.4. FR-22 (Milestone 7) was completed and deployed to GitHub Pages on 2026-12-28. The live runs of all four scenarios were completed on 2026-12-26 (T4.3), the run of `s4` with a third alternative on 2026-12-27 (T6.2), and the files in `outputs/` and the documents that describe them were updated the same day (T6.3).

## 5. Acceptance Criteria
1. `pytest -v` passes 100% (unit, contract, mock-integration, repo hygiene) with 0 live API calls required.
2. `python3 instructions_and_data/selfValidationTool/validate.py` exits with code `0` and 0 failures across `s1`, `s2`, `s3`, `s4`.
3. `s1`, `s2`, `s3` produce `status: "feasible"` with 0 unhandled wish warnings; `s4` produces `status: "infeasible"` with >= 2 fully validated alternatives.
4. `example_trip_plan.json` (s0) has 0 `HARD_VETO`; its expected `QUALITY_REVISE` notes are listed in SPEC §6 and do not block it.
5. Prompt text in `yourProjectCode/prompts/*.txt` matches 1:1 with documentation in `your_solution/stage1..stage4/`.
