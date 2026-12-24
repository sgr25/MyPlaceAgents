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
    lodging_tradeoffs: list[TradeoffItem] = Field(default_factory=list)
    summary_he: str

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

## 4. CLI Contract & Error Codes

| Command | Arguments | Exit Codes |
| :--- | :--- | :--- |
| `python -m src.cli agent` | `--name <budget\|itinerary\|compliance>` `--input <file>` `--output <file>` | `0`: valid output, `1`: schema failure, `2`: config/API error |
| `python -m src.cli run` | `--scenarios s1 s2 s3 s4` `--out ../outputs` `--sleep 1.0` `--force` (redo finished scenarios) `--no-cache` | `0`: all passed `HardOutputGuard`, `1`: validation/alt failure, `2`: config/API/circuit-breaker error |

### Error Codes (`src/errors.py`)
- `ERR_CONFIG_MISSING_KEY`, `ERR_WORLD_SCHEMA_INVALID`, `ERR_LLM_API_TRANSIENT`, `ERR_LLM_API_FATAL`, `ERR_LLM_SCHEMA_VIOLATION`, `ERR_CIRCUIT_BREAKER_TRIPPED`, `ERR_ALTERNATIVES_INSUFFICIENT`, `ERR_RETRY_LIMIT`, `ERR_DAILY_QUOTA`.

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
| **STD-26** | Integration (Mock LLM) | Quality note still open in Round 3 | `status="feasible"`, level `WARNING`, reasoned tradeoff, never `infeasible`. |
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
| **STD-39** | Unit (`llm_client`) | Non-transient error, unconfigured client, daily-quota wordings, repair prompt, `thinking_level` | `ERR_LLM_API_FATAL` with the key redacted and no retry; quota not retried; the validation error is in the repair prompt; `thinking_level` is sent and is part of the cache key; a network drop (`httpx.TransportError`, `ConnectionError`) is retried. |
| **STD-40** | Unit (`preflight`) | `s4` with `relax={"budget"}` | `LON`: `min_cost_ils == 21305`, `min_cost_quiet_ils == 22185`. |
| **STD-41** | Integration (Mock LLM) | Alternative that relaxes `budget` | `question_for_human` carries the cost, the excess and the minimum, all computed by code, also when the LLM text omits them. |
| **STD-42** | Integration (Mock LLM) | A call fails 3 times with a transient error | `ERR_LLM_API_TRANSIENT`: the scenario stops with no further call and no output file; a rerun resumes it. If the failing call is the narrative, templates are used instead. |
| **STD-43** | Integration (Mock LLM) | Feasible plan with a middle day empty for lack of money; draft returned after Round 3 with open notes | First case: the `compliance` `approve` names the empty day. Second case: no `compliance` event after its last `veto`; the final `travel_agent` `approve` names every open `WARNING`. Only the demoted notes have a code tradeoff. |

## 6. Check Levels (single source of truth)

The reviewer's only name is `compliance` (agent, trace and documents). `HardOutputGuard` is a code gate, not an agent.

| Level | Effect | Findings |
| :--- | :--- | :--- |
| `HARD_VETO` | Blocks. Can lead to `infeasible`. | Stricter than `validate.py` on model junk: empty or repeated `traveler_ids`, empty room, activity with no participants, excluded traveler left in a booking. Every `validate.py` rule: grounding and missing or invalid ids, destination, `abroad_only`, everyone travels, passport, documents, transport, beds and rooms, group and personal budget, steps, days and hours (including Shabbat), `duration_min`, arrival and departure timing, overlap, vegetarian food. |
| `QUALITY_REVISE` | Back to the agent while a round is left. Never causes `infeasible`. | `DUPLICATE_SAME_DAY`, `EMPTY_DAY`, `REPEAT_ACTIVITY`, `QUIET_NIGHTLIFE`, `SOFT_WISH`. |
| `WARNING` | Does not block. | A quality note still open in Round 3 (with a tradeoff), a wish the catalog cannot satisfy, soft remarks. |

**Suitable alternative** (for one traveler and slot): an activity of the chosen destination that the traveler does not already have in the trip, open that day, within `max_steps` and diet, long enough inside opening hours and the arrival/departure window, not overlapping the traveler's other items, and affordable within both the group and personal budget after the swap. For food the alternative is another food activity that suits the diet of everyone sharing that meal, so the rule never splits the table; if none exists there is no note. Otherwise the alternative is a non-food activity. Nightlife is never an alternative for a traveler who wishes `"שקט"`.

- `DUPLICATE_SAME_DAY`: same traveler, same `activity_id`, same date, not overlapping, and a suitable alternative exists.
- `EMPTY_DAY`: a traveler has nothing on a middle day and a suitable activity exists. If the only thing missing is money (an activity would be suitable without the affordability condition), it is a `WARNING`, never silent. Arrival and departure days are exempt.
- `REPEAT_ACTIVITY`: same traveler and `activity_id` on different dates, and any suitable alternative exists. In Round 3 a repeat that serves a traveler's wish may stay, with a tradeoff.
- `QUIET_NIGHTLIFE`: a `"שקט"` traveler in a nightlife activity. A tradeoff never exempts it. `tradeoffs` keeps the official four fields; activity, hotel and transport ids go inside the text.
- `SOFT_WISH`: `"טבע"`, `"חיי לילה"` or `"שקט"` (hotel) unmet. It is a `WARNING` only when code proves, from lower bounds, that the chosen destination cannot meet it under the hard rules (no quiet accessible hotel, or no activity of the category that is open, accessible, inside the travel window of any transport and affordable). Otherwise, a forgotten wish included, it is `QUALITY_REVISE`.
- **Known limit:** `compliance` is code only. It does not check whether free text (`tradeoffs`, summaries) is true. `roles.md` and `rules.md` say so.

