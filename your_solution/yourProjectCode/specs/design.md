# System Design: The Trip Quest (PlaceAgents)

## 1. Chosen Architecture
**Pattern:** Hub-and-Spoke Multi-Agent Orchestration wrapped in a Deterministic Harness (4 agents total) implemented as a modular Python 3.11+ CLI package with a single entrypoint (`src/cli.py`).

- **Orchestrator (`travel_agent`):** Deterministic Python state machine managing workflow sequencing, bounded revision rounds (`1..3`), cumulative rejection memory, trace recording, hard output gating, and alternative sub-pipelines. Uses LLM only for final escalation synthesis (`violated_constraints` & `question_for_human` phrasing).
- **Specialized Agents (`budget`, `itinerary`, `compliance`):** Stateless role modules invoked only by `travel_agent`, combining scoped information visibility (Information Hiding) and deterministic domain tools. `budget` and `itinerary` make structured Pydantic LLM calls; `compliance` is code only.

## 2. High-Level Architecture Diagram (HLD)

```mermaid
flowchart TD
    CLI["CLI Entrypoint (src/cli.py)"] --> Repo["WorldRepository (Read-Only JSON Index)"]
    CLI --> TA["travel_agent (State Machine Orchestrator)"]

    subgraph Harness["Deterministic Harness (Zero-LLM)"]
        PF["preflight.py\n(Destination Feasibility Gate)"]
        CALC["budget_calc.py\n(Exact Cost & Cap Engine)"]
        COMP["compliance_check.py\n(Hard Rules & Soft Wishes)"]
        GUARD["HardOutputGuard\n(Final Pre-Write Gate)"]
        TRACE["TraceRecorder\n(step 1..N, round 1..3)"]
    end

    subgraph Agents["Specialized Agents (Hub-and-Spoke)"]
        BUD["budget Agent\nLogistics Proposal (LLM)"]
        ITI["itinerary Agent\nDaily Schedule + Tradeoffs"]
        CMP["compliance Agent\nRules, Budget and Quality Audit (code only, sole veto)"]
    end

    LLM["LLMClient (google-genai)\nStructured Output + Retry + CircuitBreaker"]

    TA <--> BUD
    TA <--> ITI
    TA <--> CMP

    TA --> PF
    TA --> CALC
    CMP --> CALC
    CMP --> COMP

    BUD --> LLM
    ITI --> LLM
    TA --> LLM

    TA --> TRACE
    TA --> GUARD
    GUARD -->|Pass| OUT["your_solution/outputs/\ntrip_plan_<sid>.json & trace_<sid>.json"]
    GUARD -->|Fail| STOP
    TA -->|0 Feasible Dest| ALT["AlternativeSubPipeline\n(Relax 1 Constraint -> same agents -> Validate)"]
    ALT --> TA
    TA -->|"Non-convergence: escalate"| STOP["No output file\n(saved under .runs/, exit 1)"]
```

## 3. Orchestration Sequence & Veto Flow

```mermaid
sequenceDiagram
    participant TA as travel_agent
    participant PF as PreflightTool
    participant BUD as budget
    participant ITI as itinerary
    participant CMP as compliance
    participant GUARD as HardOutputGuard

    TA->>PF: Evaluate destinations_allowed (abroad, transport days, passports, true min cost)
    PF-->>TA: Feasible destinations + hard blockers per blocked destination

    alt 0 feasible destinations (e.g., s4)
        TA->>TA: Log propose - why each destination is blocked (round=1)
        TA->>TA: AlternativeSubPipeline via budget, itinerary, compliance (logged, aim for 3 valid, at least 2)
        TA->>TA: Narrative (LLM, template on failure) & log action=escalate (last event)
        TA-->>GUARD: Validate infeasible payload + all alternatives
    else >= 1 feasible destination
        loop round = 1 to 3
            opt round > 1
                TA->>TA: Log revise - who fixes what (ordered RevisionBrief + rejection log)
            end
            opt round == 1 or logistics_revision_needed
                TA->>BUD: Propose/Revise destination, transport, lodging
                BUD-->>TA: LogisticsProposal (code adds documents and budget envelope)
                TA->>CMP: Logistics gate (with the previous schedule, same destination only)
                CMP-->>TA: hard violation for budget = veto, round used, skip to the next round
            end
            opt no schedule yet, new destination, or findings for itinerary
                TA->>ITI: Propose/Revise activities + tradeoffs (with the fresh findings)
                ITI-->>TA: ItineraryProposal
            end
            TA->>CMP: End-of-round review (code: hard rules, budget, quality)
            CMP-->>TA: no HARD_VETO and no quality note, or veto (kind of cause in the summary)
            TA->>TA: Update best_hard_valid_plan if no HARD_VETO
            Note over TA: Leave the loop when clean or after round 3
        end
        Note over TA,CMP: Closing - every event keeps the last round number
        TA->>TA: Choose the best draft and check the empty-plan gate
        alt chosen draft passes the empty-plan gate
            TA->>TA: Log revise if it is an earlier draft
            TA->>CMP: Review the chosen draft, open notes as WARNING + tradeoffs
            CMP-->>TA: one approve that lists the open warnings
            TA->>TA: Log the final approve
            TA->>GUARD: Final check + exact budget.total
        else no hard-valid draft, or the chosen one fails the gate
            CMP-->>TA: veto on the empty plan (only if it failed the gate)
            TA->>TA: Non-convergence - log escalate, save under .runs/, exit 1
        end
    end
```

