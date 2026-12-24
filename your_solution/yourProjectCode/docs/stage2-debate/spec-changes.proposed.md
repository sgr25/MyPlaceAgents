# שינויי מפרט מוצעים

> **ארכיון דיון.** ההכרעות הוחלו במפרט, ובקוד עד סוף שלב 3. מה שנוגע לתזמור ייבנה בשלב 4. שאר המסמך נשמר כפי שנכתב, ולכן משפטי סטטוס בהמשך משקפים את זמן הכתיבה.

> **סטטוס:** שינויים 1 עד 23 אושרו והוחלו על המפרט ב-24.12.2026. הקוד והבדיקות עוד לא שונו, והסנכרון שלהם הוא משימה T3.0b.
> "קיים" הוא ציטוט מדויק מהקובץ. "מוצע" כתוב באנגלית, כמו המפרט. מספרי ההכרעות הם מ-`decisions.md`.

## סדר יישום
1. מפרט: שינויים 1 עד 23.
2. בדיקות שנכשלות (RED), ואז קוד (GREEN), לפי הסעיף "השפעה על קוד ובדיקות" בסוף.
3. העתקת `roles.proposed.md` ו-`team-diagram.proposed.md` לקבצים הרשמיים.

---

## א. סוכן התאימות בקוד בלבד (הכרעה 2)

### 1. `design.md` §1
**קיים:**
```text
combining scoped information visibility (Information Hiding), deterministic domain tools, and structured Pydantic LLM calls.
```
**מוצע:**
```text
combining scoped information visibility (Information Hiding) and deterministic domain tools. `budget` and `itinerary` make structured Pydantic LLM calls; `compliance` is code only.
```
**נימוק:** התיאור הקיים מייחס LLM לכל סוכן.

### 2. `design.md` §2, דיאגרמה
**קיים:**
```text
        BUD["budget Agent\nMode A: Logistics + Envelope (LLM)\nMode B: Cost Audit (code only)"]
```
```text
        CMP["compliance Agent\nRules Audit + Veto Routing"]
```
```text
    BUD --> PF
    BUD --> CALC
    CMP --> PF
    CMP --> COMP
```
```text
    CMP --> LLM
```
```text
    GUARD -->|0 Feasible Dest OR round == 3 Fail| ALT["AlternativeSubPipeline\n(Relax 1 Constraint -> Validate)"]
    ALT --> OUT
```
**מוצע:**
```text
        BUD["budget Agent\nLogistics Proposal (LLM)"]
```
```text
        CMP["compliance Agent\nRules, Budget and Quality Audit (code only, sole veto)"]
```
```text
    TA --> PF
    TA --> CALC
    CMP --> CALC
    CMP --> COMP
```
```text
    (delete the line)
```
```text
    TA -->|0 Feasible Dest OR round == 3 Fail| ALT["AlternativeSubPipeline\n(Relax 1 Constraint -> same agents -> Validate)"]
    ALT --> TA
```
**נימוק:** `travel_agent` מפעיל את `budget_calc.py`, ולכן כשל 1 באחריותו. פותר גם את הסתירה בין §2 ל-§3 בשאלה מי מריץ את preflight: רק `travel_agent`.

### 3. `SPEC.md` §2, חוזים
**קיים:**
```text
        "DUPLICATE_SAME_DAY", "EMPTY_DAY", "REPEAT_ACTIVITY", "QUIET_NIGHTLIFE", "SEMANTIC"
```
**מוצע:**
```text
        "DUPLICATE_SAME_DAY", "EMPTY_DAY", "REPEAT_ACTIVITY", "QUIET_NIGHTLIFE"
```

