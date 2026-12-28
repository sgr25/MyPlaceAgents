# Formal Specification & Test Design (SPEC.md)

## 1. Domain & World Contracts (Read-Only Input)

```json
{
  "$id": "internal://world_rules_invariants",
  "world_version": "1.0",
  "currency": "ILS",
  "room_types": { "single": 1, "double": 2 },
  "timing": {
    "flight_checkin_buffer_min": 180,
    "bus_buffer_min": 30
  },
  "valid_destinations": ["ETH", "ATH", "LON"],
  "valid_relax_keys": ["budget", "passport", "abroad_only", "everyone_travels"],
  "valid_trace_actions": ["propose", "veto", "revise", "approve", "escalate"],
  "max_rounds": 3
}
```

### 1.1 Wish-to-Rule Mapping (Generic, No Hardcoded Names)
Soft-wish checks MUST key off each traveler's `wishes` tokens. Production `src/` MUST NOT hardcode traveler IDs or names.

| Scenario Wish Token | Deterministic Check |
| :--- | :--- |
| `"טבע"` | At least 1 scheduled activity for traveler with `activity.category == "nature"` |
| `"חיי לילה"` | At least 1 scheduled activity for traveler with `activity.category == "nightlife"` |
| `"שקט"` | All lodging nights for traveler in hotels with `hotel.quiet == true` |

## 2. Internal Agent Contracts (Pydantic v2 Schemas)

All internal agent responses MUST conform strictly to these schemas (`model_config = ConfigDict(extra="forbid")`):

```python
from typing import Literal, Optional
from pydantic import BaseModel, ConfigDict, Field

CityCode = Literal["ETH", "ATH", "LON"]
RoomType = Literal["single", "double"]
ActionType = Literal["propose", "veto", "revise", "approve", "escalate"]
RelaxKey = Literal["budget", "passport", "abroad_only", "everyone_travels"]
AgentName = Literal["travel_agent", "budget", "itinerary", "compliance"]

class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

class TransportBooking(StrictModel):
    transport_id: str
    date: str  # ISO YYYY-MM-DD
    traveler_ids: list[str]

class RoomAssignment(StrictModel):
    room_type: RoomType
    traveler_ids: list[str]

class LodgingBooking(StrictModel):
    hotel_id: str
    check_in: str   # ISO YYYY-MM-DD
    check_out: str  # ISO YYYY-MM-DD
    rooms: list[RoomAssignment]

class DocumentBooking(StrictModel):
    doc_id: str
    traveler_ids: list[str]

class ActivityItem(StrictModel):
    activity_id: str
    start: str  # HH:MM
    end: str    # HH:MM
    traveler_ids: list[str]

class DaySchedule(StrictModel):
    date: str  # ISO YYYY-MM-DD
    items: list[ActivityItem]

class TradeoffItem(StrictModel):
    traveler_id: Optional[str] = None
    issue: str
    decision: str
    reason: str

class BudgetSummary(StrictModel):
    total: int
    by_category: dict[str, int]  # transport, lodging, activities, documents, local_transport

class LogisticsProposal(StrictModel):
    destination: CityCode
    traveler_ids: list[str]
    transport: list[TransportBooking]
    lodging: list[LodgingBooking]
    summary_he: str  # why this destination, transport and hotels; becomes the summary of the propose event

class ItineraryProposal(StrictModel):
    days: list[DaySchedule]
    tradeoffs: list[TradeoffItem] = Field(default_factory=list)
    summary_he: str

class ViolationDetail(StrictModel):
    code: Literal[
        "DESTINATION", "ABROAD_ONLY", "EVERYONE_TRAVELS", "PASSPORT",
        "DOCUMENTS", "TRANSPORT", "LODGING", "GROUNDING", "ACTIVITY_CLOSED",
        "ACTIVITY_HOURS", "ACTIVITY_DURATION", "STEPS", "DIETARY",
        "TIMING", "OVERLAP", "BUDGET_GROUP", "BUDGET_PERSONAL", "SOFT_WISH",
        "DUPLICATE_SAME_DAY", "EMPTY_DAY", "REPEAT_ACTIVITY", "QUIET_NIGHTLIFE"
    ]
    severity: Literal["HARD_VETO", "QUALITY_REVISE", "WARNING"]
    target_agent: Literal["budget", "itinerary"]
    message_he: str
    offending_ids: list[str] = Field(default_factory=list)
    dates: list[str] = Field(default_factory=list)  # every ISO date the finding is about

class TravelAgentNarrative(StrictModel):
    violated_constraints: list[str] = Field(default_factory=list)  # non-empty when infeasible
    question_for_human: Optional[str] = None  # required when infeasible

class AlternativePlan(StrictModel):
    relaxes: list[RelaxKey] = Field(min_length=1)
    destination: CityCode
    traveler_ids: list[str]
    transport: list[TransportBooking]
    lodging: list[LodgingBooking]
    days: list[DaySchedule]
    documents: list[DocumentBooking]
    tradeoffs: list[TradeoffItem] = Field(default_factory=list)
    budget: BudgetSummary

class TripPlanOutput(BaseModel):
    scenario_id: str
    status: Literal["feasible", "infeasible"]
    destination: Optional[CityCode] = None
    traveler_ids: Optional[list[str]] = None
    transport: Optional[list[TransportBooking]] = None
    lodging: Optional[list[LodgingBooking]] = None
    days: Optional[list[DaySchedule]] = None
    documents: Optional[list[DocumentBooking]] = None
    tradeoffs: Optional[list[TradeoffItem]] = None
    budget: Optional[BudgetSummary] = None
    violated_constraints: Optional[list[str]] = None
    question_for_human: Optional[str] = None
    alternatives: Optional[list[AlternativePlan]] = None

class TraceEvent(StrictModel):
    step: int = Field(ge=1)
    agent: AgentName
    action: ActionType
    summary: str = Field(min_length=1)
    round: int = Field(ge=1, le=3)

class TripDates(StrictModel):
    start_date: str  # ISO YYYY-MM-DD
    end_date: str    # ISO YYYY-MM-DD
    origin: str
    note: Optional[str] = None

class Traveler(StrictModel):
    id: str
    name: str
    passport_expires: str  # ISO YYYY-MM-DD
    max_steps: Optional[int] = None
    dietary: Optional[str] = None
    personal_budget_ils: Optional[int] = None
    wishes: list[str] = Field(default_factory=list)
    notes: Optional[str] = None

class Scenario(StrictModel):
    scenario_id: str
    title: str
    story: str
    today: str
    trip: TripDates
    group_budget_ils: int
    abroad_only: bool
    currency: str
    destinations_allowed: list[CityCode]
    travelers: list[Traveler]

class PlanDraft(StrictModel):
    destination: CityCode
    traveler_ids: list[str]
    transport: list[TransportBooking]
    lodging: list[LodgingBooking]
    days: list[DaySchedule]
    documents: list[DocumentBooking]
    tradeoffs: list[TradeoffItem] = Field(default_factory=list)

class DestinationFeasibility(StrictModel):
    destination: CityCode
    feasible: bool
    blockers: list[ViolationDetail] = Field(default_factory=list)
    min_cost_ils: Optional[int] = None
    min_cost_quiet_ils: Optional[int] = None  # same, with a quiet hotel for every "שקט" traveler; None if impossible

class BudgetReport(StrictModel):
    total: int
    by_category: dict[str, int]
    per_traveler: dict[str, int]
    remaining_group_ils: int
    remaining_per_traveler_ils: dict[str, Optional[int]]
    violations: list[ViolationDetail] = Field(default_factory=list)

class TimeWindow(StrictModel):
    start_date_earliest_min: int
    end_date_latest_min: int

class ComplianceReport(StrictModel):
    hard_violations: list[ViolationDetail] = Field(default_factory=list)
    quality_notes: list[ViolationDetail] = Field(default_factory=list)  # QUALITY_REVISE
    soft_warnings: list[ViolationDetail] = Field(default_factory=list)
    traveler_windows: dict[str, TimeWindow] = Field(default_factory=dict)

# Agent inputs: exactly what an agent sees, and exactly what test_input.json holds.
class FindingLine(StrictModel):
    severity: Literal["HARD_VETO", "QUALITY_REVISE"]
    code: str
    dates: list[str]
    ids: list[str]           # sorted, without the traveler
    traveler_ids: list[str]
    message_he: str

class Revision(StrictModel):
    round: int = Field(ge=2, le=3)
    findings: list[FindingLine]       # HARD_VETO first
    earlier_rounds: list[FindingLine] = Field(default_factory=list)

class LineOption(StrictModel):
    transport_id: str
    direction: Literal["outbound", "return"]
    mode: str
    date: str
    price_pp_ils: int
    first_start: Optional[str] = None  # outbound: earliest activity start on the first day
    last_end: Optional[str] = None     # return: latest activity end on the last day

class HotelOption(StrictModel):
    hotel_id: str
    name: str
    stars: int
    quiet: bool
    notes: str
    stay_price_ils: dict[RoomType, int]  # per room, all nights
    eligible_traveler_ids: list[str]

class DestinationOption(StrictModel):
    destination: CityCode
    min_cost_ils: int
    min_cost_quiet_ils: Optional[int] = None
    fixed_cost_pp_ils: int             # documents and local transport
    transport: list[LineOption]
    hotels: list[HotelOption]
    middle_days_min_ils: dict[str, Optional[int]]  # capped travelers only; None if impossible

class BudgetTraveler(StrictModel):
    id: str
    name: str
    max_steps: Optional[int] = None
    personal_budget_ils: Optional[int] = None
    wants_quiet: bool

class BudgetInput(StrictModel):
    start_date: str
    end_date: str
    group_budget_ils: int
    relaxes: list[RelaxKey] = Field(default_factory=list)
    travelers: list[BudgetTraveler]
    destinations: list[DestinationOption]
    previous: Optional[LogisticsProposal] = None
    revision: Optional[Revision] = None

class ItineraryTraveler(StrictModel):
    id: str
    name: str
    wishes: list[str]
    dietary: Optional[str] = None
    max_steps: Optional[int] = None
    remaining_ils: Optional[int] = None  # None: no personal cap
    first_start: str
    last_end: str

class ActivityOption(StrictModel):
    activity_id: str
    name: str
    category: str
    price_pp_ils: int
    duration_min: int
    eligible_traveler_ids: list[str]   # steps and diet

class OpenSlot(StrictModel):
    activity_id: str
    open: str
    close: str

class DayOptions(StrictModel):
    date: str
    open_activities: list[OpenSlot]

class Bottleneck(StrictModel):
    date: str
    traveler_id: str
    activity_ids: list[str] = Field(max_length=1)

class ItineraryInput(StrictModel):
    destination: CityCode
    relaxes: list[RelaxKey] = Field(default_factory=list)
    remaining_group_ils: int
    travelers: list[ItineraryTraveler]
    activities: list[ActivityOption]
    days: list[DayOptions]
    bottlenecks: list[Bottleneck]
    previous: Optional[ItineraryProposal] = None
    revision: Optional[Revision] = None

class ComplianceInput(StrictModel):
    scenario: Scenario
    draft: PlanDraft
    relaxes: list[RelaxKey] = Field(default_factory=list)

class BlockedDestination(StrictModel):
    name: str
    reasons_he: list[str] = Field(min_length=1)  # Pre-flight blocker messages, with the name instead of the code
    min_cost_ils: Optional[int] = None           # Pre-flight
    over_group_budget_ils: Optional[int] = None  # only with BUDGET_GROUP: min_cost_ils minus the group budget

class NarrativeAlternative(StrictModel):
    number: int
    relaxes: list[RelaxKey]
    destination_name: str
    not_travelling: list[str] = Field(default_factory=list)              # names
    total_ils: int                                                       # compute_budget
    group_excess_ils: Optional[int] = None                               # only when over the group budget
    personal_excess_ils: dict[str, int] = Field(default_factory=dict)    # name -> amount over the cap
    min_cost_ils: Optional[int] = None                                   # Pre-flight, only when budget is relaxed
    min_cost_quiet_ils: Optional[int] = None

class NarrativeInput(StrictModel):
    organizer_name: Optional[str] = None  # None: use a generic form
    group_budget_ils: int
    blocked: list[BlockedDestination] = Field(min_length=1)
    alternatives: list[NarrativeAlternative] = Field(min_length=2)
```

