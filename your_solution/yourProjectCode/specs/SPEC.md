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
| `python -m src.cli run` | `--scenarios s1 s2 s3 s4` `--out ../outputs` `--sleep 1.0` `--force` (redo finished scenarios) `--no-cache` | `0`: all passed `HardOutputGuard`, `1`: validation/alt failure, `2`: config/API/circuit-breaker error |

`agent` reads `--input` as the agent's input model and never rebuilds it from a scenario. It writes only the schema output to `--output`, and prints the model, thinking level, date and call count for copying into `agent.md`, with the tokens and `finish_reason` of each answer, and one line per HTTP request with its duration and outcome (§7), also when the run fails. An input that does not fit its model is a schema failure (`1`); a file that cannot be read or written is `2`. On any failure nothing is written to `--output`, and the summary is still printed. It uses no response cache, so a second attempt is a real one.

`agent` runs with `schema_retries=0`: an answer that does not fit the schema is a visible failure of that attempt (`1`), never repaired silently. Transient errors keep the limits of §7, so one run sends at most 3 requests, and the summary lists the code of each HTTP error. The raw text of a rejected or truncated answer is saved under `.runs/agent/`.

### Error Codes (`src/errors.py`)
- `ERR_CONFIG_MISSING_KEY`, `ERR_WORLD_SCHEMA_INVALID`, `ERR_LLM_API_TRANSIENT`, `ERR_LLM_API_FATAL`, `ERR_LLM_SCHEMA_VIOLATION`, `ERR_CIRCUIT_BREAKER_TRIPPED`, `ERR_ALTERNATIVES_INSUFFICIENT`, `ERR_RETRY_LIMIT`, `ERR_DAILY_QUOTA`, `ERR_LLM_OUTPUT_TRUNCATED`.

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
| **STD-15** | Integration (Mock LLM) | Round 1 `compliance` hard veto -> Round 2 `itinerary` revise -> approve | `status="feasible"`, `round <= 2`, `trace` shows `propose -> veto -> revise -> approve` (a `compliance` quality rejection is also `veto`), exact `budget.total`. |
| **STD-16** | Integration (Mock LLM) | Cumulative rejection memory check across Rounds 1 -> 2 -> 3 | Round 2 & 3 prompts include all prior `offending_ids` and violation messages. |
| **STD-17** | Integration (Mock LLM) | `HARD_VETO` in all 3 rounds | Stops at `round=3`, logs `escalate`, runs `AlternativeSubPipeline`, returns `status="infeasible"`. |
| **STD-18** | Integration (Mock LLM) | `s4` Pre-flight 0 feasible destinations | First event: `travel_agent` `propose` with the blockers, no `veto` for them. `budget`, `itinerary` and `compliance` events of each alternative are logged with its prefix, `round` restarts at 1 and stays <= 2. Last event `escalate`. Emits >= 2 fully validated alternatives. |
| **STD-19** | Contract / Hygiene | Scan repo files & validate schemas | No `.env` tracked, `.env.example` exists with empty values, no `AIza`/`sk-` secrets, `TraceEvent(round=4)` raises `ValidationError`. |
| **STD-20** | E2E (Live API) | `cli run --scenarios s1 s2 s3 s4` followed by `validate.py` | Exit code `0`, 0 failures, `s1..s3` feasible, `s4` infeasible with >= 2 valid alternatives. Default `pytest` stays 100% offline; STD-20 runs live only in T4.3. |
| **STD-21** | Regression (`compliance`, `budget`) | `example_trip_plan.json` (s0) | 0 `HARD_VETO`. Quality notes equal the list in §6 and do not block. |
| **STD-22** | Unit (quality) | Same `activity_id` twice on one day, not overlapping | `QUALITY_REVISE`; none for food with no suitable alternative. |
| **STD-23** | Unit (quality) | Middle day empty while a suitable activity exists | `QUALITY_REVISE`; `WARNING` when only money rules out every activity; arrival and departure days never. |
| **STD-24** | Unit (quality) | Repeat across days with and without an alternative | `QUALITY_REVISE` / nothing. |
| **STD-25** | Unit (quality) | `"שקט"` traveler at nightlife, with and without a matching tradeoff | `QUALITY_REVISE` in both cases. |
| **STD-26** | Integration (Mock LLM) | Quality note still open in Round 3 | `status="feasible"`, level `WARNING`, exactly one code tradeoff per note, never `infeasible`. |
| **STD-27** | Integration (Mock LLM) | Round 2 hard-valid, Round 3 breaks a hard constraint | Round 2 draft returned, `revise` logged. |
| **STD-28** | Integration (Mock LLM) | Any draft reviewed by `compliance` | No LLM call is made by `compliance`. |
| **STD-29** | Unit (`llm_client`) | Transient errors, schema repair, daily quota, cache hit | Logical calls (15) and HTTP retries (8) are counted and logged separately; a daily quota error is not retried; a cache hit counts as neither. |
| **STD-30** | Integration (Mock LLM) | Interrupted run started again | Finished scenarios skipped, cached calls not repeated. |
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
| **STD-41** | Integration (Mock LLM) | Alternative that relaxes `budget` | `question_for_human` carries the cost, the excess and the minimum, all computed by code, also when the LLM text omits them. |
| **STD-42** | Integration (Mock LLM) | A call fails 3 times with a transient error | `ERR_LLM_API_TRANSIENT`: the scenario stops with no further call and no output file; a rerun resumes it. If the failing call is the narrative, templates are used instead. |
| **STD-43** | Integration (Mock LLM) | Feasible plan with a middle day empty for lack of money; draft returned after Round 3 with open notes | First case: the `compliance` `approve` names the empty day. Second case: no `compliance` event after its last `veto`; the final `travel_agent` `approve` names every open `WARNING`. In both cases every open `WARNING` has exactly one code tradeoff. |
| **STD-44** | Unit (quality) | `s3_run1` with one overlapping activity; the same draft with an unknown id, an unreadable time, or over budget | 5 `OVERLAP` and the same 12 quality notes, no two findings identical; hard violations only in the other three. An activity three times on one day and twice on another gives one `DUPLICATE_SAME_DAY` per date and one `REPEAT_ACTIVITY`. |
| **STD-45** | Unit (compliance, quality) | Findings about an activity or a day | `dates` holds every relevant date; a repeat names all its days. |
| **STD-46** | Unit (`agent_inputs`) | The 17 findings of STD-44 | Grouped lines, `HARD_VETO` first, one line for the 5 `OVERLAP`, no finding lost. |
| **STD-47** | Unit (`agent_inputs`) | Every activity, weekday and traveler of `s1`-`s4` | Listed as open and eligible exactly when `compliance` accepts it; Saturday of `s2` is a bottleneck for the `"שקט"` traveler. |
| **STD-48** | Unit (`agent_inputs`) | `s2`, capped traveler, `ETH` | `middle_days_min_ils == 230`. |
| **STD-49** | Contract (`agent_inputs`) | Inputs of `budget` and `itinerary` for `s1`-`s4` | None of the hidden fields of `design.md` §4.1, and no `notes` or `story` text of the scenario. |
| **STD-50** | Unit (best draft) | Open findings with a matching, a vague and no model tradeoff; a wish the destination cannot satisfy | One code tradeoff per finding; the matching model tradeoff is replaced. |
| **STD-51** | Unit (`llm_client`) | Answer cut off by the token limit; thinking level per role; call record; request record after success, retry and each kind of final failure | `ERR_LLM_OUTPUT_TRUNCATED` after one call; each role sends its own level and the `response_json_schema`, which holds only supported keywords for all three answer schemas; model, level, `finish_reason` and input, thinking and output tokens are kept for every answer, also a truncated one. Every request sent leaves one duration and one outcome in the format of §7, also when the call finally fails; an error message that holds the key leaves no trace of it in the record; a cache hit and a client with no key leave none; a new scenario clears them. |
| **STD-52** | Hygiene (Stage 3 files) | `agent.md`, `prompts/`, `test_input.json` | Prompt text between fixed markers equals the prompt file, line endings normalised; the input equals what code builds, except the declared overlap of `compliance`. The logistics behind the `itinerary` input are those of `s2_run1` and have no hard or budget violation. Every `test_output.json` exists and meets the pass criteria of FR-13. |
| **STD-53** | Unit (`agent_inputs`, narrative) | `s4` input built by code alone; answers with a number that is not in the input, two questions, or fewer lines than blocked destinations; numbers with separators, dates from a reason and ordinals; non-convergence | The bad answers give the template after one call; the legitimate numbers do not; non-convergence never calls the model. |
| **STD-54** | Unit (agents) | First proposal and revision through a mock LLM; an illegal proposal; the `compliance` input of FR-13, run twice | Each LLM agent makes one call with its own role, prompt and schema; a revision prompt holds the previous proposal and every finding; the illegal proposal is returned as is and vetoed by `compliance`; 5 violations and 12 notes both times, draft unchanged. |
| **STD-55** | Unit (`cli agent`) | Each agent with a mock LLM; bad input; schema, API and configuration errors | Exit codes of §4; the prompt holds exactly the input file; only the schema output is written, and nothing on failure; a rejected or truncated answer is one request, exits non-zero and is saved raw under `.runs/`; the summary goes to stdout, names every HTTP error code and shows the duration and outcome of every request, also after a final failure; `compliance` needs no key and makes no call. |

