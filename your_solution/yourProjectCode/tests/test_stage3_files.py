"""The submitted Stage 3 files match the code (STD-52, FR-13). No live call."""

from __future__ import annotations

import json

import pytest

from src.agents import compliance_agent
from src.agents.base import load_prompt
from src.models import (
    ComplianceInput,
    ComplianceReport,
    ItineraryProposal,
    LogisticsProposal,
    PlanDraft,
)
from src.orchestrator.best_draft import REPEATS
from src.tools.agent_inputs import build_budget_input, build_itinerary_input
from src.tools.budget_calc import compute_budget
from src.tools.documents import build_documents
from src.tools.quality_check import review_draft
from tests.conftest import REPO_ROOT
from tests.helpers import S3_RUN1, day, eth_draft, stage1_overlap_draft, traveler_with_wish

STAGE3 = REPO_ROOT / "your_solution" / "stage3-agents"
S2_RUN1 = S3_RUN1.parents[1] / "s2_run1" / "trip_plan_s2.json"
AGENTS = ("budget", "itinerary", "compliance")
START, END = "<!-- prompt:start -->\n```text\n", "```\n<!-- prompt:end -->"
PENDING = "ימולא אחרי ההרצה החיה"


def _read(agent: str, name: str) -> str:
    # read_text turns CRLF into LF, so a Windows checkout compares equal.
    return (STAGE3 / agent / name).read_text(encoding="utf-8")