`WorldRepository` is the read-only in-memory index defined in `design.md` §5; it is not a Pydantic output schema.

## 3. Deterministic Tool Interfaces

### 3.1 `preflight_check`
- **Signature:** `preflight_check(world: WorldRepository, scenario: Scenario, relax: set[RelaxKey] = set(), active_traveler_ids: list[str] | None = None) -> list[DestinationFeasibility]`
- **Exact Minimum Lodging Algorithm:** Partition `active_travelers` into `constrained` (`max_steps is not None`) and `unconstrained` (`max_steps is None`). Enumerate valid room combinations across city hotels respecting `hotel.steps <= traveler.max_steps` and room capacities (`1` or `2`). Select minimum total group cost where every traveler's total minimum cost (`cheapest_outbound + cheapest_return + mandatory_docs + local_transport + hotel_share`) satisfies `personal_budget_ils` (unless `"budget"` in `relax`).
- **Required passport validity:** `passport_required_until(rule, trip_end) -> date | None` is the only place in Pre-flight and in the narrative that turns a passport rule into a date: `schengen` adds the months of the rule to the end of the trip, `valid_through_stay` is the end of the trip, no rule is `None`. The blocker messages do not hold the date, because they appear in the traces of every scenario.
- **Budget blockers:** `BUDGET_GROUP` (`offending_ids=[destination]`) when the cheapest trip exceeds the group budget; `BUDGET_PERSONAL` (`offending_ids=[traveler_id, destination]`) for each traveler whose cap no room plan meets, or for every capped traveler when each fits alone but not all at once.

### 3.2 `compute_budget`
- **Signature:** `compute_budget(world: WorldRepository, scenario: Scenario, draft: PlanDraft, relax: set[RelaxKey] = set()) -> BudgetReport`
- **Returns:** `total`, `by_category`, `per_traveler`, `remaining_group_ils`, `remaining_per_traveler_ils`, `violations` (`BUDGET_GROUP`, `BUDGET_PERSONAL`).
- **Routing:** a violation targets `budget` when the cost without activities already breaks the cap, otherwise `itinerary`.
- **Exact integers:** `total` and every `by_category` / `per_traveler` amount MUST be integers with **0 ILS delta** against `validate.py`.

### 3.3 `validate_compliance`
- **Signature:** `validate_compliance(world: WorldRepository, scenario: Scenario, draft: PlanDraft, relax: set[RelaxKey] = set()) -> ComplianceReport`
- **Returns:** `hard_violations`, `soft_warnings`, `traveler_windows` (`start_date_earliest_min`, `end_date_latest_min`).
- **GROUNDING mapping:** Unknown catalog IDs and cross-city IDs (activity, hotel, or transport belonging to another destination) MUST be reported as hard `GROUNDING`.
- **FR-08 extras required in unit tests:** `destinations_allowed`, lodging `check_out > check_in`, missing room type on the booked hotel, city mismatch, unknown traveler IDs, and activity/lodging dates outside the trip.

### 3.4 Shared rules and agent inputs
- **`src/tools/eligibility.py`:** one function each for effective hours, steps and vegetarian food. `compliance_check.py`, `quality_check.py` and the input builders all use them; no copy of these rules elsewhere.
- **`src/tools/agent_inputs.py`:** `build_budget_input`, `build_itinerary_input`, `build_narrative_input` and `group_findings`. Deterministic, no LLM.
- **Precondition of `build_itinerary_input`:** the logistics alone, with no activities, have no hard violation under the same `relaxes`, budget included. Otherwise it raises `ValueError` that names the violation codes, instead of a `KeyError` or a false time window. The logistics gate (§6) keeps the orchestrator from getting there, so the error means a bug in the code.
- **Bottleneck:** a (middle day, traveler) with at most one activity that is open, within steps and diet, and not nightlife for a traveler who wishes `"שקט"`.
- **`src/orchestrator/narrative.py`:** the narrative call, the checks of its answer and the FR-21 templates (rules in §6).
- **`middle_days_min_ils`:** the lowest total price of one suitable activity per middle day, all different.

### 3.5 Agent modules (`src/agents/`)
Stateless. Each takes its input model from §2 and returns its output model, so the CLI and the orchestrator call the same function.
- **`budget_agent.propose(client, BudgetInput) -> LogisticsProposal`** and **`itinerary_agent.propose(client, ItineraryInput) -> ItineraryProposal`:** one structured LLM call each, for a first proposal and for a revision alike. They return the model's proposal unchanged: `compliance` finds rule violations, not the proposing agent.
- **`compliance_agent.review(world, ComplianceInput) -> ComplianceReport`:** `review_draft` with the input's `relaxes`. It has no client parameter, so it cannot call an LLM, and it never changes the draft.

## 4. CLI Contract & Error Codes

| Command | Arguments | Exit Codes |
| :--- | :--- | :--- |
| `python -m src.cli agent` | `--name <budget\|itinerary\|compliance>` `--input <file>` `--output <file>` | `0`: valid output, `1`: schema failure, `2`: config/API error |
| `python -m src.cli run` | `--scenarios <id> ...` `--out ../outputs` `--sleep 1.0` `--force` (redo finished scenarios) `--no-cache` `--demo` (saved answers only) | `0`: every scenario has a valid final output, `1`: to investigate, `2`: fix the environment or wait, then run again |

`agent` reads `--input` as the agent's input model and never rebuilds it from a scenario. It writes only the schema output to `--output`, and prints the model, thinking level, date and call count for copying into `agent.md`, with the tokens and `finish_reason` of each answer, and one line per HTTP request with its duration and outcome (§7), also when the run fails. An input that does not fit its model is a schema failure (`1`); a file that cannot be read or written is `2`. On any failure nothing is written to `--output`, and the summary is still printed. It uses no response cache, so a second attempt is a real one.

`agent` runs with `schema_retries=0`: an answer that does not fit the schema is a visible failure of that attempt (`1`), never repaired silently. Transient errors keep the limits of §7, so one run sends at most 3 requests, and the summary lists the code of each HTTP error. The raw text of a rejected or truncated answer is saved under `.runs/agent/`.

`--scenarios` defaults to every scenario file in the scenarios folder, sorted by name; no scenario id is written in `src/`. An unknown id exits `2` before any call.

**Exit codes of `run`.** Each scenario gets one code, and the error code behind it is printed. If they differ, the highest one is the exit code of the command.

| Code | Causes | The other scenarios |
| :--- | :--- | :--- |
| `0` | Valid final output, written now or skipped because it was already finished (§7) | continue |
| `1` | `ERR_OUTPUT_REJECTED`, `ERR_ALTERNATIVES_INSUFFICIENT`, `ERR_NOT_CONVERGED`, `ERR_LLM_OUTPUT_TRUNCATED`, `ERR_LLM_SCHEMA_VIOLATION` | continue |
| `2` | `ERR_CIRCUIT_BREAKER_TRIPPED` | continue |
| `2` | `ERR_LLM_API_TRANSIENT`, `ERR_RETRY_LIMIT`, `ERR_DAILY_QUOTA`, `ERR_LLM_API_FATAL` | stop, because they all call the same server; the rest are reported as not run |
| `2` | `ERR_CONFIG_MISSING_KEY`, `ERR_WORLD_SCHEMA_INVALID`, a file that cannot be read or written | stop; the rest are reported as not run |

- A truncated answer is `1` here and `2` in `agent`, whose contract does not change.
- **Narrative exception:** if the infeasible narrative call fails for any reason, the templates are used, the output is written and that scenario is `0`. If the reason was an error that stops the others, the scenarios after it still stop and are `2`.
- `--force` runs finished scenarios too. `--no-cache` does not read the cache but still writes to it (§7).
- `--demo` runs the whole team from the saved answers in `demo_cache/`, found next to `src/` and not through the working directory. It needs no key and sends no request.
  - The settings are the defaults in the code. `.env` and the environment are not read.
  - It always plans again. The output goes to `.runs/demo`, or to `--out`. A folder that resolves to `your_solution/outputs/`, or is inside it, exits `2` before anything runs, and so does `--demo` with `--no-cache`.
  - A missing answer means that the saved answers do not match the code: the scenario ends with `ERR_LLM_API_FATAL` and `2`. The narrative exception does not apply here: with no saved narrative nothing is written, and no template is used.
  - The two output files of every requested scenario are removed before the first one runs, so a demo that fails never leaves files of an earlier one.