## 6. Check Levels (single source of truth)

The reviewer's only name is `compliance` (agent, trace and documents). `HardOutputGuard` is a code gate, not an agent.

| Level | Effect | Findings |
| :--- | :--- | :--- |
| `HARD_VETO` | Blocks. Can lead to `infeasible`. | Stricter than `validate.py` on model junk: empty or repeated `traveler_ids`, empty room, activity with no participants, excluded traveler left in a booking. Every `validate.py` rule: grounding and missing or invalid ids, destination, `abroad_only`, everyone travels, passport, documents, transport, beds and rooms, group and personal budget, steps, days and hours (including Shabbat), `duration_min`, arrival and departure timing, overlap, vegetarian food. |
| `QUALITY_REVISE` | Back to the agent while a round is left. Never causes `infeasible`. | `DUPLICATE_SAME_DAY`, `EMPTY_DAY`, `REPEAT_ACTIVITY`, `QUIET_NIGHTLIFE`, `SOFT_WISH`. |
| `WARNING` | Does not block. | A quality note still open in Round 3, a wish the catalog cannot satisfy, a middle day empty for lack of money. Each gets a code tradeoff in the returned plan. |

**Suitable alternative** (for one traveler and slot): an activity of the chosen destination that the traveler does not already have in the trip, open that day, within `max_steps` and diet, long enough inside opening hours and the arrival/departure window, not overlapping the traveler's other items, and affordable within both the group and personal budget after the swap. For food the alternative is another food activity that suits the diet of everyone sharing that meal, so the rule never splits the table; if none exists there is no note. Otherwise the alternative is a non-food activity. Nightlife is never an alternative for a traveler who wishes `"שקט"`.