## 4. Key Component Details

### 4.1 Information Hiding Matrix
Rule: hide from an agent only what it does not need to satisfy the hard rules and quality rules of its own scope. Never hide a constraint in order to produce a veto (FR-10).
- **`budget` (Logistics Proposal, LLM):** Sees the feasible destinations with their minimum costs (`min_cost_ils`, and `min_cost_quiet_ils` with quiet hotels), dates, active travelers, `relaxes`, group and personal caps, `max_steps`, the `"שקט"` wish, code-computed fixed costs, `transport.json`, `hotels.json` and the destination rules without passport rules. Chooses the destination when several are feasible. Does NOT see activities, passports or diet. Code prepares, per destination, a table of fares, room prices for the whole stay, the time window each line leaves and who may sleep in each hotel, and, for each traveler with a personal cap, the lowest total cost of a different suitable activity on every middle day (no activity ids).
- **`itinerary` (Schedule Proposal, LLM):** Sees the chosen destination, activity windows per traveler, active travelers, `relaxes`, remaining money (group and capped travelers), the destination's activities, day and hour rules, wishes, diet and `max_steps`. Does NOT see hotel or transport prices, passports, other destinations, or whether a hotel is quiet. Code lists once who may take part in each activity, then per day what is open and the effective hours, and names every (day, traveler) with 0 or 1 suitable activities. The prompt asks for 2 different activities per traveler on a middle day; no repeats and the budget come first, and a revision must not delete valid items that got no finding. The number 2 is our design choice, not a challenge rule.
- **`compliance` (Audit, code only):** Reads the full draft, scenario and data. Returns a `ComplianceReport` and never changes the draft. Sole veto owner.
- **`travel_agent` (code):** Sees everything. Its LLM sees only the blockers and the validated alternatives.
- The free-text fields `notes` and `story` of the scenario are never sent to `budget` or `itinerary`: `notes` can reveal a passport date or a diet. Code turns what they need into typed fields.
- On revision an agent also gets its own previous proposal, the findings addressed to it, grouped (SPEC §6), and the rejection log of earlier rounds only.

### 4.2 Ordered Veto Resolution & Oscillation Prevention
1. **Merge Findings per Round:** All code checks run on the same draft so every issue surfaces together, except quality checks on a draft that is structurally broken or over budget (SPEC §6). Levels and best-draft rules are defined in SPEC §6.
2. **Priority Routing:**
   - Violations on `destination`, `transport`, `lodging`, `documents`, or a negative remaining activity budget route to `budget` first. The new logistics pass the logistics gate together with the previous schedule. `itinerary` is called in the same round only if that review has findings for it, or if the destination changed; a schedule that is still clean is kept (SPEC §6).
   - Violations on `activities`, `hours`, `duration`, `overlap`, `dietary`, `activity_steps`, or activity-driven budget overruns route to `itinerary`.
3. **Cumulative Rejection Log:** Every rejected item/constraint is persisted across rounds and injected into subsequent revision prompts.

### 4.3 AlternativeSubPipeline (Escalation Safety)
- Triggered only when Pre-flight yields 0 feasible destinations. Non-convergence builds no alternatives (SPEC §6).
- A candidate is a pair: the relaxed constraint and the traveler who stays home, if any. The pair is passed to Pre-flight, to the input builders and to the trace. When someone stays home, `compliance` reviews the candidate as a trip of the others, with `everyone_travels` in force among them. Otherwise the relaxation would let the model leave home one more traveler, who has nothing to do with the block.
- Tries candidates from this 4-item deterministic priority list in order and stops at 3 valid alternatives. When the candidates run out, 2 are enough:
  1. `["abroad_only"]` (if `scenario.abroad_only == True`),
  2. `["budget"]`,
  3. `["passport"]` (if any destination was blocked solely by passport),
  4. `["everyone_travels"]` (excluding only travelers whose passport/personal cap blocked a valid destination).