def _plan(path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _s2_logistics() -> LogisticsProposal:
    plan = _plan(S2_RUN1)
    keep = {k: plan[k] for k in ("destination", "traveler_ids", "transport", "lodging")}
    return LogisticsProposal(**keep, summary_he="s2_run1")


def _draft(world, logistics: LogisticsProposal, days=()) -> PlanDraft:
    return PlanDraft(
        **logistics.model_dump(exclude={"summary_he"}),
        days=list(days),
        documents=build_documents(world, logistics.destination, logistics.traveler_ids),
    )


# --- STD-52: prompts and inputs ---


@pytest.mark.parametrize("agent", ["budget", "itinerary"])
def test_std_52_agent_md_quotes_the_prompt_file_exactly(agent) -> None:
    text = _read(agent, "agent.md")
    assert text.count(START) == text.count(END) == 1
    assert text.split(START)[1].split(END)[0] == load_prompt(f"{agent}_propose")


def test_std_52_compliance_has_no_prompt_and_says_so() -> None:
    text = _read("compliance", "agent.md")
    assert "prompt:start" not in text
    assert "אין פרומפט" in text and "קוד" in text


@pytest.mark.parametrize("agent", AGENTS)
def test_agent_md_has_every_required_section(agent) -> None:
    headings = [line for line in _read(agent, "agent.md").splitlines() if line.startswith("## ")]
    for word in ("תפקיד", "קלט", "פלט", "כלים", "אסור", "וטו", "הוראות", "מה למדנו"):
        assert any(word in heading for heading in headings), word


def test_std_52_budget_input_is_what_code_builds(world, scenarios) -> None:
    expected = build_budget_input(world, scenarios["s3"])
    assert _read("budget", "test_input.json") == expected.model_dump_json(indent=2) + "\n"


def test_std_52_itinerary_input_is_what_code_builds(world, scenarios) -> None:
    expected = build_itinerary_input(world, scenarios["s2"], _s2_logistics())
    assert _read("itinerary", "test_input.json") == expected.model_dump_json(indent=2) + "\n"


def test_std_52_logistics_of_s2_run1_are_clean(world, scenarios) -> None:
    scenario, draft = scenarios["s2"], _draft(world, _s2_logistics())
    assert review_draft(world, scenario, draft).hard_violations == []
    money = compute_budget(world, scenario, draft)
    assert money.violations == []
    capped = [t.id for t in scenario.travelers if t.personal_budget_ils is not None]
    assert money.remaining_group_ils == 5100
    assert [money.remaining_per_traveler_ils[i] for i in capped] == [840]


def test_std_52_compliance_input_is_s3_run1_with_one_declared_change(scenarios) -> None:
    seen = ComplianceInput.model_validate_json(_read("compliance", "test_input.json"))
    assert seen == ComplianceInput(scenario=scenarios["s3"], draft=stage1_overlap_draft())

    original, ours = _plan(S3_RUN1), seen.draft.model_dump(mode="json")
    changed = []
    for before, after in zip(original["days"], ours["days"], strict=True):
        assert before["date"] == after["date"]
        for old, new in zip(before["items"], after["items"], strict=True):
            if old != new:
                changed.append((before["date"], old, new))
    [(date, old, new)] = changed
    assert {k for k in new if old[k] != new[k]} == {"start", "end"}
    for key in ("destination", "traveler_ids", "transport", "lodging"):
        assert ours[key] == original[key]
    declared = _read("compliance", "agent.md")
    for detail in (date, new["activity_id"], *(o[k] for o in (old, new) for k in ("start", "end"))):
        assert detail in declared


# --- FR-13: pass criteria, fixed before the live run ---


def _budget_problems(world, scenario, answer: LogisticsProposal) -> list[str]:
    draft = _draft(world, answer)
    problems = [v.code for v in review_draft(world, scenario, draft).hard_violations]
    seen = build_budget_input(world, scenario)
    minimum = {d.destination: d.middle_days_min_ils for d in seen.destinations}
    left = compute_budget(world, scenario, draft).remaining_per_traveler_ils
    for traveler_id, needed in minimum.get(answer.destination, {}).items():
        if needed is not None and (left.get(traveler_id) or 0) < needed:
            problems.append("MIDDLE_DAYS_MINIMUM")
    return problems


def _itinerary_problems(world, scenario, answer: ItineraryProposal) -> list[str]:
    report = review_draft(world, scenario, _draft(world, _s2_logistics(), answer.days))
    problems = [v.code for v in report.hard_violations]
    problems += [n.code for n in report.quality_notes if n.code in ("QUIET_NIGHTLIFE", "SOFT_WISH")]
    found = [*report.quality_notes, *report.soft_warnings]
    problems += [f.code for f in found if f.code == "EMPTY_DAY"]
    # Distinct activities, not findings: one activity repeated by five travelers is one.
    if len({f.offending_ids[1] for f in found if f.code in REPEATS}) > 1:
        problems.append("REPEATED_ACTIVITIES")
    return problems


def test_criteria_tell_a_good_budget_answer_from_a_bad_one(world, scenarios) -> None:
    scenario = scenarios["s3"]
    draft = eth_draft(scenario)
    keep = {k: getattr(draft, k) for k in ("destination", "traveler_ids", "transport", "lodging")}
    good = LogisticsProposal(**keep, summary_he="x")
    assert _budget_problems(world, scenario, good) == []

    lodging = [good.lodging[0].model_copy(update={"hotel_id": "H-ETH-3"})]
    assert "STEPS" in _budget_problems(world, scenario, good.model_copy(update={"lodging": lodging}))

    spent = compute_budget(world, scenario, _draft(world, good)).per_traveler
    tight = [
        t if t.personal_budget_ils is None
        else t.model_copy(update={"personal_budget_ils": spent[t.id] + 1})
        for t in scenario.travelers
    ]
    tight = scenario.model_copy(update={"travelers": tight})
    assert _budget_problems(world, tight, good) == ["MIDDLE_DAYS_MINIMUM"]


def test_criteria_reject_the_real_stage_1_schedule(world, scenarios) -> None:
    """s2_run1 is the failure Stage 1 documented: the criteria must catch it."""
    answer = ItineraryProposal(days=_plan(S2_RUN1)["days"], summary_he="x")
    assert _itinerary_problems(world, scenarios["s2"], answer)
    assert "EMPTY_DAY" in _itinerary_problems(
        world, scenarios["s2"], ItineraryProposal(days=[], summary_he="x")
    )


@pytest.mark.parametrize(
    ("again", "repeated", "expected"),
    [
        ((), set(), []),
        (("A-ETH-08",), {"A-ETH-08"}, []),  # one activity, a finding per traveler
        (("A-ETH-08", "A-ETH-04"), {"A-ETH-08", "A-ETH-04"}, ["REPEATED_ACTIVITIES"]),
    ],
)
def test_criteria_count_distinct_repeated_activities(
    world, scenarios, again, repeated, expected
) -> None:
    """The first case shows that the bar can be met under these logistics."""
    scenario = scenarios["s2"]
    everyone = [t.id for t in scenario.travelers]
    loud = [i for i in everyone if i != traveler_with_wish(scenario, "שקט").id]
    d = [f"2027-03-{n}" for n in range(11, 16)]
    days = [
        day(d[0]),
        day(
            d[1],
            ("A-ETH-08", "10:00", "12:00", everyone),
            *([("A-ETH-04", "17:00", "19:00", everyone)] if "A-ETH-04" in again else []),
        ),
        day(d[2], ("A-ETH-01", "10:00", "13:00", everyone)),
        day(
            d[3],
            *([("A-ETH-08", "10:00", "12:00", everyone)] if "A-ETH-08" in again else []),
            ("A-ETH-04", "17:00", "19:00", everyone),
            ("A-ETH-07", "20:30", "23:30", loud),
        ),
        day(d[4]),
    ]
    answer = ItineraryProposal(days=days, summary_he="x")
    notes = review_draft(world, scenario, _draft(world, _s2_logistics(), days)).quality_notes
    found = [n for n in notes if n.code in REPEATS]
    assert {n.offending_ids[1] for n in found} == repeated
    assert len(found) > len(repeated) or not repeated
    assert _itinerary_problems(world, scenario, answer) == expected


def test_fr_13_compliance_output_is_reproduced_by_the_code(world) -> None:
    seen = ComplianceInput.model_validate_json(_read("compliance", "test_input.json"))
    saved = ComplianceReport.model_validate_json(_read("compliance", "test_output.json"))
    assert saved == compliance_agent.review(world, seen)
    assert (len(saved.hard_violations), len(saved.quality_notes)) == (5, 16)


@pytest.mark.parametrize("agent", ["budget", "itinerary"])
def test_fr_13_live_output_meets_the_criteria(world, scenarios, agent) -> None:
    if not (STAGE3 / agent / "test_output.json").exists():
        assert PENDING in _read(agent, "agent.md")
        pytest.skip("the live run was not made yet")
    text = _read(agent, "test_output.json")
    if agent == "budget":
        answer = LogisticsProposal.model_validate_json(text)
        problems = _budget_problems(world, scenarios["s3"], answer)
    else:
        answer = ItineraryProposal.model_validate_json(text)
        problems = _itinerary_problems(world, scenarios["s2"], answer)
    assert problems == []
    assert PENDING not in _read(agent, "agent.md")