- The summary of each scenario (FR-15) also shows its exit code and error code, how many answers came from the cache, and one line per HTTP request (§7).

### Error Codes (`src/errors.py`)
- `ERR_CONFIG_MISSING_KEY`, `ERR_WORLD_SCHEMA_INVALID`, `ERR_LLM_API_TRANSIENT`, `ERR_LLM_API_FATAL`, `ERR_LLM_SCHEMA_VIOLATION`, `ERR_CIRCUIT_BREAKER_TRIPPED`, `ERR_ALTERNATIVES_INSUFFICIENT`, `ERR_RETRY_LIMIT`, `ERR_DAILY_QUOTA`, `ERR_LLM_OUTPUT_TRUNCATED`, `ERR_NOT_CONVERGED` (non-convergence, §6), `ERR_OUTPUT_REJECTED` (the finished plan failed `HardOutputGuard`).

## 5. Software Test Design (STD) Matrix

| Test ID | Layer | Scenario / Condition | Expected Result |
| :--- | :--- | :--- | :--- |
| **STD-01** | Unit (`budget_calc`) | `example_trip_plan.json` against `example_scenario.json` | Exact `total == 17475`, `transport == 2000`, `lodging == 8400`, `activities == 7075`, `documents == 0`, `local_transport == 0`. |
| **STD-02** | Unit (`budget_calc`) | Single occupant in `double` room (`price=700`, 4 nights) | Occupant charged full `2800` ILS (not `1400`). |
| **STD-03** | Unit (`budget_calc`) | `LON` 5-day / 4-night trip for 5 travelers | `local_transport == 70 * 5 * 5 == 1750` (uses `nights + 1`, not `nights`). |
| **STD-04** | Unit (`preflight`) | Real `s1`–`s4` scenarios | `ATH` blocked by `PASSPORT` in `s1`–`s4`; `s4` returns 0 feasible destinations (`ETH`: `abroad_only`, `ATH`: `passport`, `LON`: `budget`); `s2` `ETH` is feasible and reports split-hotel true minimum `min_cost_ils == 6240`. |
| **STD-05** | Unit (`preflight`) | `s4` with `relax={"abroad_only"}`, `{"budget"}`, `{"passport"}` | Each yields >= 1 feasible destination (`ETH`, `LON`, `ATH` respectively). |
| **STD-06** | Unit (`compliance`) | Hotel or activity with `steps > max_steps` (e.g., `A-ETH-03` 40 steps for Dana) | Hard violation `STEPS`, `target_agent="itinerary"` (or `"budget"` for hotel). |
| **STD-07** | Unit (`compliance`) | Vegetarian traveler at `A-ETH-05` / `A-ETH-09` (`vegetarian_ok=false`) | Hard violation `DIETARY`, `target_agent="itinerary"`. |
| **STD-08** | Unit (`compliance`) | `ETH` Friday `A-ETH-06` scheduled `14:00-15:30` (`hours_override` closes `15:00`) | Hard violation `ACTIVITY_HOURS`. |
| **STD-09** | Unit (`compliance`) | `ETH` Saturday `A-ETH-06` (closed on `sat`) or transport on `sat` | Hard violation `ACTIVITY_CLOSED` / `TRANSPORT`. |
| **STD-10** | Unit (`compliance`) | `LON` missing `DOC-UK-ETA` for 1 traveler | Hard violation `DOCUMENTS`, `target_agent="budget"`. |
| **STD-11** | Unit (`compliance`) | Return flight `T-LON-R2` (`17:30`), activity ends `13:30` (max allowed `13:15`) | Hard violation `TIMING`. |
| **STD-12** | Unit (`compliance`) | Overlapping activities for same traveler on same date | Hard violation `OVERLAP`. |
| **STD-13** | Unit (`compliance`) | Unknown ID `A-ATH-77` or cross-city ID `A-ETH-01` in `LON` plan | Hard violation `GROUNDING`. |
| **STD-14** | Unit (`compliance`) | Traveler wishing `"שקט"` placed in `quiet=false` hotel | Soft warning `SOFT_WISH`. |
| **STD-15** | Integration (Mock LLM) | Round 1 `compliance` hard veto -> Round 2 `itinerary` revise -> approve | `status="feasible"`, exact `budget.total`. `trace`: `propose` x3 and `veto` in Round 1; `travel_agent` `revise`, `itinerary` `revise`, `compliance` `approve` and `travel_agent` `approve` in Round 2. A `compliance` quality rejection while a round is left is also `veto`. Facts written by code come before the model's reason. |
| **STD-16** | Integration (Mock LLM) | Cumulative rejection memory check across Rounds 1 -> 2 -> 3 | Round 2 & 3 prompts include all prior `offending_ids` and violation messages. |
| **STD-17** | Integration (Mock LLM) | `HARD_VETO` in all 3 rounds | Non-convergence: stops at `round=3`, last event `escalate` in Round 3, no `approve`, no alternatives, no narrative call. Nothing in `outputs/`; trace and drafts under `.runs/`. |
| **STD-18** | Integration (Mock LLM) | `s4` Pre-flight 0 feasible destinations | First event: `travel_agent` `propose` with the blockers, no `veto` for them. `budget`, `itinerary` and `compliance` events of each alternative are logged with its prefix, `round` restarts at 1 and stays <= 2, also when attempt 2 returns to the draft of attempt 1. A dropped candidate stays in the trace with its prefix, without a number, and ends with `veto`; each number appears in exactly one `approve` and matches the output. `everyone_travels` excludes only a traveler named by a `PASSPORT` or `BUDGET_PERSONAL` blocker, one at a time. Last event `escalate` in Round 1. Aims for 3 fully validated alternatives and stops there: `abroad_only`, `budget`, `passport` in `s4`. If the third is dropped the next candidate is tried. When the candidates run out, 2 are enough and 1 is an error. |
| **STD-19** | Contract / Hygiene | Scan repo files & validate schemas | No `.env` tracked, `.env.example` exists with empty values, no `AIza`/`sk-` secrets, `TraceEvent(round=4)` raises `ValidationError`. |
| **STD-20** | E2E (Live API) | `cli run --scenarios s1 s2 s3 s4` followed by `validate.py` | Exit code `0`, 0 failures, `s1..s3` feasible, `s4` infeasible with 3 valid alternatives, or 2 if no other candidate passed. Default `pytest` stays 100% offline; STD-20 runs live only in T4.3. |
| **STD-21** | Regression (`compliance`, `budget`) | `example_trip_plan.json` (s0) | 0 `HARD_VETO`. Quality notes equal the list in §6 and do not block. |
| **STD-22** | Unit (quality) | Same `activity_id` twice on one day, not overlapping | `QUALITY_REVISE`; none for food with no suitable alternative. |
| **STD-23** | Unit (quality) | Middle day empty while a suitable activity exists | `QUALITY_REVISE`; `WARNING` when only money rules out every activity; arrival and departure days never. |
| **STD-24** | Unit (quality) | Repeat across days with and without an alternative | `QUALITY_REVISE` / nothing. |
| **STD-25** | Unit (quality) | `"שקט"` traveler at nightlife, with and without a matching tradeoff | `QUALITY_REVISE` in both cases. |
| **STD-26** | Integration (Mock LLM) | Quality note still open in the last allowed round, whose draft is the best one | `status="feasible"`, level `WARNING`, exactly one code tradeoff per note, never `infeasible`. No `veto` in that round. |
| **STD-27** | Integration (Mock LLM) | Round 2 hard-valid; Round 3 breaks a hard constraint, or is only worse in quality, or fails at the logistics gate | Round 2 draft returned. Round 3 ends with `veto` (hard violation only), `travel_agent` `revise` that names Round 2 and the reason (with the open findings of a legal Round 3 draft), one `compliance` `approve` and one `travel_agent` `approve`. No event has `round=4`. |
| **STD-28** | Integration (Mock LLM) | Any draft reviewed by `compliance` | No LLM call is made by `compliance`. |
| **STD-29** | Unit (`llm_client`) | Transient errors, schema repair, daily quota, cache hit | Logical calls (15) and HTTP retries (8) are counted and logged separately; a daily quota error is not retried; a cache hit counts as neither. |
| **STD-30** | Integration (Mock LLM) | Interrupted run started again | Finished scenarios skipped, cached calls not repeated: only the failed call and those after it are sent. A saved plan that fails the empty-plan gate is not finished. |
| **STD-31** | Integration (Mock LLM) | `travel_agent` LLM call fails | Template narrative; organizer name from the scenario, generic form if none. |
| **STD-32** | Unit (documents) | Destination with and without required documents | Built by code, one entry per `doc_id`, each traveler once. |
| **STD-33** | Unit (compliance) | Empty or repeated `traveler_ids`, empty room, activity with no participants, excluded traveler left in a booking | Hard violation (`EVERYONE_TRAVELS`, `GROUNDING` or `LODGING`), also under `everyone_travels`. |
| **STD-34** | Unit (compliance) | Room type the hotel does not have, in `review_draft` | `LODGING` veto, no exception. |
| **STD-35** | Unit (`budget_calc`) | Cap broken by logistics alone / only with activities | `target_agent` `budget` / `itinerary`. |
| **STD-36** | Unit (`preflight`) | Only one traveler's cap cannot be met | `BUDGET_PERSONAL` with `[traveler_id, destination]`. |
| **STD-37** | Unit (quality) | Repeated date in `days`; shared meal swap; quiet hotel dearer than the cheapest | All items checked; difference paid per diner; `WARNING` only below the quiet-hotel minimum. |
| **STD-38** | Unit (best draft) | Many wishes unmet vs. one activity repeated by the whole group; a note with fewer than 2 ids | The repeat draft wins; demotion does not fail. |
| **STD-39** | Unit (`llm_client`) | Non-transient error, unconfigured client, daily-quota wordings, repair prompt, `thinking_level` | `ERR_LLM_API_FATAL` with the key redacted and no retry; quota not retried; the validation error is in the repair prompt; `thinking_level` is sent and is part of the cache key; a network drop (`httpx.TransportError`, `ConnectionError`) is retried, also when the installed SDK itself raises it. |
| **STD-40** | Unit (`preflight`) | `s4` with `relax={"budget"}` | `LON`: `min_cost_ils == 21305`, `min_cost_quiet_ils == 22185`. |
| **STD-41** | Integration (Mock LLM) | Alternative that relaxes `budget` | `question_for_human` carries the cost, the excess and the minimum, all computed by code, also when the LLM text omits them. For an alternative that relaxes `passport` code adds the name of every traveler whose passport is too short for that destination, its expiry and the required validity. Everything code adds comes before the sentence of the question, so the question stays last; a date inside that sentence does not split it. Still exactly one question mark. No name or date that is already written is added again. |
| **STD-42** | Integration (Mock LLM) | A call fails 3 times with a transient error, or the call limit is reached, with and without a hard-valid draft | The scenario stops with that error, no further call and nothing in `outputs/`; the best draft, if any, is under `.runs/`; a rerun resumes it. If the failing call is the narrative, templates are used instead and the output is written. |
| **STD-43** | Integration (Mock LLM) | Feasible plan with a middle day empty for lack of money; draft returned after the last allowed round with open notes | In both cases exactly one `compliance` `approve`, which names every open `WARNING`, demoted notes included, and every open `WARNING` has exactly one code tradeoff. |
| **STD-44** | Unit (quality) | `s3_run1` with one overlapping activity; the same draft with an unknown id, an unreadable time, or over budget | 5 `OVERLAP` and the same 12 quality notes, no two findings identical; hard violations only in the other three. An activity three times on one day and twice on another gives one `DUPLICATE_SAME_DAY` per date and one `REPEAT_ACTIVITY`. |
| **STD-45** | Unit (compliance, quality) | Findings about an activity or a day | `dates` holds every relevant date; a repeat names all its days. |
| **STD-46** | Unit (`agent_inputs`) | The 17 findings of STD-44 | Grouped lines, `HARD_VETO` first, one line for the 5 `OVERLAP`, no finding lost. |
| **STD-47** | Unit (`agent_inputs`) | Every activity, weekday and traveler of `s1`-`s4` | Listed as open and eligible exactly when `compliance` accepts it; Saturday of `s2` is a bottleneck for the `"שקט"` traveler. |
| **STD-48** | Unit (`agent_inputs`) | `s2`, capped traveler, `ETH` | `middle_days_min_ils == 230`. |
| **STD-49** | Contract (`agent_inputs`) | Inputs of `budget` and `itinerary` for `s1`-`s4` | None of the hidden fields of `design.md` §4.1, and no `notes` or `story` text of the scenario. |
| **STD-50** | Unit (best draft) | Open findings with a matching, a vague and no model tradeoff; a wish the destination cannot satisfy | One code tradeoff per finding; the matching model tradeoff is replaced. |
| **STD-51** | Unit (`llm_client`) | Answer cut off by the token limit; thinking level per role; call record; request record after success, retry and each kind of final failure | `ERR_LLM_OUTPUT_TRUNCATED` after one call; every role sends the default level or the one from `LLM_THINKING_LEVEL`, and the `response_json_schema`, which holds only supported keywords for all three answer schemas; model, level, `finish_reason` and input, thinking and output tokens are kept for every answer, also a truncated one. Every request sent leaves one duration and one outcome in the format of §7, also when the call finally fails; an error message that holds the key leaves no trace of it in the record; a cache hit and a client with no key leave none; a new scenario clears them. |
| **STD-52** | Hygiene (Stage 3 files) | `agent.md`, `prompts/`, `test_input.json` | Prompt text between fixed markers equals the prompt file, line endings normalised; the input equals what code builds, except the declared overlap of `compliance`. The logistics behind the `itinerary` input are those of `s2_run1` and have no hard or budget violation. Every `test_output.json` exists and meets the pass criteria of FR-13. |
| **STD-53** | Unit (`agent_inputs`, narrative) | `s4` input built by code alone; answers with a number that is not in the input, two questions, or fewer lines than blocked destinations; numbers with separators, dates from a reason and ordinals | The bad answers give the template after one call; the legitimate numbers do not. A line that does not name its own destination is replaced by its template line, and the other lines and the question stay. Code adds to the lines the minimum, budget and excess of `BUDGET_GROUP`, and the name, expiry and required validity of `PASSPORT`, only what the line lacks. The passport dates are not in `NarrativeInput`. (Non-convergence never gets here: STD-17.) |
| **STD-54** | Unit (agents) | First proposal and revision through a mock LLM; an illegal proposal; the `compliance` input of FR-13, run twice | Each LLM agent makes one call with its own role, prompt and schema; a revision prompt holds the previous proposal and every finding; the illegal proposal is returned as is and vetoed by `compliance`; 5 violations and 12 notes both times, draft unchanged. |
| **STD-55** | Unit (`cli agent`) | Each agent with a mock LLM; bad input; schema, API and configuration errors | Exit codes of §4; the prompt holds exactly the input file; only the schema output is written, and nothing on failure; a rejected or truncated answer is one request, exits non-zero and is saved raw under `.runs/`; the summary goes to stdout, names every HTTP error code and shows the duration and outcome of every request, also after a final failure; `compliance` needs no key and makes no call. |
| **STD-56** | Integration (Mock LLM), Unit (`agent_inputs`) | Logistics gate: hard violation in the logistics; noisy hotel only; the same bad logistics passed straight to `build_itinerary_input` | First: `veto` in that round, `itinerary` not called, and it starts with `propose` in the next one. Second: no gate event, `itinerary` is called. Third: `ValueError` with the violation codes. |
| **STD-57** | Unit, Integration (Mock LLM) | Empty-plan gate: `days: []`; a middle day empty for everyone with and without a suitable activity; a hard-valid draft that fails it next to one with more notes that passes | Fails, fails, passes. `check_output` and `is_finished` reject a failing plan and a failing alternative. The passing draft is preferred. If only failing drafts exist, also when the last round has only quality notes: a `compliance` `veto` about the empty plan, then `escalate`, in the same round, with no return `revise` and no `approve`. A failing alternative gets the same `veto` and is dropped. |
| **STD-58** | Integration (Mock LLM) | `budget` revises: previous schedule stays clean; it stays clean and a `SOFT_WISH` for `budget` is still open; it breaks; new destination | Clean: no `itinerary` call or event, and the `compliance` event says the schedule was kept. Open wish: `veto` while a round is left. Broken: `itinerary` `revise` gets the fresh findings and the previous schedule. New destination: `propose` with neither. |
| **STD-59** | Integration (`cli run`, Mock LLM) | Each cause in the table of §4; several scenarios with different codes; daily quota in the middle and in the narrative; no `--scenarios`; an unknown id | Exit codes and stop rules of §4; the error code of every scenario is printed; scenarios that did not run are named; the highest code wins. The default is every file of the scenarios folder; an unknown id is `2` with no call. |
| **STD-60** | Unit, Integration (Mock LLM) | `--no-cache` after a cached run; a plan and alternatives with empty optional fields | The model is called again and the cache holds the new answer; a later run with the cache replays it. No `null` anywhere in the written files, `documents: []` is kept, and `validate.py` accepts them. |
| **STD-61** | Unit (tradeoffs) | Model entries of travelers with no exclusion, with one, and with a limit and a wish; steps and diet with and without an overlapping activity; one hotel; a split for quiet and steps, with an elevator, and for price only; one feasible destination, two, and three, with and without blocked ones, with a plan that costs less and more than the minimum elsewhere | The filter, entries and reasons of "Tradeoffs of hard limits" and "Destination tradeoff" (§6). The reason is never empty. `tradeoffs.py` has no keyword list and no regular expression. |
| **STD-62** | Integration (Mock LLM) | A plan and every alternative with an excluded traveler and a wrong model reason; a revision round after it; an open finding about the overlapping activity | The written files hold the code entries, without the wrong reason and without `traveler_id: null`, and `HardOutputGuard` already sees them. The model gets its own entries back in the revision. The open finding and the code entry both stay. A feasible plan with a choice of destinations or with a blocked one ends with the destination entry, and the trace does not change; an alternative never has one. |
| **STD-63** | Hygiene (Stage 1 and Stage 4 files) | `stage1-single-agent/prompt.md` with `prompts/stage1_single.txt`; `travel-agent.md` with `prompts/infeasible_narrative.txt` | The prompt quoted in each document equals its file, line endings normalised. Stage 1 has exactly one `text` block; Stage 4 has exactly one pair of the fixed markers of STD-52. |
| **STD-64** | Integration (`cli run --demo`) | Saved answers, with no key and other settings in the environment; from another working directory; a missing `itinerary` answer; a missing narrative, also after a demo that worked; `--out` at `outputs/`, relative too; `--no-cache`. Also the real `demo_cache/`, all four scenarios, with the network blocked | The same files as the run that saved the answers, with no request. A missing answer is `2`, says that the saved answers do not match the code, and leaves neither output file of that scenario. `--out` at `outputs/` and `--no-cache` are `2` before any scenario starts. The real `demo_cache/` gives `0`, every one of its 16 files is used, and the 8 files equal `your_solution/outputs/` as JSON. |
| **STD-65** | Unit, Integration (`scripts/export_site_data.py`) | The submitted outputs, the scenarios, `failure-log.md`, `travel-agent.md` and `demo_cache/`; the script run as a separate process from the repo root and from `yourProjectCode`, without `PYTHONPATH`; a quote, a gap or a trace label that is not found; a saved answer that is missing or changed; made-up plans for each absence reason, for two reasons at once and for none | All 4 scenarios and 6 plans (3 plans, 3 alternatives). Totals, categories, cost per traveler and what remains equal `compute_budget`, and the totals equal `outputs/`. Every trace step is there in order, and its segments joined give the original summary. Free time, phases, the target of a `travel_agent` `revise`, and the measures of the Stage 1 comparison are as in §8. Quotes and gaps equal their source. The catalog holds exactly the items used in the plans, and the activities named in `revisions`. No local path, email or key. **Revisions:** 3 in total, one in `s2` and one in each of the alternatives of `s4` that relax `abroad_only` and `passport`; every other plan has an empty list. Totals before and after: 17,285 and 17,035; 17,705 and 16,305; 17,640 and 16,640. The reason is in the summary of the `veto` that `veto_step` names, applying `changes` to the rejected schedule gives the submitted one, and `after` equals the budget of the plan. The replay sends no request and writes no file. A replay that differs from `outputs/`, in the plan or in the trace, and a missing answer each stop the export with a non-zero exit, and the old file stays. **Absences:** exactly one entry for every traveler of a plan who is not in an activity of that plan. All 42 of the submitted plans have a reason: 9 `steps`, 5 `diet`, 9 `quiet`, 12 `parallel`, 2 `budget`, 5 `other_day`. A plan that relaxes `budget` never has the reason `budget`. In a made-up plan with nothing to explain the absence, `reason` is `null` and the export does not stop. **Images (from M8.2):** exactly `hero` and every destination of a submitted plan. Every entry has all its fields and none is empty, its file is a WebP under `web/images/` of at most 250 KB, and every `source_url` and `license_url` starts with `https://`. A missing file, a missing or empty field and another kind of address each stop the export. The committed `site_data.json` equals a fresh export, compared as JSON. Both working directories give the same file. A missing source text stops the export with a non-zero exit and leaves the old file as it was. |
| **STD-66** | Hygiene (`web/`, `pages.yml`) | `index.html`, every `web/**/*.css`, `web/**/*.js` and `web/**/*.svg`, `.github/workflows/pages.yml`; made-up CSS and SVG with each forbidden form | No `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `document.write`, `eval` or `new Function`; no inline script, style or event handler; a Content-Security-Policy exactly as in §8. CSS and SVG follow "Local resources" in §8, and every made-up forbidden form is found. No resource is loaded from another host, and every local path is relative and exists; an external `<a href="https://...">` is a link and not a resource, and is allowed. The scripts that `index.html` loads are exactly the `.js` files under `web/`. No script holds a scenario id, traveler id or name, catalog id, budget or plan total, and the scripts have a Hebrew word for every action, category, cost and room type in the JSON, and from M8.3 also for every `changes[].kind`. From M8.3 the tabs have the ids and words of §8, the roles and states of the ARIA pattern are set, keys pressed in the result do not reach the replay, the gaps of the plan are not inside a `<details>`, the gaps of the trace are not shown, the play button is `--ink`, and no color of an action marks a kind of change. The sections of `index.html` are in the order of `design.md` §9, the photo credits are in the closed `<details>` of the footer, the script reads neither `meta.model` nor `stage1_comparison`, the days are buttons with `aria-pressed`, and the timing of the replay and its speed button are as in §8. In the HTML itself `#notice` is not hidden and `#main` is, and the script hides the notice in one place only, after the JSON was read. From M8.2 the color tokens have the values and the contrast of the table in §8, and the rules of use under it hold. `BINARY_SUFFIXES` of `test_repo_hygiene.py` names `.woff2`, and the secret scan still reads every tracked text file. The workflow triggers on, and uploads, exactly the paths of §8. |

