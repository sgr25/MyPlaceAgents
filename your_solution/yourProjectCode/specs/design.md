# System Design: The Trip Quest (PlaceAgents)

## 1. Chosen Architecture
**Pattern:** Hub-and-Spoke Multi-Agent Orchestration wrapped in a Deterministic Harness (4 agents total) implemented as a modular Python 3.11+ CLI package with a single entrypoint (`src/cli.py`).

- **Orchestrator (`travel_agent`):** Deterministic Python state machine managing workflow sequencing, bounded revision rounds (`1..3`), cumulative rejection memory, trace recording, hard output gating, and alternative sub-pipelines. Uses LLM only for final escalation synthesis (`violated_constraints` & `question_for_human` phrasing).
- **Specialized Agents (`budget`, `itinerary`, `compliance`):** Stateless role modules invoked only by `travel_agent`, combining scoped information visibility (Information Hiding), deterministic domain tools, and structured Pydantic LLM calls.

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
        BUD["budget Agent\nMode A: Logistics + Envelope (LLM)\nMode B: Cost Audit (code only)"]
        ITI["itinerary Agent\nDaily Schedule + Tradeoffs"]
        CMP["compliance Agent\nRules Audit + Veto Routing"]
    end

    LLM["LLMClient (google-genai)\nStructured Output + Retry + CircuitBreaker"]

    TA <--> BUD
    TA <--> ITI
    TA <--> CMP

    BUD --> PF
    BUD --> CALC
    CMP --> PF
    CMP --> COMP

    BUD --> LLM
    ITI --> LLM
    CMP --> LLM
    TA --> LLM

    TA --> TRACE
    TA --> GUARD
    GUARD -->|Pass| OUT["your_solution/outputs/\ntrip_plan_<sid>.json & trace_<sid>.json"]
    GUARD -->|Fail & round < 3| TA
    GUARD -->|0 Feasible Dest OR round == 3 Fail| ALT["AlternativeSubPipeline\n(Relax 1 Constraint -> Validate)"]
    ALT --> OUT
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
        TA->>CMP: Record compliance blockers (trace round=1)
        TA->>BUD: Record budget blockers (trace round=1)
        TA->>TA: AlternativeSubPipeline (stop at 2 valid alternatives)
        TA->>TA: Narrative (LLM, template on failure) & log action=escalate
        TA-->>GUARD: Validate infeasible payload + all alternatives
    else >= 1 feasible destination
        loop round = 1 to 3
            alt round == 1 or logistics_revision_needed
                TA->>BUD: Mode A - destination, transport, lodging
                BUD-->>TA: LogisticsProposal (code adds documents and budget envelope)
            end
            alt round == 1 or schedule_revision_needed
                TA->>ITI: Propose/Revise activities + tradeoffs (with cumulative rejection history)
                ITI-->>TA: ItineraryProposal
            end
            TA->>TA: Code checks (hard rules, budget, quality)
            alt no HARD_VETO
                TA->>CMP: Semantic check (LLM, best-effort)
                CMP-->>TA: approve | veto (quality)
                TA->>TA: Update best_hard_valid_plan
            end
            alt no HARD_VETO and no quality note
                TA->>GUARD: Final check + exact budget.total
                Note over TA: Break loop, log approve
            else round < 3
                TA->>TA: Ordered RevisionBrief + CumulativeRejectionLog (log veto)
            else round == 3 and best_hard_valid_plan exists
                TA->>GUARD: Best draft, open notes as WARNING + tradeoffs
            else round == 3
                TA->>TA: AlternativeSubPipeline + log escalate
            end
        end
    end