- `everyone_travels` excludes one traveler at a time, in scenario order, from those reported (`PASSPORT` or `BUDGET_PERSONAL`), never all of them at once and never anyone else, even if leaving them home would also open a destination: `BUDGET_PERSONAL` can name every capped traveler when each fits alone but not together.
- Each selected candidate runs through `budget`, `itinerary` and `compliance` with at most 2 attempts, used for hard vetoes and quality notes alike. A second attempt that ends worse returns to the better draft; open quality notes become `WARNING` with tradeoffs. The gates and the closing rules are those of the main run (SPEC §6).
- Every message is logged in the main trace, except a logistics gate that passed (SPEC §6). The summary starts with what the candidate relaxes and who stays home, for example "מועמד לחלופה, משחרר תקציב". It gets its number only when `compliance` approves it (SPEC §6). `round` counts the revision rounds of that alternative and restarts at 1, so it never exceeds 2.
- When `budget` is relaxed, the `budget` agent receives the destination's minimum cost, overall and with a quiet hotel for travelers who asked for one. Code passes the alternative's cost, the excess over the budget and that minimum to the narrative LLM, then checks that all three numbers appear in `question_for_human` and adds the missing ones in a fixed sentence, right before the sentence of the question (SPEC §6). There is no hard cap.
- When `passport` is relaxed, code adds to `question_for_human`, also right before the sentence of the question, whose passport is too short, its expiry and the required validity. The same facts, and the minimum, budget and excess of a destination over the group budget, are added to its line in `violated_constraints` (SPEC §6).
- When an alternative closes, `select_alternatives` keeps it only if a fresh review finds no `HARD_VETO` other than what its exact `relaxes` set allows, it passes the empty-plan gate (SPEC §6), and it differs from the alternatives already kept (SPEC §7). If fewer than 2 survive, log `escalate`, save the work under `.runs/`, write nothing to `outputs/` and raise `ERR_ALTERNATIVES_INSUFFICIENT` (exit `1`).
- `HardOutputGuard` runs once, on the finished output, after the tradeoffs and the narrative. It checks every alternative again, and also `budget.total`, the required fields and the trace. If it fails, no other candidate is tried: the work is saved under `.runs/`, nothing is written to `outputs/` and `ERR_OUTPUT_REJECTED` is raised (exit `1`).

## 5. Data Model & Storage Strategy
- **Read-Only World Index (`WorldRepository`):** Loaded once at startup into `O(1)` lookup dicts (`transport_by_id`, `hotels_by_id`, `activities_by_id`, plus `*_by_city` groupings).
- **Runtime Artifacts:**
  - Production outputs: `your_solution/outputs/trip_plan_<sid>.json` and `trace_<sid>.json` written atomically via `.tmp` + `os.replace`.
  - Debug logs & Stage 1 raw captures: `.runs/<timestamp>/` (git-ignored).

## 6. Architecture Decision Records (ADRs)
- **ADR-001 (Direct Python + Pydantic + `google-genai`):** Chosen over LangGraph/CrewAI to guarantee full control over `trace` formatting, deterministic state transitions, and fast offline Pytest execution.
- **ADR-002 (4-Agent Topology):** Combined logistics + budget into `budget`, which only proposes; `compliance` is the sole veto owner, money included. 4 agents instead of 5, reducing ping-pong across the 3-round cap since each city has only 3 hotels.
- **ADR-003 (Hybrid Deterministic Harness):** Re-implemented exact validation and costing logic cleanly inside `src/tools/` without importing `validate.py` in production `src/`.
- **ADR-004 (Unified Default Model `gemini-3.8-flash`):** Single consistent model across Stages 1–4 for clean comparison and stable JSON schemas, with `MODEL_<ROLE>` env hooks for optional future routing.
- **ADR-005 (Split-Hotel Aware Pre-flight Gate):** Pre-flight computes minimum lodging cost permitting hotel splits between `max_steps`-constrained and unconstrained travelers, preventing false-infeasible pruning.

## 7. Risks, SPOFs, Versioning & Operational Readiness
- **SPOF — Single LLM Provider (`google-genai`):** Mitigated via configurable `INTER_SCENARIO_SLEEP_SEC`, single-scenario CLI targeting (`--scenarios s4`), exponential backoff, and hard `MAX_LOGICAL_CALLS = 15`, plus cache and resume (SPEC §7).
- **Risk — Tight Personal Budget (`s2`):** Mitigated via explicit prompt guidance in `budget_propose.txt` to leave activity money for travelers with a personal cap, deterministic visibility of `remaining_per_traveler` after logistics selection, and a `WARNING` when a middle day stays empty for lack of money.
- **Risk — Prompt Drift Between Code & Submission Docs:** Single source of truth in `yourProjectCode/prompts/*.txt`, synchronized directly into `stage1..stage4/*.md` before submission.
- **Risk — Daily Quota:** 20 requests per day observed on the free tier, below even one scenario at its worst case (23). Run scenario by scenario or switch model or plan (SPEC §7).
- **Risk — False `infeasible`:** Pre-flight may find a destination feasible while no draft passes in 3 rounds. This is non-convergence, never `infeasible`: no output file is written, and the run exits `1` (SPEC §6).