- `DUPLICATE_SAME_DAY`: same traveler, same `activity_id`, same date, not overlapping, and a suitable alternative exists. One note per traveler, activity and date, however many times it appears that day.
- `EMPTY_DAY`: a traveler has nothing on a middle day and a suitable activity exists. If the only thing missing is money (an activity would be suitable without the affordability condition), it is a `WARNING`, never silent. Arrival and departure days are exempt.
- `REPEAT_ACTIVITY`: same traveler and `activity_id` on different dates, and any suitable alternative exists. One note per traveler and activity, listing every date on which it appears. In Round 3 a repeat that serves a traveler's wish may stay, with a tradeoff.
- `QUIET_NIGHTLIFE`: a `"שקט"` traveler in a nightlife activity. A tradeoff never exempts it. `tradeoffs` keeps the official four fields; activity, hotel and transport ids go inside the text.
- `SOFT_WISH`: `"טבע"`, `"חיי לילה"` or `"שקט"` (hotel) unmet. It is a `WARNING` only when code proves, from lower bounds, that the chosen destination cannot meet it under the hard rules (no quiet accessible hotel, or no activity of the category that is open, accessible, inside the travel window of any transport and affordable). Otherwise, a forgotten wish included, it is `QUALITY_REVISE`.
- **Known limit:** `compliance` is code only. It does not check whether free text (`tradeoffs`, summaries) is true. `roles.md` and `rules.md` say so.