## 6. Check Levels (single source of truth)

The reviewer's only name is `compliance` (agent, trace and documents). `HardOutputGuard` is a code gate, not an agent.

| Level | Effect | Findings |
| :--- | :--- | :--- |
| `HARD_VETO` | Blocks. Can lead to `infeasible`. | Stricter than `validate.py` on model junk: empty or repeated `traveler_ids`, empty room, activity with no participants, excluded traveler left in a booking. Every `validate.py` rule: grounding and missing or invalid ids, destination, `abroad_only`, everyone travels, passport, documents, transport, beds and rooms, group and personal budget, steps, days and hours (including Shabbat), `duration_min`, arrival and departure timing, overlap, vegetarian food. |
| `QUALITY_REVISE` | Back to the agent while a round is left. Never causes `infeasible`. | `DUPLICATE_SAME_DAY`, `EMPTY_DAY`, `REPEAT_ACTIVITY`, `QUIET_NIGHTLIFE`, `SOFT_WISH`. |
| `WARNING` | Does not block. | A quality note still open after the last allowed round, a wish the catalog cannot satisfy, a middle day empty for lack of money. Each gets a code tradeoff in the returned plan. |

**Suitable alternative** (for one traveler and slot): an activity of the chosen destination that the traveler does not already have in the trip, open that day, within `max_steps` and diet, long enough inside opening hours and the arrival/departure window, not overlapping the traveler's other items, and affordable within both the group and personal budget after the swap. For food the alternative is another food activity that suits the diet of everyone sharing that meal, so the rule never splits the table; if none exists there is no note. Otherwise the alternative is a non-food activity. Nightlife is never an alternative for a traveler who wishes `"שקט"`.