### 4. `SPEC.md` §6, הסרת `SEMANTIC` והצהרת המגבלה
**קיים:**
```text
`DUPLICATE_SAME_DAY`, `EMPTY_DAY`, `REPEAT_ACTIVITY`, `QUIET_NIGHTLIFE`, `SOFT_WISH`, `SEMANTIC`. |
```
```text
- `SEMANTIC`: `compliance` LLM finding, such as an explanation claiming a wish was met when it was not. Best-effort; runs only on a draft with no `HARD_VETO`.
```
```text
has the fewest `SOFT_WISH`, `QUIET_NIGHTLIFE`, `EMPTY_DAY` and `SEMANTIC` notes;
```
**מוצע:**
```text
`DUPLICATE_SAME_DAY`, `EMPTY_DAY`, `REPEAT_ACTIVITY`, `QUIET_NIGHTLIFE`, `SOFT_WISH`. |
```
```text
- **Known limit:** `compliance` is code only. It does not check whether free text (`tradeoffs`, summaries) is true. `roles.md` and `rules.md` say so.
```
```text
has the fewest `SOFT_WISH`, `QUIET_NIGHTLIFE` and `EMPTY_DAY` notes;
```

### 5. `SPEC.md` §5, בדיקות
**קיים:**
```text
| **STD-28** | Integration (Mock LLM) | Draft fails a code `HARD_VETO` | No semantic LLM call in that round. |
```
```text
a semantic note with fewer than 2 ids
```
**מוצע:**
```text
| **STD-28** | Integration (Mock LLM) | Any draft reviewed by `compliance` | No LLM call is made by `compliance`. |
```
```text
a note with fewer than 2 ids
```

### 6. `requirements.md`, FR-10, FR-16 והסעיף "Specified, Not Yet Implemented"
**קיים:**
```text
 The `compliance` semantic check is best-effort and can only produce `QUALITY_REVISE` or `WARNING`.
```
```text
(`MODEL_BUDGET`, `MODEL_ITINERARY`, `MODEL_COMPLIANCE`, `MODEL_TRAVEL_AGENT`)
```
```text
the agents and their prompts, the `compliance` semantic check, the orchestration loop
```
**מוצע:**
```text
 `compliance` is code only and makes no LLM call.
```
```text
(`MODEL_BUDGET`, `MODEL_ITINERARY`, `MODEL_TRAVEL_AGENT`)
```
```text
the agents and their prompts, the orchestration loop
```

### 7. `requirements.md`, FR-13
**קיים:**
```text
must include a short "מה למדנו" (lessons learned) line based on its isolated test run.
```
**מוצע:**
```text
must include a short "מה למדנו" (lessons learned) line based on its isolated test run. The prompt section of `compliance/agent.md` states openly that the agent is deterministic code and lists its rules instead of a prompt.
```
**נימוק:** `stage3-agents/README.md` מבקש פרומפט לכל סוכן. מצהירים על החריגה במקום להסתיר אותה.

---

## ב. פוסל אחד (הכרעה 3)

### 8. `SPEC.md` §2, הסרת `AuditDecision`
**קיים:**
```text
class AuditDecision(StrictModel):
    agent: Literal["budget", "compliance"]
    decision: Literal["approve", "revise", "veto"]  # any rejection is "veto"; severity tells hard from quality
    summary_he: str
    violations: list[ViolationDetail] = Field(default_factory=list)
```
**מוצע:**
```text
(delete the class; ComplianceReport already carries the merged findings)
```

### 9. `SPEC.md` §6, יומן
**קיים:**
```text
with a Hebrew summary that says whether a hard rule or quality was the cause.
```
**מוצע:**
```text
with a Hebrew summary that starts with the kind of cause: "חוק", "תקציב" or "איכות" (several if several apply). `compliance` is the only agent that logs `veto`.
```

### 10. `design.md` §6, ADR-002
**קיים:**
```text
Combined logistics + budget into `budget` (with distinct Mode A/Mode B contracts) instead of 5 agents
```
**מוצע:**
```text
Combined logistics + budget into `budget`, which only proposes; `compliance` is the sole veto owner, money included. 4 agents instead of 5
```

---

## ג. תיקונים מוסכמים (הכרעה 4)