**Quality next to a hard violation:** quality checks run on the same draft as the hard checks. They are skipped only when the draft has a `DESTINATION` violation (compliance stops there, so later errors stay unreported), a `GROUNDING` violation, a date or time that cannot be parsed, or a budget violation, because the notes would then crash or mislead.

**Revision brief:** findings with the same severity, code, sorted dates and sorted non-traveler ids become one line with the list of travelers. `HARD_VETO` lines come first. The rejection log sent with it holds earlier rounds only.

**Round 3:** open quality notes become `WARNING`. The same happens when the attempts of an alternative run out. `travel_agent` code owns the tradeoffs of open findings: each finding still open in the returned plan, a demoted note or any other `WARNING` (such as a wish the destination cannot satisfy), gets exactly one code tradeoff (`traveler_id`, the id in the text, what was left unresolved and why). A model tradeoff that names the same traveler and id is replaced by it. `itinerary` writes `tradeoffs` only about its own voluntary choices; `budget` writes none.

**Open warnings are never silent:** the `summary` of a `compliance` `approve` lists every open `WARNING`, for example a middle day left empty for lack of money. When the returned draft was not approved by `compliance` (notes demoted after the last round, or a return to an earlier draft), `compliance` does not review it again and its last `veto` stands. Instead, the `summary` of the final `travel_agent` `approve` lists every open `WARNING` of that draft, demoted notes included, in addition to their tradeoffs. For an alternative, the final `escalate` lists them.

**Narrative:** the LLM gets `NarrativeInput` only, built by code from Pre-flight, `compute_budget` and the validated alternatives; blockers, minimums and excesses (personal ones included) have no other source. It is called only when Pre-flight found no feasible destination. Non-convergence uses the code template, because no deterministic reason exists that a model could explain. Code checks the answer:
- `violated_constraints` has exactly one non-blank line per entry of `blocked`.
- `question_for_human` has exactly one question mark.
- Every number written in digits in either field appears in the input, as a number or inside a string (a date in a reason, for example). Thousands separators are ignored (`21,305` equals `21305`). The numbers 1..N of the alternatives are part of the input, so ordinal numbering is allowed; the prompt forbids any other count in digits.

If a check or the call fails, the templates of FR-21 are used, with no further call. Then the cost, the excess (group and personal) and the minimum of a budget alternative are appended when missing (STD-41). **Known limit:** code cannot tell whether the model added a reason in words, wrote a number in words, or attached a correct number to the wrong thing.

**Trace:** every `compliance` rejection is logged as `veto`, with a Hebrew summary that starts with the kind of cause: "חוק", "תקציב" or "איכות" (several if several apply). `compliance` is the only agent that logs `veto`. `severity` still decides the outcome: `QUALITY_REVISE` never causes `infeasible`.

**Best draft:** among drafts with no `HARD_VETO`, `best_hard_valid_plan` has the fewest `SOFT_WISH`, `QUIET_NIGHTLIFE` and `EMPTY_DAY` notes; then the fewest distinct `(code, activity_id)` among `DUPLICATE_SAME_DAY` and `REPEAT_ACTIVITY`; then the cheaper, then the newer. A draft with no quality notes is approved at once. If Round 3 breaks a hard constraint, or the call cap is reached, and such a draft exists, it is returned, logged as `revise`, and its notes become `WARNING` with tradeoffs.

**Expected on s0** (do not block it; asserted by STD-21): `REPEAT_ACTIVITY` on 2027-03-17 for `A-ETH-01` (two travelers) and `A-ETH-08` (one traveler), nothing else. The repeated meals at `A-ETH-06` give no note: it is the only vegetarian restaurant in Eilat.

## 7. Quota-Safe Execution