```

## 4. Key Component Details

### 4.1 Information Hiding Matrix (Authentic Conflict Generation)
- **`budget` (Mode A — Logistics Proposal):** Receives scenario budgets, dates, `destinations_allowed` (filtered to Pre-flight feasible set), `wishes` relevant to quiet lodging, `max_steps` for hotel accessibility, `transport.json`, `hotels.json`, and `rules.json`. Does NOT see `activities.json` in Mode A.
- **`itinerary` (Schedule Proposal):** Receives chosen `destination`, exact computed arrival/departure activity windows per traveler (`arrive + transfer_min`, `depart - buffer - transfer_min`), `activities.json` filtered to the destination, traveler `wishes`, `dietary` and `max_steps`, and the remaining activity budget envelope (group + per-traveler). Does NOT see hotel/flight pricing or passport rules.
- **`compliance` (Rules Audit):** Code produces the full `ComplianceReport` and the Hebrew veto messages. The `compliance` LLM runs only on a draft with no `HARD_VETO`, checks meaning (for example a false claim in a tradeoff) and can only ask for revision or warn.
- **`budget` (Mode B — Cost Audit):** Code only, no LLM call. Turns the deterministic `BudgetReport` into an `AuditDecision`; vetoes when group or personal caps are exceeded.

### 4.2 Ordered Veto Resolution & Oscillation Prevention
1. **Merge Findings per Round:** All code checks run on the same draft so every issue surfaces together. Levels and best-draft rules are defined in SPEC §6.
2. **Priority Routing:**
   - Violations on `destination`, `transport`, `lodging`, `documents`, or a negative remaining activity budget route to `budget` first. If `budget` updates transport/lodging, `itinerary` refreshes against the updated time windows/envelope in the same round.
   - Violations on `activities`, `hours`, `duration`, `overlap`, `dietary`, `activity_steps`, or activity-driven budget overruns route to `itinerary`.
3. **Cumulative Rejection Log:** Every rejected item/constraint is persisted across rounds and injected into subsequent revision prompts.

### 4.3 AlternativeSubPipeline (Escalation Safety)
- Triggered when Pre-flight yields 0 feasible destinations, or no draft in any round passed all `HARD_VETO` checks.
- Tries candidates from this 4-item deterministic priority list in order and stops at 2 valid alternatives:
  1. `["abroad_only"]` (if `scenario.abroad_only == True`),
  2. `["budget"]`,
  3. `["passport"]` (if any destination was blocked solely by passport),
  4. `["everyone_travels"]` (excluding only travelers whose passport/personal cap blocked a valid destination).
- `everyone_travels` excludes one traveler at a time from those reported (`PASSPORT` or `BUDGET_PERSONAL`), never all of them at once: `BUDGET_PERSONAL` can name every capped traveler when each fits alone but not together.
- Each selected candidate runs an isolated internal planning pass (max 2 internal attempts, isolated from the main `TraceRecorder` so the main trace never violates `round <= 3`).
- Only alternatives that pass `HardOutputGuard` (with their exact `relaxes` set) are retained. At least 2 valid alternatives passing `HardOutputGuard` are required; if < 2 survive, raise `ERR_ALTERNATIVES_INSUFFICIENT`.

## 5. Data Model & Storage Strategy
- **Read-Only World Index (`WorldRepository`):** Loaded once at startup into `O(1)` lookup dicts (`transport_by_id`, `hotels_by_id`, `activities_by_id`, plus `*_by_city` groupings).
- **Runtime Artifacts:**
  - Production outputs: `your_solution/outputs/trip_plan_<sid>.json` and `trace_<sid>.json` written atomically via `.tmp` + `os.replace`.
  - Debug logs & Stage 1 raw captures: `.runs/<timestamp>/` (git-ignored).

## 6. Architecture Decision Records (ADRs)
- **ADR-001 (Direct Python + Pydantic + `google-genai`):** Chosen over LangGraph/CrewAI to guarantee full control over `trace` formatting, deterministic state transitions, and fast offline Pytest execution.
- **ADR-002 (4-Agent Topology):** Combined logistics + budget into `budget` (with distinct Mode A/Mode B contracts) instead of 5 agents, reducing ping-pong across the 3-round cap since each city has only 3 hotels.
- **ADR-003 (Hybrid Deterministic Harness):** Re-implemented exact validation and costing logic cleanly inside `src/tools/` without importing `validate.py` in production `src/`.
- **ADR-004 (Unified Default Model `gemini-3.8-flash`):** Single consistent model across Stages 1–4 for clean comparison and stable JSON schemas, with `MODEL_<ROLE>` env hooks for optional future routing.
- **ADR-005 (Split-Hotel Aware Pre-flight Gate):** Pre-flight computes minimum lodging cost permitting hotel splits between `max_steps`-constrained and unconstrained travelers, preventing false-infeasible pruning.

## 7. Risks, SPOFs, Versioning & Operational Readiness
- **SPOF — Single LLM Provider (`google-genai`):** Mitigated via configurable `INTER_SCENARIO_SLEEP_SEC`, single-scenario CLI targeting (`--scenarios s4`), exponential backoff, and hard `MAX_LOGICAL_CALLS = 15`, plus cache and resume (SPEC §7).
- **Risk — Tight Personal Budget (`s2`):** Mitigated via explicit prompt guidance in `budget_propose.txt` + deterministic visibility of `remaining_per_traveler` after logistics selection.
- **Risk — Prompt Drift Between Code & Submission Docs:** Single source of truth in `yourProjectCode/prompts/*.txt`, synchronized directly into `stage1..stage4/*.md` before submission.
- **Risk — Daily Quota:** 20 requests per day observed on the free tier, below even one scenario at its worst case (23). Run scenario by scenario or switch model or plan (SPEC §7).
- **Risk — False `infeasible`:** Pre-flight may find a destination feasible while no draft passes in 3 rounds. The escalation must then say that planning did not converge, not that no plan exists.

## 8. travel_agent: Code Orchestration, One LLM Prompt
Sequencing, vetoes and gating are deterministic Python, and `travel-agent.md` says so. The `travel_agent` has one focused LLM prompt: word `question_for_human` to the organizer, explain the violated constraints, and summarize the tradeoffs in plain Hebrew (`TravelAgentNarrative`). That prompt is the full prompt recorded in `travel-agent.md`. If the call fails, code templates produce the same fields. The organizer is the traveler whose `notes` mark them as organizing the trip; otherwise a generic form is used.