### 11. `travel_agent` קורא ל-LLM רק ב-infeasible
**קיים, `design.md` §8:**
```text
word `question_for_human` to the organizer, explain the violated constraints, and summarize the tradeoffs in plain Hebrew (`TravelAgentNarrative`).
```
**קיים, `SPEC.md` §2:**
```text
    tradeoffs_summary_he: str
```
**קיים, `requirements.md` FR-21:**
```text
code writes `violated_constraints`, `question_for_human` and the tradeoff summary from templates.
```
**מוצע, לפי הסדר:**
```text
word `question_for_human` to the organizer and explain the violated constraints in plain Hebrew (`TravelAgentNarrative`). It runs only when the result is infeasible; a feasible plan makes no `travel_agent` LLM call.
```
```text
(delete the line)
```
```text
code writes `violated_constraints` and `question_for_human` from templates.
```

### 12. `SPEC.md` §6, הסבר לא מבטל `QUIET_NIGHTLIFE`
**קיים:**
```text
- `QUIET_NIGHTLIFE`: a `"שקט"` traveler in a nightlife activity, unless a tradeoff has that `traveler_id`, names the activity id inside `issue` / `decision` / `reason`, and gives a reason. `tradeoffs` keeps the official four fields; hotel and transport ids go in the text the same way.
```
**מוצע:**
```text
- `QUIET_NIGHTLIFE`: a `"שקט"` traveler in a nightlife activity. A tradeoff never exempts it. `tradeoffs` keeps the official four fields; activity, hotel and transport ids go inside the text.
```
**קיים, STD-25:**
```text
`"שקט"` traveler at nightlife, with and without a matching tradeoff | Nothing / `QUALITY_REVISE`. A tradeoff with no `traveler_id`, or one that names another id, does not exempt. |
```
**מוצע, STD-25:**
```text
`"שקט"` traveler at nightlife, with and without a matching tradeoff | `QUALITY_REVISE` in both cases. |
```

### 13. `SPEC.md` §6, יום ריק מחוסר כסף
**קיים:**
```text
- `EMPTY_DAY`: a traveler has nothing on a middle day and a suitable activity exists. Arrival and departure days are exempt.
```
**מוצע:**
```text
- `EMPTY_DAY`: a traveler has nothing on a middle day and a suitable activity exists. If the only thing missing is money (an activity would be suitable without the affordability condition), it is a `WARNING`, never silent. Arrival and departure days are exempt.
```
**קיים, הפסקה Round 3:**
```text
Code adds a tradeoff (`traveler_id`, the id in the text, what was left unresolved and why) where no model tradeoff covers it.
```
**מוצע, הפסקה Round 3:**
```text
The same happens when the attempts of an alternative run out. For these demoted notes only, `travel_agent` code adds a tradeoff (`traveler_id`, the id in the text, what was left unresolved and why) where no model tradeoff covers it. Any other `WARNING` gets no tradeoff.

**Open warnings are never silent:** the `summary` of a `compliance` `approve` lists every open `WARNING`, for example a middle day left empty for lack of money. When the returned draft was not approved by `compliance` (notes demoted after the last round, or a return to an earlier draft), `compliance` does not review it again and its last `veto` stands. Instead, the `summary` of the final `travel_agent` `approve` lists every open `WARNING` of that draft, demoted notes included, in addition to their tradeoffs. For an alternative, the final `escalate` lists them.
```
**קיים, STD-23:**
```text
| `QUALITY_REVISE`; arrival and departure days never. |
```
**מוצע, STD-23:**
```text
| `QUALITY_REVISE`; `WARNING` when only money rules out every activity; arrival and departure days never. |
```

### 14. `design.md` §7, הנחיה ל-`budget`
**קיים:**
```text
Mitigated via explicit prompt guidance in `budget_propose.txt` + deterministic visibility of `remaining_per_traveler` after logistics selection.
```
**מוצע:**
```text
Mitigated via explicit prompt guidance in `budget_propose.txt` to leave activity money for travelers with a personal cap, deterministic visibility of `remaining_per_traveler` after logistics selection, and a `WARNING` when a middle day stays empty for lack of money.
```

---

## ד. מידע וגבולות (הכרעה 5)