- `DUPLICATE_SAME_DAY`: same traveler, same `activity_id`, same date, not overlapping, and a suitable alternative exists. One note per traveler, activity and date, however many times it appears that day.
- `EMPTY_DAY`: a traveler has nothing on a middle day and a suitable activity exists. If the only thing missing is money (an activity would be suitable without the affordability condition), it is a `WARNING`, never silent. Arrival and departure days are exempt.
- `REPEAT_ACTIVITY`: same traveler and `activity_id` on different dates, and any suitable alternative exists. One note per traveler and activity, listing every date on which it appears. After the last allowed round a repeat that serves a traveler's wish may stay, with a tradeoff.
- `QUIET_NIGHTLIFE`: a `"שקט"` traveler in a nightlife activity. A tradeoff never exempts it. `tradeoffs` keeps the official four fields; activity, hotel and transport ids go inside the text.
- `SOFT_WISH`: `"טבע"`, `"חיי לילה"` or `"שקט"` (hotel) unmet. It is a `WARNING` only when code proves, from lower bounds, that the chosen destination cannot meet it under the hard rules (no quiet accessible hotel, or no activity of the category that is open, accessible, inside the travel window of any transport and affordable). Otherwise, a forgotten wish included, it is `QUALITY_REVISE`.
- **Known limit:** `compliance` is code only. It does not check whether free text (`tradeoffs`, summaries) is true. `roles.md` and `rules.md` say so.

**Quality next to a hard violation:** quality checks run on the same draft as the hard checks. They are skipped only when the draft has a `DESTINATION` violation (compliance stops there, so later errors stay unreported), a `GROUNDING` violation, a date or time that cannot be parsed, or a budget violation, because the notes would then crash or mislead.

**Revision brief:** findings with the same severity, code, sorted dates and sorted non-traveler ids become one line with the list of travelers. `HARD_VETO` lines come first. The rejection log sent with it holds the findings addressed to that agent in earlier rounds, except lines that appear again in `findings`.

**Last allowed round:** Round 3 in the main run, attempt 2 in an alternative.

**Logistics gate:** after every `budget` proposal, `compliance` reviews it before `itinerary` is called, together with the previous schedule if there is one and the destination did not change.
- A `HARD_VETO` that targets `budget` is logged as `veto` and uses the round; `itinerary` is not called. Quality notes for `budget`, such as a noisy hotel, do not stop here. They wait for the end-of-round review.
- A passed gate is not logged.
- No previous schedule, or a new destination: `itinerary` starts from nothing and its event is `propose`, also in Round 2 or 3.
- The previous schedule has a `HARD_VETO` or `QUALITY_REVISE` finding for `itinerary`: it revises the schedule from these fresh findings, not from those of the last round.
- The previous schedule has no such finding: it is kept and `itinerary` is not called. The round still goes on to the end-of-round `compliance` review, because a `SOFT_WISH` for `budget` may still be open.

**Empty-plan gate:** a plan fails it when it has no activity in the whole trip, or when a middle day is empty for every traveler and at least one of them has an `EMPTY_DAY` note at level `QUALITY_REVISE` in a fresh review (a suitable activity existed). A day that is empty for everyone only for lack of money does not fail it. The gate has no code or level of its own and is checked only when a run or an alternative closes. `HardOutputGuard` applies it to a feasible plan and to every alternative.

**Closing a run:** a quality note blocks only while a round is left.
1. The run closes when a draft has no `HARD_VETO` and no quality note, or when the last allowed round ends, also when it ended at the logistics gate.
2. A `HARD_VETO` in the last allowed round is logged as `veto`. Quality notes alone are not, because no round is left to fix them.
3. `travel_agent` picks the best draft ("Best draft" below), and the empty-plan gate is checked on it before any `revise` or `approve` is logged. If it fails, `compliance` logs a `veto` whose summary starts with "איכות" and says that the plan is empty and which round it is from. This is the one exception to rule 2, and holds also when that round already has a `veto`.
4. If the chosen draft failed the gate, or no draft is hard-valid, nothing is approved: the main run goes to "Non-convergence", and an alternative is dropped and the next candidate is tried. So the event before the `escalate` of non-convergence is always a `compliance` `veto`.
5. If the chosen draft is not the draft of this round, a `travel_agent` `revise` says which draft returns and why. If the last draft was legal, it says so and lists its open findings, because no `veto` recorded them.
6. `compliance` reviews the chosen draft and logs one `approve` that lists its open warnings. In the main run `travel_agent` then logs the final `approve`. An alternative has no `travel_agent` `approve`, because the organizer decides.

All closing events carry the number of the round that just ended. They never open a new round, so `round` never reaches 4 in the main run or 3 in an alternative.

**Non-convergence:** Pre-flight found a destination but no draft passed. The run logs `escalate`, saves the trace and drafts under `.runs/` (§7), writes nothing to `outputs/`, builds no alternatives, makes no narrative call and exits `1`. It is never reported as `infeasible`. It is something to investigate, and the usual next step is another try with `--no-cache`.

