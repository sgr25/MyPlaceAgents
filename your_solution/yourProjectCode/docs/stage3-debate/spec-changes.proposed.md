# שינויים מוצעים למפרט: שלב 3

> **אושר והוחל ב-24.12.2026**, כל 24 השינויים. ההכרעות ב-[decisions.md](decisions.md).
> סעיף 3 נבדק בתרחישים s0 עד s4: כל בקשה ומגבלה שב-`notes` וב-`story` קיימת גם בשדות המובנים. רק "מארגנת הטיול" מופיע ב-`notes` בלבד, ורק `travel_agent` משתמש בו. שורת הסטטוס ב-`requirements.md` כבר הוחלה עם T3.0b ואינה כאן.

# א. מה כל סוכן רואה

## 1. `design.md` §4.1, `budget`
**קיים, נשאר בלי שינוי:**
```text
Chooses the destination when several are feasible. Does NOT see activities, passports or diet.
```
**מוצע, להוסיף מיד אחריו:**
```text
Code prepares, per destination, a table of fares, room prices for the whole stay, the time window each line leaves and who may sleep in each hotel, and, for each traveler with a personal cap, the lowest total cost of a different suitable activity on every middle day (no activity ids).
```
**נימוק:** הכרעה 1.

## 2. `design.md` §4.1, `itinerary`
**קיים, נשאר בלי שינוי:**
```text
Does NOT see hotel or transport prices, passports, other destinations, or whether a hotel is quiet.
```
**מוצע, להוסיף מיד אחריו:**
```text
Code lists once who may take part in each activity, then per day what is open and the effective hours, and names every (day, traveler) with 0 or 1 suitable activities. The prompt asks for 2 different activities per traveler on a middle day; no repeats and the budget come first, and a revision must not delete valid items that got no finding. The number 2 is our design choice, not a challenge rule.
```
**נימוק:** הכרעות 2.1 ו-2.2.

## 3. `design.md` §4.1, שדות שאסור להעביר
**קיים, נשאר בלי שינוי:**
```text
- **`travel_agent` (code):** Sees everything. Its LLM sees only the blockers and the validated alternatives.
```
**מוצע, להוסיף מיד אחריו:**
```text
- The free-text fields `notes` and `story` of the scenario are never sent to `budget` or `itinerary`: `notes` can reveal a passport date or a diet. Code turns what they need into typed fields.
```
**נימוק:** **חדש, לא נדון.** ב-`notes` של אחת המטיילות כתוב מתי הדרכון פג, ו-`budget` ו-`itinerary` לא אמורים לראות דרכונים.

## 4. `design.md` §4.1, סבב תיקון
**קיים:**
```text
the findings addressed to it and the cumulative rejection log.
```
**מוצע:**
```text
the findings addressed to it, grouped (SPEC §6), and the rejection log of earlier rounds only.
```
**נימוק:** הכרעה 4.2.

# ב. חוזים

## 5. `SPEC.md` §2, הסרת `lodging_tradeoffs`
**קיים:**
```text
    lodging: list[LodgingBooking]
    lodging_tradeoffs: list[TradeoffItem] = Field(default_factory=list)
    summary_he: str
```
**מוצע:**
```text
    lodging: list[LodgingBooking]
    summary_he: str  # why this destination, transport and hotels; becomes the summary of the propose event
```
**נימוק:** הכרעה 4.1.

## 6. `SPEC.md` §2, תאריכים בממצא
**קיים:**
```text
    message_he: str
    offending_ids: list[str] = Field(default_factory=list)
```
**מוצע:**
```text
    message_he: str
    offending_ids: list[str] = Field(default_factory=list)
    dates: list[str] = Field(default_factory=list)  # every ISO date the finding is about
```
**נימוק:** הכרעה 4.2.

## 7. `SPEC.md` §2, מודלי הקלט של הסוכנים
**קיים, נשאר בלי שינוי:**
```text
traveler_windows: dict[str, TimeWindow] = Field(default_factory=dict)
```
**מוצע, להוסיף מיד אחריו:**
```text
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
```
**נימוק:** הכרעות 1, 2.1, 4.2 ו-6.1. **השדות עצמם הם הצעה שלי**, הוויכוח קבע רק את העקרונות.