### 15. `design.md` §4.1, החלפת הסעיף
**קיים (כותרת וארבע השורות שאחריה):**
```text
### 4.1 Information Hiding Matrix (Authentic Conflict Generation)
```
```text
- **`compliance` (Rules Audit):** Code produces the full `ComplianceReport` and the Hebrew veto messages. The `compliance` LLM runs only on a draft with no `HARD_VETO`, checks meaning (for example a false claim in a tradeoff) and can only ask for revision or warn.
```
```text
- **`budget` (Mode B — Cost Audit):** Code only, no LLM call. Turns the deterministic `BudgetReport` into an `AuditDecision`; vetoes when group or personal caps are exceeded.
```
**מוצע (כל הסעיף):**
```text
### 4.1 Information Hiding Matrix
Rule: hide from an agent only what it does not need to satisfy the hard rules and quality rules of its own scope. Never hide a constraint in order to produce a veto (FR-10).
- **`budget` (Logistics Proposal, LLM):** Sees the feasible destinations with their minimum costs (`min_cost_ils`, and `min_cost_quiet_ils` with quiet hotels), dates, active travelers, `relaxes`, group and personal caps, `max_steps`, the `"שקט"` wish, code-computed fixed costs, `transport.json`, `hotels.json` and the destination rules without passport rules. Chooses the destination when several are feasible. Does NOT see activities, passports or diet.
- **`itinerary` (Schedule Proposal, LLM):** Sees the chosen destination, activity windows per traveler, active travelers, `relaxes`, remaining money (group and capped travelers), the destination's activities, day and hour rules, wishes, diet and `max_steps`. Does NOT see hotel or transport prices, passports, other destinations, or whether a hotel is quiet.
- **`compliance` (Audit, code only):** Reads the full draft, scenario and data. Returns a `ComplianceReport` and never changes the draft. Sole veto owner.
- **`travel_agent` (code):** Sees everything. Its LLM sees only the blockers and the validated alternatives.
- On revision an agent also gets its own previous proposal, the findings addressed to it and the cumulative rejection log.
```
**מגבלה ידועה:** בחירת היעד לא מתחשבת בהיצע הפעילויות, ועלולה להשתנות בין ריצות.

---

## ה. סבבים, חלופות ויומן (הכרעה 6)

### 16. `design.md` §3, תרשים הרצף
**קיים:**
```text
        TA->>CMP: Record compliance blockers (trace round=1)
        TA->>BUD: Record budget blockers (trace round=1)
        TA->>TA: AlternativeSubPipeline (stop at 2 valid alternatives)
        TA->>TA: Narrative (LLM, template on failure) & log action=escalate
```
```text
                TA->>BUD: Mode A - destination, transport, lodging
```
```text
            TA->>TA: Code checks (hard rules, budget, quality)
            alt no HARD_VETO
                TA->>CMP: Semantic check (LLM, best-effort)
                CMP-->>TA: approve | veto (quality)
                TA->>TA: Update best_hard_valid_plan
            end
```
**מוצע:**
```text
        TA->>TA: Log propose - why each destination is blocked (round=1)
        TA->>TA: AlternativeSubPipeline via budget, itinerary, compliance (logged, stop at 2 valid)
        TA->>TA: Narrative (LLM, template on failure) & log action=escalate (last event)
```
```text
                TA->>BUD: Propose/Revise destination, transport, lodging
```
```text
            TA->>CMP: Review the draft (code: hard rules, budget, quality)
            CMP-->>TA: approve | veto (kind of cause in the summary)
            TA->>TA: Update best_hard_valid_plan if no HARD_VETO
```

### 17. `design.md` §4.3, החלופות נרשמות ביומן
**קיים:**
```text
- Each selected candidate runs an isolated internal planning pass (max 2 internal attempts, isolated from the main `TraceRecorder` so the main trace never violates `round <= 3`).
```
**מוצע:**
```text
- Each selected candidate runs through `budget`, `itinerary` and `compliance` with at most 2 attempts, used for hard vetoes and quality notes alike. A second attempt that ends worse returns to the better draft; open quality notes become `WARNING` with tradeoffs.
- Every message is logged in the main trace. The summary starts with the alternative and what it relaxes, for example "חלופה 1, משחררת תקציב". `round` counts the revision rounds of that alternative and restarts at 1, so it never exceeds 2.
- When `budget` is relaxed, the `budget` agent receives the destination's minimum cost, overall and with a quiet hotel for travelers who asked for one. Code passes the alternative's cost, the excess over the budget and that minimum to the narrative LLM, then checks that all three numbers appear in `question_for_human` and appends the missing ones in a fixed sentence. There is no hard cap.
```
**נימוק:** לפי הנוסח הקיים, ביומן של s4 היה מופיע רק `travel_agent`, ו-`validate.py` פוסל יומן עם סוכן אחד.