**Tradeoffs of open findings:** when a run or an alternative closes, open quality notes become `WARNING`. `travel_agent` code owns the tradeoffs of open findings: each finding still open in the returned plan, a demoted note or any other `WARNING` (such as a wish the destination cannot satisfy), gets exactly one code tradeoff (`traveler_id`, the id in the text, what was left unresolved and why). A model tradeoff that names the same traveler and id is replaced by it. `itinerary` writes `tradeoffs` only about its own voluntary choices; `budget` writes none.

**Tradeoffs of hard limits:** the model sees who may join an activity, not why, so code owns these entries too. A traveler is *excluded* when an activity in `days` has participants, they are not among them, and the predicates of §3.4 (`too_many_steps`, `breaks_diet`) bar them from it.
- **Code entries:** one per excluded traveler and limit. It lists every such activity with its id, date, step count (for steps) and any activity that this traveler has at an overlapping time.
- **Model entries:** those of a traveler who is not excluded, or without `traveler_id`, are never touched. An entry of an excluded traveler is kept only if it names no activity that bars them (full catalog name or id), and it mentions one of their `wishes` or names a scheduled activity that they may join and did not. The rule compares catalog and scenario values only; there are no keyword lists.
- **Split lodging:** if on any night the group sleeps in more than one hotel, one entry with no `traveler_id` says who sleeps where. Its reason holds catalog facts only: a `"שקט"` wish met by a quiet hotel while another hotel in use is not quiet, and a hotel without an elevator whose steps bar someone who sleeps elsewhere. If neither holds, it gives the room prices per night. `compliance` ignores `elevator`; it matters only for this wording.
- **Order:** when a run or an alternative closes, `travel_agent` filters the model entries, then adds the entries of open findings, then these, all before `HardOutputGuard`. Nothing of it reaches a model, a cache key or the trace.
- **Known limits:** an entry that mixes a wish with a false reason is kept. An activity called by part of its name is not recognized. A legitimate entry of an excluded traveler that names neither a wish nor an activity is dropped. Entries about someone else are not checked.

**Destination tradeoff:** when more than one destination passed Pre-flight, or at least one was blocked, code adds one last entry with no `traveler_id` to a `feasible` plan. With a choice it holds the possible destinations, the one that was chosen, the minimum cost of each (Pre-flight, for the group, without activities) and the cost of the full plan. It adds that the plan costs less than the minimum of another destination only for destinations where that is true. With one possible destination it says so and claims no choice. Either way it names every blocked destination with all its reasons, and each reason is followed by its own numbers (the same facts that code adds to `violated_constraints`). These are catalog facts, not the reason of the model: why `budget` chose the destination is written only in its `summary_he` in the trace. The entry is added after the plan is approved and before `HardOutputGuard`. An alternative never gets one, because what it relaxes decides where it can go.

**Open warnings are never silent:** the `summary` of a `compliance` `approve` lists every open `WARNING`, for example a middle day left empty for lack of money. Quality notes that became `WARNING` at closing are included, also when an earlier draft returns, in addition to their tradeoffs.

**Narrative:** the LLM gets `NarrativeInput` only, built by code from Pre-flight, `compute_budget` and the validated alternatives; blockers, minimums and excesses (personal ones included) have no other source. It is called only when Pre-flight found no feasible destination and at least two alternatives were validated. Code checks the answer:
- `violated_constraints` has exactly one non-blank line per entry of `blocked`.
- `question_for_human` has exactly one question mark.
- Every number written in digits in either field appears in the input, as a number or inside a string (a date in a reason, for example). Thousands separators are ignored (`21,305` equals `21305`). The numbers 1..N of the alternatives are part of the input, so ordinal numbering is allowed; the prompt forbids any other count in digits.

If a check or the call fails, the templates of FR-21 are used, with no further call.

A line of `violated_constraints` that does not contain the name of its own destination is rejected alone: its template line replaces it, so that no number is attached to the wrong destination. The rest of the answer stays, and the run summary reports the replaced line.

**Facts added by code**, after the checks, to an answer of the model and to a template alike, and only what the text does not already say. In `question_for_human` they come right before the sentence that holds the question mark. A sentence starts after a period or an exclamation mark that is followed by whitespace, so a date such as `20.5.2027` never splits one. If the whole text is one sentence, they come first:
- **To a line of `violated_constraints`:** for `BUDGET_GROUP` the minimum, the budget and the excess; for `PASSPORT` the traveler, the expiry of the passport and the required validity (§3.1). A `BUDGET_PERSONAL` blocker adds no number, because Pre-flight does not return the personal minimum.
- **To `question_for_human`:** the cost, the excess (group and personal) and the minimum of an alternative that relaxes `budget`; for one that relaxes `passport`, every traveler on it whose passport is too short for its destination, with the expiry and the required validity (STD-41).

The expiry and the required date are never part of `NarrativeInput`, so a date the model writes on its own fails the number check. Skipping a date that is already written is a safeguard.

**Known limit:** code cannot tell whether the model added a reason in words, wrote a number in words, or attached a correct number to the wrong thing.

**Trace:** every `compliance` rejection is logged as `veto`, with a Hebrew summary that starts with the kind of cause: "חוק", "תקציב" or "איכות" (several if several apply). `compliance` is the only agent that logs `veto`. `severity` still decides the outcome: `QUALITY_REVISE` never causes `infeasible`.
- **Return for revision:** after a `veto` in round N, a `travel_agent` `revise` in round N+1 says who has to fix what, and the event of the agent that fixes it is also in round N+1. Finding types appear in Hebrew, not as codes.
- **Facts first:** in the `summary` of a `budget` or `itinerary` event code writes the facts, and after them "נימוק המודל:" and the model's `summary_he`. Facts of `budget`: destination, transport and hotel ids, and the cost without activities. Facts of `itinerary`: activity ids and their cost. An id that is not in the catalog has no price, so the event then says that the sum is partial.
- **Kept schedule:** when `itinerary` was not called because the previous schedule stayed clean, the end-of-round `compliance` event says so.
- **Alternatives:** every event of every candidate is logged when it happens, also of a candidate that is dropped later. Until it is approved a candidate has no number: the prefix names what is relaxed and who stays home, if anyone, for example "מועמד לחלופה, משחרר תקציב". Only its `compliance` `approve` gives the number, for example "אושרה כחלופה 2, משחררת תקציב", the same as in the output and in `question_for_human`. The number is therefore never used twice. That the candidate differs from the approved alternatives (§7) is checked before this `approve`. The last event of a dropped candidate is a `compliance` `veto`.
- **`escalate`:** the last event, from `travel_agent`. Its round is 1 when Pre-flight found no destination, and the last round of the run in non-convergence.

**Best draft:** among drafts with no `HARD_VETO`, one that passes the empty-plan gate always beats one that fails it. Then `best_hard_valid_plan` has the fewest `SOFT_WISH`, `QUIET_NIGHTLIFE` and `EMPTY_DAY` notes; then the fewest distinct `(code, activity_id)` among `DUPLICATE_SAME_DAY` and `REPEAT_ACTIVITY`; then the cheaper, then the newer. A draft with no `HARD_VETO` and no quality notes closes the run at once ("Closing a run").

**Expected on s0** (do not block it; asserted by STD-21): `REPEAT_ACTIVITY` on 2027-03-17 for `A-ETH-01` (two travelers) and `A-ETH-08` (one traveler), nothing else. The repeated meals at `A-ETH-06` give no note: it is the only vegetarian restaurant in Eilat.

## 7. Quota-Safe Execution