## 8. `SPEC.md` §3, כלים חדשים
**קיים, נשאר בלי שינוי:**
```text
activity/lodging dates outside the trip.
```
**מוצע, להוסיף מיד אחריו:**
```text
### 3.4 Shared rules and agent inputs
- **`src/tools/eligibility.py`:** one function each for effective hours, steps and vegetarian food. `compliance_check.py`, `quality_check.py` and the input builders all use them; no copy of these rules elsewhere.
- **`src/tools/agent_inputs.py`:** `build_budget_input`, `build_itinerary_input` and `group_findings`. Deterministic, no LLM.
- **Bottleneck:** a (middle day, traveler) with at most one activity that is open, within steps and diet, and not nightlife for a traveler who wishes `"שקט"`.
- **`middle_days_min_ils`:** the lowest total price of one suitable activity per middle day, all different.
```
**נימוק:** הכרעות 1, 2.1 ו-4.2.

## 9. `SPEC.md` §4, פקודת `agent`
**קיים, נשאר בלי שינוי:**
```text
...s1 s2 s3 s4` `--out ../outputs` `--sleep 1.0` `--force` (redo finished scenarios) `--no-cache` | `0`: all passed `HardOutputGuard`, `1`: validation/alt failure, `2`: config/API/circuit-breaker error |
```
**מוצע, להוסיף מיד אחריו:**
```text
`agent` reads `--input` as the agent's input model and never rebuilds it from a scenario. It writes only the schema output to `--output`, and prints the model, thinking level, date and call count for copying into `agent.md`.
```
**נימוק:** הכרעות 6.1 ו-6.3.

## 10. `SPEC.md` §4, קוד שגיאה
**קיים:**
```text
`ERR_RETRY_LIMIT`, `ERR_DAILY_QUOTA`.
```
**מוצע:**
```text
`ERR_RETRY_LIMIT`, `ERR_DAILY_QUOTA`, `ERR_LLM_OUTPUT_TRUNCATED`.
```
**נימוק:** הכרעה 4.3.

# ג. כללי הבדיקה והפשרות

## 11. `SPEC.md` §6, מי כותב `tradeoffs`
**קיים:**
```text
For these demoted notes only, `travel_agent` code adds a tradeoff (`traveler_id`, the id in the text, what was left unresolved and why) where no model tradeoff covers it. Any other `WARNING` gets no tradeoff.
```
**מוצע:**
```text
`travel_agent` code owns the tradeoffs of open findings: each finding still open in the returned plan, a demoted note or any other `WARNING` (such as a wish the destination cannot satisfy), gets exactly one code tradeoff (`traveler_id`, the id in the text, what was left unresolved and why). A model tradeoff that names the same traveler and id is replaced by it. `itinerary` writes `tradeoffs` only about its own voluntary choices; `budget` writes none.
```
**נימוק:** הכרעות 2.3 ו-4.1. **ההחלפה היא תוספת שלי:** `mentions` כבר מזהה פשרה שמציינת מטייל ומזהה, וכך אין כפילות גם כשהמודל לא מציית.

## 12. `SPEC.md` §6, שורת `WARNING` בטבלה
**קיים:**
```text
A quality note still open in Round 3 (with a tradeoff), a wish the catalog cannot satisfy, soft remarks. |
```
**מוצע:**
```text
A quality note still open in Round 3, a wish the catalog cannot satisfy, a middle day empty for lack of money. Each gets a code tradeoff in the returned plan. |
```
**נימוק:** הכרעה 2.3. "soft remarks" לא הוגדר בשום מקום.

## 13. `SPEC.md` §6, איכות לצד הפרה קשיחה
**קיים, נשאר בלי שינוי:**
```text
`roles.md` and `rules.md` say so.
```
**מוצע, להוסיף מיד אחריו:**
```text
**Quality next to a hard violation:** quality checks run on the same draft as the hard checks. They are skipped only when the draft has a `GROUNDING` violation, a date or time that cannot be parsed, or a budget violation, because the notes would then crash or mislead.