**Round 3:** open quality notes become `WARNING`. The same happens when the attempts of an alternative run out. For these demoted notes only, `travel_agent` code adds a tradeoff (`traveler_id`, the id in the text, what was left unresolved and why) where no model tradeoff covers it. Any other `WARNING` gets no tradeoff.

**Open warnings are never silent:** the `summary` of a `compliance` `approve` lists every open `WARNING`, for example a middle day left empty for lack of money. When the returned draft was not approved by `compliance` (notes demoted after the last round, or a return to an earlier draft), `compliance` does not review it again and its last `veto` stands. Instead, the `summary` of the final `travel_agent` `approve` lists every open `WARNING` of that draft, demoted notes included, in addition to their tradeoffs. For an alternative, the final `escalate` lists them.

**Trace:** every `compliance` rejection is logged as `veto`, with a Hebrew summary that starts with the kind of cause: "חוק", "תקציב" or "איכות" (several if several apply). `compliance` is the only agent that logs `veto`. `severity` still decides the outcome: `QUALITY_REVISE` never causes `infeasible`.

**Best draft:** among drafts with no `HARD_VETO`, `best_hard_valid_plan` has the fewest `SOFT_WISH`, `QUIET_NIGHTLIFE` and `EMPTY_DAY` notes; then the fewest distinct `(code, activity_id)` among `DUPLICATE_SAME_DAY` and `REPEAT_ACTIVITY`; then the cheaper, then the newer. A draft with no quality notes is approved at once. If Round 3 breaks a hard constraint, or the call cap is reached, and such a draft exists, it is returned, logged as `revise`, and its notes become `WARNING` with tradeoffs.

**Expected on s0** (do not block it; asserted by STD-21): `REPEAT_ACTIVITY` on 2027-03-17 for `A-ETH-01` (two travelers) and `A-ETH-08` (one traveler), nothing else. The repeated meals at `A-ETH-06` give no note: it is the only vegetarian restaurant in Eilat.

## 7. Quota-Safe Execution

- **Two limits, per scenario:** `MAX_LOGICAL_CALLS=15` model calls (agents, a schema repair and alternatives) and `MAX_HTTP_RETRIES=8` retries of transient errors (`429`, `500`, `502`, `503`, `504`, timeout, `httpx.TransportError`, `ConnectionError`), at most 2 for one call, after 30s and 60s. Both counters are logged separately. Worst case 23 requests, above the free tier's 20 per day. Every other error is `ERR_LLM_API_FATAL` and is not retried. A daily-quota `429` (matched case-insensitively: `per day`, `daily`, `quota_exceeded`) is not retried (`ERR_DAILY_QUOTA`); using up the retry limit raises `ERR_RETRY_LIMIT`.
- **Spending order:** only `budget`, `itinerary` and the infeasible narrative call the LLM; `compliance` never does. With no revisions a feasible scenario takes 2 calls and an infeasible one 5. `AlternativeSubPipeline` stops at 2 valid alternatives. Each alternative gets at most 2 internal attempts. The worst path (3 failed rounds, 2 alternatives using both attempts, narrative) is 15 calls, with no margin for a schema repair or a failed candidate.
- **Limit reached:** return `best_hard_valid_plan` if there is one; otherwise write nothing and exit with the error.
- **Transient failure (fail-fast):** when a call still fails after its 2 retries (`ERR_LLM_API_TRANSIENT`), the orchestrator stops the scenario at once, makes no further call and writes no output for it, so a later run resumes it. Finished scenarios and cached responses are kept. Exception: if the failing call is the infeasible narrative, which is the last call, templates are used (FR-21).
- **Call budget:** at least 16 successful calls until the end of Stage 4: 11 for the four scenarios with no revisions (2 + 2 + 2 + 5), 2 for the isolated Stage 3 tests and 3 smoke calls (one per LLM schema: logistics, itinerary, narrative).
- **Alternatives:** two must differ in destination, travelers or hotels. Code validates each against the `HARD_VETO` rules it did not relax and tries the next candidate when one fails.
- **Non-convergence:** if Pre-flight found a feasible destination and no draft passed, the reason says the planning did not converge in 3 rounds. It is a safety net to investigate and fix, not a wanted final result: such a scenario is not treated as finished.
- **Resume:** scenarios run one at a time; unless `--force`, a scenario is skipped when its outputs pass `HardOutputGuard` and, if `infeasible`, Pre-flight also finds no feasible destination.
- **Schema repair:** the second prompt carries the validation error.
- **Cache (development):** key = SHA-256 of model, full prompt (which carries the input), temperature, response schema and thinking level. Only schema-valid responses are stored, under `.runs/cache/`. `--no-cache` bypasses it.
- **Model change:** `GEMINI_MODEL` switches to a paid or other model; one final run uses one model for all four scenarios.
- **Config:** `LLM_TIMEOUT_SEC` (default 180), `LLM_THINKING_LEVEL` (default `low`).