- **Two limits, per scenario:** `MAX_LOGICAL_CALLS=15` model calls (agents, a schema repair and alternatives) and `MAX_HTTP_RETRIES=8` retries of transient errors (`429`, `500`, `502`, `503`, `504`, timeout, `httpx.TransportError`, `ConnectionError`), at most 2 for one call, after 30s and 60s. Both counters are logged separately. Worst case 23 requests, above the free tier's 20 per day. Every other error is `ERR_LLM_API_FATAL` and is not retried. A daily-quota `429` (matched case-insensitively: `per day`, `daily`, `quota_exceeded`) is not retried (`ERR_DAILY_QUOTA`); using up the retry limit raises `ERR_RETRY_LIMIT`.
- **Spending order:** only `budget`, `itinerary` and the infeasible narrative call the LLM; `compliance` never does. With no revisions a feasible scenario takes 2 calls and an infeasible one 5. `AlternativeSubPipeline` stops at 2 valid alternatives. Each alternative gets at most 2 internal attempts. The worst path (3 failed rounds, 2 alternatives using both attempts) is 14 calls, because non-convergence makes no narrative call (§6). That leaves one call for a schema repair, and no margin for a failed candidate.
- **Limit reached:** return `best_hard_valid_plan` if there is one; otherwise write nothing and exit with the error.
- **Transient failure (fail-fast):** when a call still fails after its 2 retries (`ERR_LLM_API_TRANSIENT`), the orchestrator stops the scenario at once, makes no further call and writes no output for it, so a later run resumes it. Finished scenarios and cached responses are kept. Exception: if the failing call is the infeasible narrative, which is the last call, templates are used (FR-21).
- **Call budget:** at least 16 successful calls until the end of Stage 4: 11 for the four scenarios with no revisions (2 + 2 + 2 + 5), 2 for the isolated Stage 3 tests and 3 smoke calls (one per LLM schema: logistics, itinerary, narrative).
- **Alternatives:** two must differ in destination, travelers or hotels. Code validates each against the `HARD_VETO` rules it did not relax and tries the next candidate when one fails.
- **Non-convergence:** if Pre-flight found a feasible destination and no draft passed, the reason says the planning did not converge in 3 rounds. It is a safety net to investigate and fix, not a wanted final result: such a scenario is not treated as finished.
- **Resume:** scenarios run one at a time; unless `--force`, a scenario is skipped when its outputs pass `HardOutputGuard` and, if `infeasible`, Pre-flight also finds no feasible destination.
- **Schema repair:** the second prompt carries the validation error. `LLMClient(schema_retries=1)` is the default; `cli agent` passes `0`. An error about a rejected or truncated answer carries its raw text (`TripQuestError.raw`).
- **Cache (development):** key = SHA-256 of model, full prompt (which carries the input), temperature, response schema and thinking level. Only schema-valid responses are stored, under `.runs/cache/`. `--no-cache` bypasses it.
- **Model change:** `GEMINI_MODEL` switches to a paid or other model; one final run uses one model for all four scenarios.
- **Config:** `LLM_TIMEOUT_SEC` (default 300), `LLM_THINKING_LEVEL` (empty by default; when set it overrides every role). Defaults per role: `medium` for `itinerary`, `low` for `budget` and the narrative. One smoke call per role passed the schema and the code checks at these levels (2026-12-24).
- **Structured output:** every call sends a `response_json_schema`, and Pydantic still validates the answer against the full model. `response_schema` is not used: the API rejected the `additional_properties` that `extra="forbid"` produces there (400, smoke call of 2026-12-24). Before sending, code keeps only the keywords the SDK documents as supported (today this removes `default`), and only `$` keywords next to a `$ref`. No `max_output_tokens` is set. An answer cut off by the token limit (`finish_reason` `MAX_TOKENS`) raises `ERR_LLM_OUTPUT_TRUNCATED`: no schema repair and no retry.
- **Call record:** the client keeps, for every answer the API returned, the model and thinking level sent, `finish_reason`, and the input, thinking and output token counts. A cache hit adds no record.
- **Request record:** the client also keeps, for every HTTP request it sent, the duration in seconds (without the wait before a retry) and the outcome. It is written before any error is raised, so a call that finally fails (retries used up, daily quota, fatal error) still leaves all its requests. The outcome is exactly one of: `answered` (the API returned an answer, also a truncated or schema-invalid one), the HTTP status code (`503`), or, when the error has none, the exception class name (`RemoteProtocolError`, `ReadTimeout`). It is never empty or `None`, and never holds the exception message, so it cannot carry the API key. A cache hit, or a client with no key, sends no request and adds no record. The records live in memory only, for the run summary, and are cleared with the other counters at the start of a scenario; nothing is added to `.runs/` or to any output file. Timeout, retry policy, thinking levels and error codes do not change.