## 8. travel_agent: Code Orchestration, One LLM Prompt
Sequencing, vetoes and gating are deterministic Python, and `travel-agent.md` says so. The `travel_agent` has one focused LLM prompt: word `question_for_human` to the organizer and explain the violated constraints in plain Hebrew (`TravelAgentNarrative`). It runs only when Pre-flight found no feasible destination and at least two alternatives were validated. A feasible plan and non-convergence make no `travel_agent` LLM call, and non-convergence has no narrative at all. That prompt is the full prompt recorded in `travel-agent.md`. If the call fails, or its answer fails the code checks (SPEC §6), code templates produce the same fields. The organizer is the traveler whose `notes` mark them as organizing the trip; otherwise a generic form is used.

## 9. Control Room Site (Static Replay)

```mermaid
flowchart LR
    OUT["your_solution/outputs/"] --> EXP["scripts/export_site_data.py"]
    DATA["instructions_and_data/"] --> EXP
    DOCS["failure-log.md, roles.md, travel-agent.md"] --> EXP
    SRC["src/ (imported, unchanged)"] --> EXP
    CACHE["demo_cache/, prompts/ (replay, read only)"] --> EXP
    ASSETS["web/images/credits.json"] --> EXP
    EXP --> JSON["web/data/site_data.json"]
    JSON --> WEB["web/ (HTML, CSS, JS)"]
    WEB --> PAGES["GitHub Pages"]
```

- **One direction:** the site reads the submission and nothing reads the site. `src/` does not know about `web/` or `scripts/`, and the submitted files stay valid without them.
- **Logic stays in Python:** the export reuses the calculator, Pre-flight and the Hebrew wording of `src/`. The page only displays, so a number on the screen cannot differ from the one that was validated.
- **Stale data:** the JSON is committed, so that Pages needs no Python. STD-65 fails when it no longer matches the outputs.
- **Entrypoint:** the export is a standalone script, like `stage1_baseline.py`, and not a `src.cli` subcommand, because it is not part of a run.
- **ADR-006 (No framework, no build):** chosen over a React or bundled site. There is one page and one data file, and the folder that is reviewed is exactly the folder that is published.
- **ADR-007 (Replay for the rejected drafts):** `outputs/` holds only the approved plans, so "what changed" needs the drafts. The export calls `_Run.plan()` on the saved answers instead of keeping a second copy of the drafts in git, which could go stale. `_Run` is internal to `src/`, and a change to it can break the export. That is accepted because it breaks loudly: the replay must equal `outputs/`. The replay takes about one second for all four scenarios.
- **ADR-008 (One `app.js`):** not split into modules in Milestone 8. A split gives the user nothing, and `type="module"` is blocked on `file://` and depends on the MIME type of the local server.
- **Narrow exceptions:** a local font and gradients in the logo need `url(...)`. STD-66 allows exactly the two forms of SPEC §8 and keeps the general ban, in addition to the Content-Security-Policy.
- **Layout (Milestone 7, replaced by the next item when Milestone 8 is published):** a light theme. `travel_agent` is in the center with the three agents around it, then the step card and the timeline, then the result, and at its bottom the quiet section "פערים ומגבלות מתועדים". An action is always shown by a word and an icon and not by color alone, and animation stops under `prefers-reduced-motion`.
- **Layout (Milestone 8):** hero, challenges, travelers, the replay stage, the result, then the footer, which holds the image credits in a closed `<details>`. The stage and the timeline are low enough to be seen together, and a step card with a long text scrolls inside itself. The stage takes the soft color of the action of the current step. The tabs of the result work with the keyboard and follow the ARIA tabs pattern, and the arrow keys inside them do not move the replay. Dark blue (`--ink`) carries the structure and the active tab. Purple (`--brand-plum`) belongs to the brand layer at the top only, and pink to the brand and the main button.
- **Brand against status (Milestone 8):** the action colors stay as they were, and the surface tells the two apart. The main button is a solid fill with white text. An action is always a soft tag: pastel background, colored text, border, icon and word, never a solid fill (SPEC §8).
- **Rollback:** for Milestone 8, revert its commits on `main`, and Pages publishes the site of Milestone 7 again. For the whole site, also revert Milestone 7 and turn Pages off. No submitted file is affected.