- **Two limits, per scenario:** `MAX_LOGICAL_CALLS=15` model calls (agents, a schema repair and alternatives) and `MAX_HTTP_RETRIES=8` retries of transient errors (`429`, `500`, `502`, `503`, `504`, timeout, `httpx.TransportError`, `ConnectionError`), at most 2 for one call, after 30s and 60s. Both counters are logged separately. Worst case 23 requests, above the free tier's 20 per day. Every other error is `ERR_LLM_API_FATAL` and is not retried. A daily-quota `429` (matched case-insensitively: `per day`, `daily`, `quota_exceeded`) is not retried (`ERR_DAILY_QUOTA`); using up the retry limit raises `ERR_RETRY_LIMIT`.
- **Spending order:** only `budget`, `itinerary` and the infeasible narrative call the LLM; `compliance` never does. With no revisions a feasible scenario takes 2 calls and an infeasible one 7. `AlternativeSubPipeline` stops at 3 valid alternatives. Each alternative gets at most 2 internal attempts. Without schema repairs, a main run of 3 rounds takes at most 6 calls. An infeasible run takes at most 13 when the first three candidates succeed on their second attempt. If one more candidate is dropped the worst case is 17, above the limit of 15. The limit stays: the run then stops with `ERR_CIRCUIT_BREAKER_TRIPPED` and another run continues from the cache. The failure rule below holds for the third alternative too, also when two are already valid.
- **Failure inside a scenario (fail-fast):** any error of a model call, including a limit that was reached, stops the scenario at once. No further call is made and nothing is written to `outputs/`, also when a hard-valid draft exists: a partial result there would count as finished and the next run would skip it. The best draft so far is saved under `.runs/`. Running again without `--no-cache` replays the answers in the cache and continues from the failed call. Exception: if the failing call is the infeasible narrative, which is the last call, templates are used (FR-21).
- **Saved work:** a scenario that ends with no output saves its trace, its reviewed drafts with their findings, and the raw text of a rejected or truncated answer in a new folder, `.runs/run/<scenario_id>_<timestamp>/`. After `ERR_OUTPUT_REJECTED` the folder also holds the rejected plan and the reasons. Nothing in `.runs/` is deleted, and only the cache overwrites its own entries. An output file from an earlier run is not touched.
- **Call budget:** at least 18 successful calls until the end of Stage 4: 13 for the four scenarios with no revisions (2 + 2 + 2 + 7), 2 for the isolated Stage 3 tests and 3 smoke calls (one per LLM schema: logistics, itinerary, narrative).
- **Alternatives:** code aims for 3 and requires 2, the official minimum. With 2, an option that fits the budget could stay hidden behind two that came earlier in the order. Any two must differ in destination, travelers or hotels. Code validates each against the `HARD_VETO` rules it did not relax and tries the next candidate when one fails.
- **Alternative candidates:** a candidate is a pair: what is relaxed, and who stays home (`design.md` §4.3). A candidate for which Pre-flight finds no destination is skipped with no call and no event.
- **Output format:** a field with no value is left out, in alternatives and inside `tradeoffs` too; `null` is never written. An empty list stays, for example `documents: []`: with `null` there `validate.py` crashes.
- **Resume:** scenarios run one at a time; unless `--force`, a scenario is skipped when its outputs pass `HardOutputGuard`, the empty-plan gate included, and, if `infeasible`, Pre-flight also finds no feasible destination.
- **Schema repair:** the second prompt carries the validation error. `LLMClient(schema_retries=1)` is the default; `cli agent` passes `0`. An error about a rejected or truncated answer carries its raw text (`TripQuestError.raw`).
- **Cache (development):** key = SHA-256 of model, full prompt (which carries the input), temperature, response schema and thinking level. Only schema-valid responses are stored, under `.runs/cache/`. `run` uses it by default. `--no-cache` does not read it but writes the new answers over the old ones, because otherwise another try would replay the same failure with 0 calls.
- **Demo answers:** `demo_cache/` is a copy, in git, of the cache entries that the submitted outputs used, with the same key and the same reader. Nothing keeps it in step by itself: a change of a prompt, an input or a schema changes the key, and the demo then stops instead of showing an old answer.
- **Model change:** `GEMINI_MODEL` switches to a paid or other model; one final run uses one model for all four scenarios.
- **Config:** `LLM_TIMEOUT_SEC` (default 300), `LLM_THINKING_LEVEL` (empty by default; when set it overrides every role). The default is `low` for every role. `itinerary` moved from `medium` to `low` on 2026-12-26, after the live runs of all four scenarios at `low` converged, passed `validate.py` and left no open quality note (`docs/stage4-debate/decisions.md` §10). The level is part of the cache key, so the default must match the saved answers. Under server load a request can be slow: one was cut at 300 seconds, and later runs used 600. No request came near 600, so the default stays 300 and the setting can raise it; the timeout is not part of the cache key.
- **Structured output:** every call sends a `response_json_schema`, and Pydantic still validates the answer against the full model. `response_schema` is not used: the API rejected the `additional_properties` that `extra="forbid"` produces there (400, smoke call of 2026-12-24). Before sending, code keeps only the keywords the SDK documents as supported (today this removes `default`), and only `$` keywords next to a `$ref`. No `max_output_tokens` is set. An answer cut off by the token limit (`finish_reason` `MAX_TOKENS`) raises `ERR_LLM_OUTPUT_TRUNCATED`: no schema repair and no retry.
- **Call record:** the client keeps, for every answer the API returned, the model and thinking level sent, `finish_reason`, and the input, thinking and output token counts. A cache hit adds no record.
- **Request record:** the client also keeps, for every HTTP request it sent, the duration in seconds (without the wait before a retry) and the outcome. It is written before any error is raised, so a call that finally fails (retries used up, daily quota, fatal error) still leaves all its requests. The outcome is exactly one of: `answered` (the API returned an answer, also a truncated or schema-invalid one), the HTTP status code (`503`), or, when the error has none, the exception class name (`RemoteProtocolError`, `ReadTimeout`). It is never empty or `None`, and never holds the exception message, so it cannot carry the API key. A cache hit, or a client with no key, sends no request and adds no record. The records live in memory only, for the run summary, and are cleared with the other counters at the start of a scenario; nothing is added to `.runs/` or to any output file. Timeout, retry policy, thinking levels and error codes do not change.

## 8. Site Data Contract (`web/data/site_data.json`)
Built by `scripts/export_site_data.py` and read by `web/app.js`. The file is generated and committed; it is never edited by hand. All text is plain text, and the page renders it only through `textContent`.

```text
{
  meta: { generated_from, model, default_scenario_id, recording_note_he, free_time_note_he, copyright, repo_url },
  images: { hero: <image>, <city>: <image> },      // from M8.2; <image>: { file, alt_he, author, license, license_url, source_url, changes_he }
  agents: [ { id, name_he, role_he, kind: "code" | "llm_code" | "code_llm_narrative" } ],
  catalog: {
    destinations: { <city>: { name } },
    transport:    { <id>: { name, depart, arrive, price_pp } },
    hotels:       { <id>: { name, stars, steps, elevator, quiet, notes } },
    activities:   { <id>: { name, category, price_pp, steps, notes } },
    documents:    { <id>: { name, fee_pp_ils } }
  },
  scenarios: [ {
    id, title_he, story_he, status, has_veto,
    dates: { start, end }, group_budget_ils,
    travelers: [ { id, name, max_steps, dietary, personal_budget_ils, wishes, passport_expires } ],
    blocked_destinations: [ { destination, reasons_he: [ ] } ],
    trace_steps: [ {
      step, agent, action, round,
      phase: { kind: "planning" | "opening" | "alternative" | "closing", number, label_he },
      target_agents: [ ],
      segments: [ { kind: "code" | "model" | "mixed", text } ]
    } ],
    plans: [ {
      relaxes: [ ], relaxes_he: [ ], destination, traveler_ids,
      transport, lodging, days, documents, tradeoffs,
      free_time: [ { date, start, end } ],
      absences: [ {
        date, activity_id, start, traveler_id,
        reason: { kind: "steps" | "diet" | "quiet" | "parallel" | "budget" | "other_day", text_he } | null
      } ],
      revisions: [ {
        veto_step, round_before, round_after,
        reasons: [ { severity: "HARD_VETO" | "QUALITY_REVISE", code, traveler_ids: [ ], text_he } ],
        before: <money>, after: <money>,
        logistics_changed: true | false,
        changes: [ {
          kind: "removed" | "added" | "changed", date, activity_id,
          before: { start, end, traveler_ids } | null,
          after:  { start, end, traveler_ids } | null,
          left: [ traveler_id ], joined: [ traveler_id ]
        } ]
      } ],                                         // <money>: { total, remaining_group_ils, per_traveler } as in `budget`
      budget: { total, by_category, remaining_group_ils,
                per_traveler: [ { traveler_id, cost_ils, cap_ils, remaining_ils } ] }
    } ],
    violated_constraints: [ ], question_for_human,
    known_gaps: [ { kind: "trace" | "plan", step, text_he } ],
    stage1_comparison: [ {
      title_he, what_happened_he, run, quotes: [ ],
      measure_he, stage1_value, team_value, result: "solved" | "reduced" | "not_solved"
    } ]
  } ]
}
```

- **Agents and `meta`:** name and role come from the table in `roles.md`. `model` is `DEFAULT_MODEL` of `src/config.py`. `default_scenario_id` is the first feasible scenario whose trace has a `veto` (today `s2`), so that no scenario id is written in the script.
- **Plans:** a feasible scenario has one plan, with empty `relaxes`. An infeasible one has its alternatives, in the order of `outputs/`. In a feasible scenario `question_for_human` is `null` and `violated_constraints` is empty. `null` is allowed in this file, unlike in `outputs/`.
- **Money:** every amount comes from `compute_budget`, called with the plan's `relaxes`. A negative `remaining_ils` is an exceeded personal cap. A total that differs from `outputs/` stops the export.
- **Free time:** computed from `days`, for display only: at least 2 hours in which no traveler has an activity, between two activities of a day or after the last one. On the last day it ends when the group must leave (the earliest `end_date_latest_min`). On other days the evening ends at the latest closing time among the activities of the destination, and `end` is then `null`. Time before the first activity and days without activities are not listed. `free_time_note_he` explains this, and that meals not on the board were neither planned nor priced.
- **Revisions:** what a rejected draft looked like before and after its correction. The rejected drafts are not in `outputs/`, so the export replays every scenario from `demo_cache/` with `_Run.plan()` of `src/orchestrator/travel_agent.py` and reads `drafts`. `plan()` writes no file.
  - **Replay:** the settings are those of `run --demo` (§4): `DEFAULT_MODEL`, no role models, no key, `saved_only`. The client gets a `generate_fn` that raises, so a missing answer can never become a request. It runs after all the other sources were read and checked.
  - **It must match:** the replayed plan (without `null` values, as `write_outputs` writes it) and the replayed trace equal `trip_plan_<id>.json` and `trace_<id>.json` in `your_solution/outputs/`, compared as JSON, and no narrative fell back to a template. Any difference, or a missing answer, stops the export with a message that names the scenario, and nothing is written.
  - **Which drafts:** one entry for every draft that got a `veto`, under its own plan or alternative. `after` is the next draft of the same plan. `veto_step` is the step of that `veto` in the trace. A `veto` with no next draft, or a last `after` that is not the submitted schedule and total, stops the export. A plan with no `veto` has an empty list.
  - **Reasons:** the lines of `group_findings` for the rejected draft, with `message_he` as `text_he`. The text of `describe_veto` for them must be in the summary of that `veto`.
  - **Money:** `compute_budget` on each draft, with the `relaxes` of the plan.
  - **Changes:** activities are matched by date and `activity_id`, and in order of start when one appears twice on a day. `removed` has no `after`, `added` has no `before`, and `changed` means another time or other travelers. `left` and `joined` compare the travelers of the two sides of a `changed`; in `removed` and `added` both are `[]`. An activity that did not change is not listed. The order is `date`, then `before.start` when there is a `before` and otherwise `after.start`, then `removed`, `changed`, `added`, then `activity_id`. `logistics_changed` is true when the destination, travelers, transport or lodging differ.
  - The page presents this as a change between two drafts. It does not claim to know why the model chose this correction.