### 18. `requirements.md`, FR-12
**קיים:**
```text
a revised proposal, or a return to an earlier draft, is `revise`.
```
**מוצע:**
```text
a revised proposal, or a return to an earlier draft, is `revise`. The first event is a `travel_agent` `propose` that names the destinations Pre-flight blocked and why; a blocked destination is not a `veto`, because no agent proposed it. Messages of the alternatives are logged too, and `escalate` is the last event of an infeasible run.
```

### 19. `SPEC.md`, חוזה ובדיקות
**קיים, §2:**
```text
    min_cost_ils: Optional[int] = None
```
**קיים, STD-18:**
```text
| Logs blockers + `escalate` with `round <= 3`, emits >= 2 fully validated alternatives. |
```
**מוצע, §2:**
```text
    min_cost_ils: Optional[int] = None
    min_cost_quiet_ils: Optional[int] = None  # same, with a quiet hotel for every "שקט" traveler; None if impossible
```
**מוצע, STD-18:**
```text
| First event: `travel_agent` `propose` with the blockers, no `veto` for them. `budget`, `itinerary` and `compliance` events of each alternative are logged with its prefix, `round` restarts at 1 and stays <= 2. Last event `escalate`. Emits >= 2 fully validated alternatives. |
```
**מוצע, בדיקות חדשות:**
```text
| **STD-40** | Unit (`preflight`) | `s4` with `relax={"budget"}` | `LON`: `min_cost_ils == 21305`, `min_cost_quiet_ils == 22185`. |
| **STD-41** | Integration (Mock LLM) | Alternative that relaxes `budget` | `question_for_human` carries the cost, the excess and the minimum, all computed by code, also when the LLM text omits them. |
| **STD-42** | Integration (Mock LLM) | A call fails 3 times with a transient error | `ERR_LLM_API_TRANSIENT`: the scenario stops with no further call and no output file; a rerun resumes it. If the failing call is the narrative, templates are used instead. |
| **STD-43** | Integration (Mock LLM) | Feasible plan with a middle day empty for lack of money; draft returned after Round 3 with open notes | First case: the `compliance` `approve` names the empty day. Second case: no `compliance` event after its last `veto`; the final `travel_agent` `approve` names every open `WARNING`. Only the demoted notes have a code tradeoff. |
```

### 20. `SPEC.md` §7, סדר ההוצאה
**קיים:**
```text
`budget` cost audit is code only. `compliance` calls the LLM only on a draft with no `HARD_VETO`.
```
**מוצע:**
```text
only `budget`, `itinerary` and the infeasible narrative call the LLM; `compliance` never does. With no revisions a feasible scenario takes 2 calls and an infeasible one 5.
```
**נימוק:** התקרה של 15 קריאות לתרחיש נשארת: 3 סבבים (6), שתי חלופות בשני ניסיונות (8) וניסוח (1).

---

## ו. נימוק קיום הסוכנים (הכרעה 7)

### 21. `tasks.md`, T2.3
**קיים:**
```text
(b) a direct mapping to a specific cited failure from Stage 1's `failure-log.md`.
```
**מוצע:**
```text
(b) either a specific cited failure from Stage 1's `failure-log.md` ("נצפה") or a design consideration labelled as such ("שיקול תכנוני").
```

---

## ז. סנכרון ומכסה (אחרי ביקורת חיצונית)