**Revision brief:** findings with the same severity, code, sorted dates and sorted non-traveler ids become one line with the list of travelers. `HARD_VETO` lines come first. The rejection log sent with it holds earlier rounds only.
```
**נימוק:** הכרעות 3.2 ו-4.2.

## 14. `design.md` §4.2, איחוד ממצאים
**קיים:**
```text
All code checks run on the same draft so every issue surfaces together.
```
**מוצע:**
```text
All code checks run on the same draft so every issue surfaces together, except quality checks on a draft that is structurally broken or over budget (SPEC §6).
```
**נימוק:** הכרעה 3.2.

## 15. `requirements.md` FR-09
**קיים:**
```text
in Round 3 it becomes `WARNING` and requires a reasoned Hebrew `tradeoffs` entry (SPEC §6).
```
**מוצע:**
```text
in Round 3 it becomes `WARNING`. Every wish still unmet in the returned plan, also one the catalog cannot satisfy, gets a Hebrew `tradeoffs` entry written by code (SPEC §6).
```
**נימוק:** הכרעה 2.3. `scenarios/README.md` דורש זאת.

# ד. קריאות למודל

## 16. `SPEC.md` §7, הגדרות
**קיים:**
```text
`LLM_THINKING_LEVEL` (default `low`).
```
**מוצע:**
```text
`LLM_THINKING_LEVEL` (empty by default; when set it overrides every role). Defaults per role: `medium` for `itinerary`, `low` for `budget` and the narrative, to be confirmed by the smoke calls.
- **Structured output:** every call sends a `response_schema`, and Pydantic still validates the answer. No `max_output_tokens` is set. An answer cut off by the token limit (`finish_reason` `MAX_TOKENS`) raises `ERR_LLM_OUTPUT_TRUNCATED`: no schema repair and no retry.
```
**נימוק:** הכרעה 4.3.

## 17. `requirements.md` §4, Determinism
**קיים:**
```text
`thinking_level = LLM_THINKING_LEVEL` (default `low`) for all LLM calls. Every agent response is validated with Pydantic. Sending a `response_schema` to the API is planned, not implemented: verify it with one live smoke call per schema when the agents are built.
```
**מוצע:**
```text
a `thinking_level` per role (SPEC §7) for all LLM calls. Every call sends a `response_schema` and every response is validated with Pydantic. Whether the API accepts the three schemas is not verified yet: one live smoke call per schema when the agents are built.
```
**נימוק:** הכרעה 4.3.

# ה. בדיקות (STD)

## 18. STD-26
**קיים:**
```text
| `status="feasible"`, level `WARNING`, reasoned tradeoff, never `infeasible`. |
```
**מוצע:**
```text
| `status="feasible"`, level `WARNING`, exactly one code tradeoff per note, never `infeasible`. |
```
**נימוק:** הכרעה 2.3.

## 19. STD-43
**קיים:**
```text
Only the demoted notes have a code tradeoff. |
```
**מוצע:**
```text
In both cases every open `WARNING` has exactly one code tradeoff. |
```
**נימוק:** הכרעה 2.3.

## 20. STD-44 עד STD-52
**קיים, נשאר בלי שינוי:**
```text
... empty day. Second case: no `compliance` event after its last `veto`; the final `travel_agent` `approve` names every open `WARNING`. In both cases every open `WARNING` has exactly one code tradeoff. |
```
**מוצע, להוסיף מיד אחריו:**
```text
| **STD-44** | Unit (quality) | `s3_run1` with one overlapping activity; the same draft with an unknown id, an unreadable time, or over budget | 5 `OVERLAP` and the same 16 quality notes; hard violations only in the other three. |
| **STD-45** | Unit (compliance, quality) | Findings about an activity or a day | `dates` holds every relevant date; a repeat names all its days. |
| **STD-46** | Unit (`agent_inputs`) | The 21 findings of STD-44 | Grouped lines, `HARD_VETO` first, one line for the 5 `OVERLAP`, no finding lost. |
| **STD-47** | Unit (`agent_inputs`) | Every activity, weekday and traveler of `s1`-`s4` | Listed as open and eligible exactly when `compliance` accepts it; Saturday of `s2` is a bottleneck for the `"שקט"` traveler. |
| **STD-48** | Unit (`agent_inputs`) | `s2`, capped traveler, `ETH` | `middle_days_min_ils == 230`. |
| **STD-49** | Contract (`agent_inputs`) | Inputs of `budget` and `itinerary` for `s1`-`s4` | None of the hidden fields of `design.md` §4.1, and no `notes` or `story` text of the scenario. |
| **STD-50** | Unit (best draft) | Open findings with a matching, a vague and no model tradeoff; a wish the destination cannot satisfy | One code tradeoff per finding; the matching model tradeoff is replaced. |
| **STD-51** | Unit (`llm_client`) | Answer cut off by the token limit; thinking level per role | `ERR_LLM_OUTPUT_TRUNCATED` after one call; each role sends its own level and the `response_schema`. |
| **STD-52** | Hygiene (Stage 3 files) | `agent.md`, `prompts/`, `test_input.json` | Prompt text between fixed markers equals the prompt file, line endings normalised; the input equals what code builds, except the declared overlap of `compliance`. |
```
**נימוק:** כל ההכרעות. המספר 230 כבר חושב בוויכוח.

# ו. משימות ותוצרים

## 21. `tasks.md`, משימה חדשה T3.0c
**קיים, נשאר בלי שינוי:**
```text
...s`), `best_draft.py` (drop the semantic-note comment). Logging the alternatives in the main trace and the other integration tests (STD-18, 28, 41..43) belong to T4.1. Done when `pytest` is 100% green.
```
**מוצע, להוסיף מיד אחריו:**
```text
- [ ] **T3.0c — Sync Code to the Stage 3 Decisions (TDD, blocks T3.1):** [RED] STD-44..51 and the updated STD-26 (unit level) -> [GREEN] `tools/eligibility.py` (refactor), `tools/agent_inputs.py`, `models.py`, `quality_check.py`, `compliance_check.py`, `best_draft.py`, `config.py`, `llm_client.py`. No live call. Done when `pytest` is 100% green.
```
**נימוק:** כל זה קוד בלי LLM, ולכן נכון לבנות ולאשר אותו לפני הפרומפטים.