- **Absences:** one entry for every activity of a plan and every traveler of that plan who does not take part, in the order of the days, the activities and the travelers of the scenario. A traveler who does not travel in that plan is not listed. `reason` is the first of these that holds:
  1. `steps`: `too_many_steps`. "40 מדרגות, המגבלה 10".
  2. `diet`: `breaks_diet`. "אין אפשרות צמחונית".
  3. `quiet`: a `nightlife` activity and the wish `"שקט"`. "חיי לילה — ביקש/ה שקט".
  4. `parallel`: the traveler is in another activity that overlaps it. "באותו זמן: <name>".
  5. `budget`: `compute_budget` on the same plan with this traveler added gives a negative remainder, of the traveler or else of the group. 'הצטרפות הייתה חורגת מהתקרה האישית ב-50 ש"ח', or 'הצטרפות הייתה חורגת מתקציב הקבוצה ב-…'. **Skipped when the plan relaxes `budget`**, because there the budget is no reason to stay out.
  6. `other_day`: the traveler does the same activity on another date of the plan. "משתתפ/ת בפעילות הזאת ב-11.3".

  Otherwise `reason` is `null` and the page says only that the traveler does not take part. This never stops the export. The numbers and names in these examples come from the data. A reason is a fact that code computed, not the intention of the model, and it is not linked to `tradeoffs`: those name a traveler but no activity id, so a link would be a guess.
- **Catalog:** the items of the submitted plans, and the activities that `revisions` names, also when they were only in a rejected draft.
- **Blocked destinations:** from `preflight_check`, one reason per blocker, worded by `describe_blocked` and `with_blocked_facts`.
- **Segments:** the summary is split without losing a character. The text after `נימוק המודל:` is `model`. The text after `שאלה למארגנ/ת:` in `escalate` is `mixed`, because code may have added facts to the model's question. Everything else, both labels included, is `code`. A `model` segment is shown as written, also when it is inaccurate.
- **Phases:** a feasible run is one `planning` phase. In an infeasible run the first event is `opening`, `escalate` is `closing`, and every `budget` `propose` starts the next `alternative`. `round` restarts in each alternative, so the page shows it only inside its phase.
- **Target agents:** only for a `travel_agent` `revise`: the agents its summary names, found with `AGENT_HE`. Otherwise empty.
- **Known gaps:** from the section "מגבלות ופערים שמצאנו בקריאה" of `travel-agent.md`, without its Markdown marks. A table row goes to the scenario and trace step it names. A bullet goes to every scenario it names; a nested bullet that names none goes with its parent. `step` is `null` for a gap of a plan. `text_he` has one line per table cell, after the title of its column, or per bullet, the parent first. The page shows only the gaps of kind `plan`.
- **Stage 1 comparison:** only for scenarios that `failure-log.md` cites. Title, description and quotes are taken from it. The run is the one its quotes cite. One function per failure computes the measure on the plan of that run and on the submitted plan:
  1. the absolute difference between `budget.total` and `compute_budget`, in ILS;
  2. middle days with no activity for anyone;
  3. repeats: for each traveler and activity, the number of dates beyond the first;
  4. evenings on which a traveler who asked for `"שקט"` is in a `nightlife` activity.

  `solved` means `team_value` is 0, `reduced` means it is lower than `stage1_value` but not 0, and otherwise `not_solved`. This is one run against one run and not a statistical claim. The page does not show the comparison; `stage1_comparison` stays in the JSON.
- **Running the script:** `python scripts/export_site_data.py`, from any working directory. It finds the project root from `__file__`, puts it first on `sys.path` before importing `src`, and derives every input and output path from it. It needs no key and no network, and writes through `.tmp` + `os.replace`.
- **Page security:** `default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'`, in a `<meta>` element. `app.js` stays one classic script with `defer`, not a module and with no `import`.
- **Opened from `file://`:** the browser blocks the data file, and the page explains how to serve it locally. The notice is visible in the HTML by default, and the script hides it only after the JSON was read, so it also shows when the script itself did not run.
- **Replay timing:** "נגן" moves to the next step at once and only then waits, with a chained `setTimeout`. From the last step it shows step 1 at once. At `1×` a step stays `min(1.8 + 0.004 × characters, 3.2)` seconds, where `characters` is the length of the whole text of the step, and a `veto` or an `escalate` always stays 3.2 seconds. One button, `#speed`, goes `1×` (default) → `1.5×` → `2×` → `1×` and divides the wait and the 0.65 s run of the dot (`--speed` on the stage). A change while playing scales the time that is left, so it acts at once and never restarts the wait. With `prefers-reduced-motion` the dot does not move.
- **Result tabs and direct links (from M8.3):** a feasible scenario has the tabs `route` "מסלול", `budget` "תקציב", `tradeoffs` "פשרות ויעדים שנחסמו" with the number of plan gaps, and `changes` "מה השתנה אחרי הפסילה" only when the plan has `revisions`. They follow the ARIA tabs pattern: `ArrowLeft` is the next tab and `ArrowRight` the previous one (right to left), `Home` and `End` go to the ends, and only the selected tab is in the tab order. No key pressed inside the result moves the replay.
  - The address is `#<scenario_id>` or `#<scenario_id>/<tab>`, and the ids come from the JSON. The first goes to the replay and the second to the result. An unknown scenario opens the default one, and an unknown tab, or one the scenario does not have, opens the first tab. Choosing a scenario adds an entry to the browser history, and choosing a tab replaces the current one.
  - **Filter by traveler:** acts on the schedule only. An activity the traveler skips stays as one short line with the reason, so nothing is hidden without saying so. In `s4` choosing a traveler also opens the schedule of every alternative.
  - **Days:** in the tab `route` a row of buttons with `aria-pressed`, not a second `tablist`: one for every day of the plan in order, with its weekday, its date and the number of activities (of the chosen traveler, when there is one), and then "כל הימים". The first day is open at the start and after another scenario is chosen. The filter keeps the chosen day. In an alternative of `s4` there are no such buttons, and all the days are in one list.
- **Links and resources:** an ordinary link, `<a href="https://...">`, to the repo or to the source of a photo is allowed: it loads nothing until someone clicks it. Its address comes from the JSON. Loading a resource from another host stays forbidden everywhere: `src`, the `href` of `<link>`, `fetch`, and `url(...)` in CSS and SVG.
- **Local resources:** one narrow exception in each file type, and everything else stays forbidden.
  - **CSS:** `@font-face` and `url(...)` are allowed only with a relative path to a file that exists, and that is still under `web/` after `..` is resolved. Forbidden anywhere in a CSS file: `http:`, `https:`, any other scheme, `data:`, `//`, a path that starts with `/`, a backslash inside `url(...)`, `@import` and `image-set(`.
  - **SVG (logo and favicon):** `url(#id)` is allowed only when that `id` is defined exactly once in the same file. Any other `url(...)`, `script`, `style`, `foreignObject`, `a`, `image`, `use`, `iframe`, an event handler, `href`, `src`, `//`, `javascript:` and `data:` stay forbidden.
- **Colors:** the brand colors were sampled from the logo. Contrast is computed with the WCAG 2 formula, and white text on a color has the same ratio as that color on white.

  | Token | Hex | Use | On `#ffffff` | On `#f4f6f9` |
  |---|---|---|---|---|
  | `--ink` | `#161c36` | Text, header, footer, the active tab and every structural element | 16.75 | 15.47 |
  | `--brand-plum` | `#93147d` | Brand layer at the top of the page only: logo, hero, brand stripes and tags | 7.96 | 7.36 |
  | `--accent` | `#c4006a` | Brand emphasis and the main button only | 5.91 | 5.46 |
  | `--decor` | `#f80088` | Decoration only | 3.93 | 3.63 |
  | `--muted` | `#404d5d` | Secondary text | 8.61 | 7.96 |
  | `--propose` | `#1d4ed8` | Action | 6.70 | 6.19 |
  | `--veto` | `#b91c1c` | Action | 6.47 | 5.98 |
  | `--revise` | `#9a4a00` | Action | 6.26 | 5.78 |
  | `--approve` | `#166534` | Action | 7.13 | 6.59 |
  | `--escalate` | `#6b21a8` | Action | 8.72 | 8.05 |

  - Every token except `--decor` has at least 4.5:1 on both backgrounds, and every action color also on its own soft background. `--decor` is below 4.5:1, so it is never the color of text and never behind text.
  - `--accent` and `--decor` never show a status or an error: no CSS rule for an action, a status or the notice uses them. `--brand-plum` is close in hue to `--escalate`, so it is not used in the replay stage, the result or any place that shows a status. `--accent` and `--veto` have almost the same brightness (1.10:1), so a surface rule separates them too:
  - **Surfaces:** the main brand button is a solid fill of `--accent` with white text. The five actions are always soft tags: a light pastel background, text in the color of the action, a border, an icon and a word. An action is never a solid fill, and never color alone.
  - Text is never placed directly on a photo, only on a solid surface.
- **Assets (from M8.2):** `images` and `web/images/credits.json` are added in M8.2. In M8.1 neither exists, the export does not read them, and no test requires them.
  - **Logo:** an SVG drawn from the original, all shapes as paths, without the line "by Place-IL". The credit "© Place IL" is in the footer. The source files in `docs/assets/` stay out of git.
  - **Font:** Heebo, served from `web/fonts/` as a `.woff2` subset (Hebrew, basic Latin, digits, punctuation and `₪`), with its OFL license text next to it and a system font as fallback.
  - **Photos:** one for the hero and one for each destination of a submitted plan, as WebP of at most 250 KB each. `web/images/credits.json` records the file, the Hebrew alternative text, the author, the license and its page (`license_url`), the source page (`source_url`), and what was changed (`changes_he`, never empty, because every photo was resized or cropped and converted to WebP). Both addresses start with `https://`. Only a license that allows free use on a public site. The export copies it into `images` and stops when a file or a field is missing or empty, a file is over 250 KB, or an address is not `https://`. The page shows the credits in a closed `<details>` in the footer, each with its author, source, license and changes, and says there that the photos are illustrations and not the hotels or activities of the catalog. The page does not name the model; `meta.model` stays in the JSON.
- **Publishing (`.github/workflows/pages.yml`):** triggers are `workflow_dispatch` and a `push` to `main` that touches `your_solution/yourProjectCode/web/**` or `.github/workflows/pages.yml`. The uploaded artifact path is `your_solution/yourProjectCode/web`. Permissions: `contents: read`, `pages: write`, `id-token: write`.