### 22. `tasks.md`, משימת סנכרון T3.0b
**קיים:**
```text
- [ ] **T3.1 — Base Agent & Prompts (`src/agents/base.py`, `prompts/*.txt`).**
```
```text
(STD-15..18, 27, 31)
```
**מוצע:**
```text
- [ ] **T3.0b — Sync Code to the Stage 2 Decisions (TDD, blocks T3.1):** [RED] update STD-23, STD-25, the `SEMANTIC` case in `test_harness_edges.py`, and add STD-40 -> [GREEN] `models.py` (remove `SEMANTIC`, `AuditDecision`, `tradeoffs_summary_he`; add `min_cost_quiet_ils`), `config.py` and `.env.example` (remove `MODEL_COMPLIANCE`), `quality_check.py` (no tradeoff exemption for `QUIET_NIGHTLIFE`; `EMPTY_DAY` as `WARNING` when only money is missing), `preflight.py` (`min_cost_quiet_ils`), `best_draft.py` (drop the semantic-note comment). Logging the alternatives in the main trace and the other integration tests (STD-18, 28, 41..43) belong to T4.1. Done when `pytest` is 100% green.
- [ ] **T3.1 — Base Agent & Prompts (`src/agents/base.py`, `prompts/*.txt`).**
```
```text
(STD-15..18, 27, 28, 31, 41..43)
```
**קיים, `requirements.md`:**
```text
the narrative fallback and the response schema.
```
**מוצע, `requirements.md`:**
```text
the narrative fallback and the response schema. The Stage 2 team decisions are in the spec but not yet in the code (T3.0b, T4.1).
```
**נימוק:** T3.0 כבר מסומנת כגמורה, ולכן בלי משימה נפרדת הפער בין המפרט לקוד היה נשכח.

### 23. `SPEC.md` §7, עצירה מהירה ותקציב קריאות
**קיים:**
```text
- **Limit reached:** return `best_hard_valid_plan` if there is one; otherwise write nothing and exit with the error.
```
**מוצע:**
```text
- **Limit reached:** return `best_hard_valid_plan` if there is one; otherwise write nothing and exit with the error.
- **Transient failure (fail-fast):** when a call still fails after its 2 retries (`ERR_LLM_API_TRANSIENT`), the orchestrator stops the scenario at once, makes no further call and writes no output for it, so a later run resumes it. Finished scenarios and cached responses are kept. Exception: if the failing call is the infeasible narrative, which is the last call, templates are used (FR-21).
- **Call budget:** at least 16 successful calls until the end of Stage 4: 11 for the four scenarios with no revisions (2 + 2 + 2 + 5), 2 for the isolated Stage 3 tests and 3 smoke calls (one per LLM schema: logistics, itinerary, narrative).
```
**נימוק:** בלי הכלל, תרחיש אחד בזמן עומס יכול לשלוח עד 8 בקשות חוזרות.

---

## השפעה על קוד ובדיקות

| קובץ | מה משתנה | שינויים |
|---|---|---|
| `src/models.py` | הסרת `SEMANTIC`, `AuditDecision` ו-`tradeoffs_summary_he`. הוספת `min_cost_quiet_ils` | 3, 8, 11, 19 |
| `src/config.py`, `.env.example` | הסרת `MODEL_COMPLIANCE` | 6 |
| `src/tools/quality_check.py` | `QUIET_NIGHTLIFE` בלי פטור. `EMPTY_DAY` כ-`WARNING` כשחסר רק כסף | 12, 13 |
| `src/tools/preflight.py` | חישוב `min_cost_quiet_ils` | 19 |
| `src/orchestrator/best_draft.py` | עדכון הערה בלבד. `SEMANTIC` לא מופיע שם | 4 |
| `tests/test_quality.py` | STD-23 ו-STD-25 | 12, 13 |
| `tests/test_harness_edges.py` | `SEMANTIC` מוחלף בקוד אחר | 3 |
| `tests/test_preflight.py` | STD-40 | 19 |
| עתידי: T3.1, T3.2, T4.1 | אין פרומפט ל-`compliance`. יומן, חלופות, אזהרות ועצירה מהירה לפי הנוסח החדש | 1, 2, 7, 13, 15 עד 20, 23 |

`mentions` ב-`quality_check.py` נשארת, כי `best_draft.py` משתמש בה.

**לא משתנה:** מזהי הסוכנים, 3 הסבבים, 15 הקריאות, ה-cache וה-resume, `alternatives.py` (בחירת החלופות) וניתוב חריגות התקציב.