## 22. `tasks.md` T3.3
**קיים:**
```text
lessons learned) line in each agent's `agent.md`; remove `_example-agent/`.
```
**מוצע:**
```text
lessons learned) line in each agent's `agent.md`; remove `_example-agent/` last. Inputs: `budget` on `s3`, `itinerary` on `s2` with the logistics of `s2_run1`, `compliance` on `s3_run1` with one declared overlap. Pass criteria are fixed before the run (FR-13). STD-52.
```
**נימוק:** הכרעות 5 ו-6.

## 23. `requirements.md` FR-13
**קיים, נשאר בלי שינוי:**
```text
states openly that the agent is deterministic code and lists its rules instead of a prompt.
```
**מוצע, להוסיף מיד אחריו:**
```text
`test_input.json` holds the exact input the agent sees. Pass criteria, fixed before the run: `budget` has no violation and leaves each capped traveler the middle-day minimum; `itinerary` has no hard violation, empty middle day, `QUIET_NIGHTLIFE` or wish that could have been met, and at most one repeated activity (our choice); `compliance` returns 5 violations and 16 notes, identical on a rerun. At most 2 attempts per LLM agent; a failed attempt is kept and reported in "מה למדנו".
```
**נימוק:** הכרעה 5.

## 24. `roles.md`, הפלט של `budget`
**קיים:**
```text
יעד, תחבורה, לינה וחדרים, ופשרות לינה. בלי סכומים
```
**מוצע:**
```text
יעד, תחבורה, לינה וחדרים, והסבר קצר לבחירה. בלי סכומים
```
**נימוק:** הכרעה 4.1. זה קובץ הגשה של שלב 2, לא `specs/`.
