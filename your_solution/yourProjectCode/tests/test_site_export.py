"""STD-65: the export behind the control room site (SPEC §8)."""

from __future__ import annotations

import importlib
import json
import os
import re
import shutil
import subprocess
import socket
import sys
from collections import Counter
from datetime import date
from pathlib import Path

import pytest

from src.models import PlanDraft
from src.orchestrator.trace import AGENT_HE
from src.tools.budget_calc import compute_budget
from tests.conftest import REPO_ROOT, draft_from_plan

PROJECT = REPO_ROOT / "your_solution" / "yourProjectCode"
OUTPUTS = REPO_ROOT / "your_solution" / "outputs"
STAGE1 = REPO_ROOT / "your_solution" / "stage1-single-agent"
TRAVEL_AGENT_MD = REPO_ROOT / "your_solution" / "stage4-travel-agent" / "travel-agent.md"
SITE_DATA = PROJECT / "web" / "data" / "site_data.json"
SCENARIO_IDS = ("s1", "s2", "s3", "s4")


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def submitted_plans(scenario_id: str) -> list[dict]:
    output = read_json(OUTPUTS / f"trip_plan_{scenario_id}.json")
    return output["alternatives"] if output["status"] == "infeasible" else [output]


@pytest.fixture(scope="module")
def site() -> dict:
    return importlib.import_module("scripts.export_site_data").build_site_data()


@pytest.fixture(scope="module")
def by_id(site) -> dict[str, dict]:
    return {scenario["id"]: scenario for scenario in site["scenarios"]}


# --- structure ---


def test_top_level_and_the_opening_scenario(site) -> None:
    assert set(site) == {"meta", "images", "agents", "catalog", "scenarios"}
    assert [s["id"] for s in site["scenarios"]] == list(SCENARIO_IDS)
    assert site["meta"]["default_scenario_id"] == "s2"
    assert site["meta"]["model"] == "gemini-3.8-flash"
    assert "Place IL" in site["meta"]["copyright"]
    assert {a["id"]: a["kind"] for a in site["agents"]} == {
        "travel_agent": "code_llm_narrative",
        "budget": "llm_code",
        "itinerary": "llm_code",
        "compliance": "code",
    }
    assert all(a["name_he"] and a["role_he"] for a in site["agents"])


def test_scenarios_match_their_source(by_id, scenarios) -> None:
    for sid, scenario in scenarios.items():
        shown, output = by_id[sid], read_json(OUTPUTS / f"trip_plan_{sid}.json")
        assert shown["status"] == output["status"]
        assert shown["group_budget_ils"] == scenario.group_budget_ils
        assert shown["dates"] == {
            "start": scenario.trip.start_date, "end": scenario.trip.end_date,
        }
        assert [t["id"] for t in shown["travelers"]] == [t.id for t in scenario.travelers]
        assert shown["question_for_human"] == output.get("question_for_human")
        assert shown["violated_constraints"] == output.get("violated_constraints", [])
    assert [s for s in SCENARIO_IDS if by_id[s]["has_veto"]] == ["s2", "s4"]


# --- plans and money ---


def test_every_plan_is_the_submitted_one(by_id) -> None:
    keys = ("destination", "traveler_ids", "transport", "lodging", "days", "documents", "tradeoffs")
    assert [len(by_id[s]["plans"]) for s in SCENARIO_IDS] == [1, 1, 1, 3]
    for sid in SCENARIO_IDS:
        for shown, plan in zip(by_id[sid]["plans"], submitted_plans(sid), strict=True):
            assert {k: shown[k] for k in keys} == {k: plan[k] for k in keys}
            assert shown["relaxes"] == plan.get("relaxes", [])
            assert len(shown["relaxes_he"]) == len(shown["relaxes"])


def test_money_equals_the_calculator_and_the_outputs(by_id, world, scenarios) -> None:
    for sid, scenario in scenarios.items():
        for shown, plan in zip(by_id[sid]["plans"], submitted_plans(sid), strict=True):
            money = compute_budget(
                world, scenario, draft_from_plan(plan), set(plan.get("relaxes", []))
            )
            assert shown["budget"]["total"] == money.total == plan["budget"]["total"]
            assert shown["budget"]["by_category"] == money.by_category
            assert shown["budget"]["remaining_group_ils"] == money.remaining_group_ils
            assert shown["budget"]["per_traveler"] == [
                {
                    "traveler_id": t.id,
                    "cost_ils": money.per_traveler[t.id],
                    "cap_ils": t.personal_budget_ils,
                    "remaining_ils": money.remaining_per_traveler_ils[t.id],
                }
                for t in scenario.travelers
                if t.id in plan["traveler_ids"]
            ]


def test_london_alternative_shows_both_excesses(by_id) -> None:
    [london] = [p for p in by_id["s4"]["plans"] if p["relaxes"] == ["budget"]]
    assert london["destination"] == "LON"
    assert london["budget"]["remaining_group_ils"] == -8110
    people = {p["traveler_id"]: p for p in london["budget"]["per_traveler"]}
    assert (people["ran"]["cap_ils"], people["ran"]["remaining_ils"]) == (4500, -340)
    others = [p for tid, p in people.items() if tid != "ran"]
    assert len(others) == 4
    assert all(p["cap_ils"] is None and p["remaining_ils"] is None for p in others)


def test_free_time_of_s2(site, by_id) -> None:
    [plan] = by_id["s2"]["plans"]
    assert [(f["date"], f["start"], f["end"]) for f in plan["free_time"]] == [
        ("2027-03-11", "14:30", None),
        ("2027-03-12", "13:30", None),
        ("2027-03-13", "13:00", "20:30"),
        ("2027-03-14", "13:00", "17:00"),
        ("2027-03-14", "19:00", None),
        ("2027-03-15", "13:30", "16:00"),
    ]
    assert "לא תומחרו" in site["meta"]["free_time_note_he"]


def test_free_time_never_overlaps_an_activity(by_id) -> None:
    for sid in SCENARIO_IDS:
        for plan in by_id[sid]["plans"]:
            items = {day["date"]: day["items"] for day in plan["days"]}
            for free in plan["free_time"]:
                end = free["end"] or "24:00"
                assert free["start"] < end
                assert any(item["end"] == free["start"] for item in items[free["date"]])
                assert not any(
                    item["start"] < end and free["start"] < item["end"]
                    for item in items[free["date"]]
                )


def test_blocked_destinations_carry_their_numbers(by_id) -> None:
    blocked = {
        s: {b["destination"]: b["reasons_he"] for b in by_id[s]["blocked_destinations"]}
        for s in SCENARIO_IDS
    }
    assert {s: list(b) for s, b in blocked.items()} == {
        "s1": ["ATH"], "s2": ["ATH", "LON"], "s3": ["ATH"], "s4": ["ETH", "ATH", "LON"],
    }
    assert "20.5.2027" in blocked["s4"]["ATH"][0] and "11.6.2027" in blocked["s4"]["ATH"][0]
    assert all(n in blocked["s4"]["LON"][0] for n in ("21,305", "17,000", "4,305"))
    assert len(blocked["s2"]["LON"]) == 2
    output = read_json(OUTPUTS / "trip_plan_s4.json")
    for reasons in blocked["s4"].values():
        assert any(reasons[0] in line for line in output["violated_constraints"])


def test_catalog_holds_exactly_what_the_plans_use(site, world) -> None:
    plans = [p for s in SCENARIO_IDS for p in submitted_plans(s)]
    used = {
        "destinations": {p["destination"] for p in plans},
        "transport": {b["transport_id"] for p in plans for b in p["transport"]},
        "hotels": {b["hotel_id"] for p in plans for b in p["lodging"]},
        "activities": {i["activity_id"] for p in plans for d in p["days"] for i in d["items"]},
        "documents": {b["doc_id"] for p in plans for b in p["documents"]},
    }
    named = {
        change["activity_id"]
        for scenario in site["scenarios"]
        for plan in scenario["plans"]
        for revision in plan["revisions"]
        for change in revision["changes"]
    }
    assert named - used["activities"] == {"A-ATH-01", "A-ATH-10"}  # only in a rejected draft
    used["activities"] |= named
    assert {kind: set(rows) for kind, rows in site["catalog"].items()} == used
    sources = {
        "destinations": world.rules["destinations"],
        "transport": world.transport_by_id,
        "hotels": world.hotels_by_id,
        "activities": world.activities_by_id,
        "documents": world.rules["documents"],
    }
    for kind, rows in site["catalog"].items():
        for item_id, row in rows.items():
            assert row["name"]
            assert row == {key: sources[kind][item_id][key] for key in row}


# --- absences ---


def exporter():
    return importlib.import_module("scripts.export_site_data")


def absences(world, scenario, plan: dict, relax: set[str] | None = None) -> dict:
    """{(date, activity, traveler): (kind, text) or None}"""
    relax = set(plan.get("relaxes", [])) if relax is None else relax
    found = exporter().export_absences(world, scenario, draft_from_plan(plan), relax)
    return {
        (a["date"], a["activity_id"], a["traveler_id"]): a["reason"]
        and (a["reason"]["kind"], a["reason"]["text_he"])
        for a in found
    }


def rich(scenario, group: int = 1_000_000):
    """The same scenario with no personal cap, and with this group budget."""
    free = [t.model_copy(update={"personal_budget_ils": None}) for t in scenario.travelers]
    return scenario.model_copy(update={"group_budget_ils": group, "travelers": free})


def test_every_absence_of_a_submitted_plan_has_one_entry_and_a_reason(by_id, scenarios) -> None:
    kinds: Counter = Counter()
    for sid in SCENARIO_IDS:
        for shown, plan in zip(by_id[sid]["plans"], submitted_plans(sid), strict=True):
            expected = [
                (day["date"], item["activity_id"], item["start"], t.id)
                for day in plan["days"]
                for item in day["items"]
                for t in scenarios[sid].travelers
                if t.id in plan["traveler_ids"] and t.id not in item["traveler_ids"]
            ]
            assert [
                (a["date"], a["activity_id"], a["start"], a["traveler_id"])
                for a in shown["absences"]
            ] == expected
            assert all(a["reason"] and a["reason"]["text_he"] for a in shown["absences"])
            found = Counter(a["reason"]["kind"] for a in shown["absences"])
            assert not ("budget" in plan.get("relaxes", []) and found["budget"])
            kinds += found
    assert sum(kinds.values()) == 42
    assert kinds == {
        "steps": 9, "diet": 5, "quiet": 9, "parallel": 12, "budget": 2, "other_day": 5,
    }


@pytest.mark.parametrize(
    ("sid", "number", "key", "reason"),
    [
        ("s2", 0, ("2027-03-12", "A-ETH-03", "dana"), ("steps", "40 מדרגות, המגבלה 10")),
        ("s2", 0, ("2027-03-15", "A-ETH-05", "itai"), ("diet", "אין אפשרות צמחונית")),
        ("s2", 0, ("2027-03-13", "A-ETH-07", "noa"), ("quiet", "חיי לילה — ביקש/ה שקט")),
        (
            "s3", 0, ("2027-03-24", "A-ETH-06", "ran"),
            ("parallel", 'באותו זמן: מסעדת דגים "הנמל"'),
        ),
        (
            "s2", 0, ("2027-03-13", "A-ETH-07", "ran"),
            ("budget", 'הצטרפות הייתה חורגת מהתקרה האישית ב-50 ש"ח'),
        ),
        (
            "s2", 0, ("2027-03-14", "A-ETH-08", "ran"),
            ("budget", 'הצטרפות הייתה חורגת מהתקרה האישית ב-120 ש"ח'),
        ),
        (
            "s4", 2, ("2027-03-09", "A-ATH-09", "noa"),
            ("other_day", "משתתפ/ת בפעילות הזאת ב-11.3"),
        ),
        # Two reasons at once: the first of the list wins.
        ("s3", 0, ("2027-03-25", "A-ETH-03", "dana"), ("steps", "40 מדרגות, המגבלה 10")),
        ("s3", 0, ("2027-03-24", "A-ETH-05", "itai"), ("diet", "אין אפשרות צמחונית")),
    ],
)
def test_reason_of_an_absence(world, scenarios, sid, number, key, reason) -> None:
    assert absences(world, scenarios[sid], submitted_plans(sid)[number])[key] == reason


def test_group_budget_is_a_reason_when_there_is_no_personal_cap(world, scenarios) -> None:
    [plan] = submitted_plans("s2")
    scenario = rich(scenarios["s2"], group=plan["budget"]["total"] + 30)
    found = absences(world, scenario, plan)[("2027-03-13", "A-ETH-07", "ran")]
    assert found == ("budget", 'הצטרפות הייתה חורגת מתקציב הקבוצה ב-60 ש"ח')


def test_a_relaxed_budget_is_never_a_reason(world, scenarios) -> None:
    key = ("2027-03-13", "A-ETH-07", "ran")
    [plan] = submitted_plans("s2")
    assert absences(world, scenarios["s2"], plan)[key][0] == "budget"
    assert absences(world, scenarios["s2"], plan, {"budget"})[key] is None
    # The next reason in the list still applies.
    athens, key = submitted_plans("s4")[2], ("2027-03-09", "A-ATH-09", "noa")
    tight = rich(scenarios["s4"], group=athens["budget"]["total"])
    assert absences(world, tight, athens)[key][0] == "budget"
    assert absences(world, tight, athens, {"passport", "budget"})[key][0] == "other_day"


def test_an_absence_that_nothing_explains_has_no_reason(world, scenarios) -> None:
    [plan] = submitted_plans("s2")
    found = absences(world, rich(scenarios["s2"]), plan)
    assert found[("2027-03-13", "A-ETH-07", "ran")] is None
    assert found[("2027-03-13", "A-ETH-07", "noa")][0] == "quiet"


def test_whoever_stays_home_is_not_absent(world, scenarios) -> None:
    [plan] = submitted_plans("s2")
    without = {**plan, "traveler_ids": [t for t in plan["traveler_ids"] if t != "ran"]}
    assert "ran" not in {who for _, _, who in absences(world, scenarios["s2"], without)}


# --- revisions ---


def revisions_of(by_id) -> list[tuple[str, int, dict]]:
    return [
        (sid, number, revision)
        for sid in SCENARIO_IDS
        for number, plan in enumerate(by_id[sid]["plans"], 1)
        for revision in plan["revisions"]
    ]


def test_every_veto_has_its_revision(by_id) -> None:
    found = revisions_of(by_id)
    assert [
        (
            sid, number, r["veto_step"], r["round_before"], r["round_after"],
            r["before"]["total"], r["after"]["total"], r["logistics_changed"],
        )
        for sid, number, r in found
    ] == [
        ("s2", 1, 4, 1, 2, 17285, 17035, False),
        ("s4", 1, 4, 1, 2, 17705, 16305, False),
        ("s4", 3, 13, 1, 2, 17640, 16640, False),
    ]
    for sid, number, revision in found:
        trace = read_json(OUTPUTS / f"trace_{sid}.json")
        event = trace[revision["veto_step"] - 1]
        assert (event["action"], event["round"]) == ("veto", revision["round_before"])
        assert revision["reasons"]
        assert all(r["text_he"] in event["summary"] for r in revision["reasons"])
        assert {r["severity"] for r in revision["reasons"]} == {"HARD_VETO"}
        budget = by_id[sid]["plans"][number - 1]["budget"]
        assert revision["after"] == {key: budget[key] for key in revision["after"]}
    vetoes = sum(
        e["action"] == "veto" for s in SCENARIO_IDS for e in read_json(OUTPUTS / f"trace_{s}.json")
    )
    assert vetoes == len(found)


def test_revision_of_s2_shows_who_left_and_what_it_saved(by_id) -> None:
    [(_, _, revision)] = [r for r in revisions_of(by_id) if r[0] == "s2"]
    assert [r["code"] for r in revision["reasons"]] == ["BUDGET_PERSONAL"]
    assert [r["traveler_ids"] for r in revision["reasons"]] == [["ran"]]
    left = [
        next(p for p in revision[side]["per_traveler"] if p["traveler_id"] == "ran")
        for side in ("before", "after")
    ]
    assert [(p["cost_ils"], p["remaining_ils"]) for p in left] == [(3410, -210), (3160, 40)]
    assert [
        (c["kind"], c["date"], c["activity_id"], c["left"], c["joined"])
        for c in revision["changes"]
    ] == [
        ("changed", "2027-03-13", "A-ETH-07", ["ran"], []),
        ("changed", "2027-03-14", "A-ETH-08", ["ran"], []),
    ]


def test_the_changes_turn_the_rejected_schedule_into_the_submitted_one(
    by_id, world, scenarios
) -> None:
    def rows(days: list[dict]) -> Counter:
        return Counter(
            (d["date"], i["activity_id"], i["start"], i["end"], tuple(i["traveler_ids"]))
            for d in days
            for i in d["items"]
        )

    def side(revision: dict, name: str) -> Counter:
        return Counter(
            (c["date"], c["activity_id"], c[name]["start"], c[name]["end"],
             tuple(c[name]["traveler_ids"]))
            for c in revision["changes"]
            if c[name]
        )

    for sid, number, revision in revisions_of(by_id):
        output, trace = (
            read_json(OUTPUTS / f"{kind}_{sid}.json") for kind in ("trip_plan", "trace")
        )
        plan = by_id[sid]["plans"][number - 1]
        label = ", ".join(plan["relaxes_he"]) or None
        drafts = exporter().replay(world, scenarios[sid], output, trace)
        before, after = (rows(d["draft"]["days"]) for d in drafts if d["candidate"] == label)
        assert after == rows(plan["days"])
        assert before - side(revision, "before") + side(revision, "after") == after


def _schedule(*items: tuple) -> PlanDraft:
    """(date, activity, start, end, travelers)"""
    days: dict[str, list] = {}
    for day, activity, start, end, who in items:
        item = {"activity_id": activity, "start": start, "end": end, "traveler_ids": list(who)}
        days.setdefault(day, []).append(item)
    [plan] = submitted_plans("s2")
    listed = [{"date": day, "items": found} for day, found in days.items()]
    return draft_from_plan({**plan, "days": listed})


def test_kinds_and_order_of_changes() -> None:
    before = _schedule(
        ("d2", "R2", "09:00", "10:00", "ab"),
        ("d1", "MOVED", "12:00", "13:00", "ab"),
        ("d1", "R1", "12:00", "13:00", "ab"),
        ("d1", "SAME", "08:00", "09:00", "ab"),
        ("d1", "TWICE", "15:00", "16:00", "a"),
        ("d1", "TWICE", "18:00", "19:00", "a"),
    )
    after = _schedule(
        ("d1", "SAME", "08:00", "09:00", "ba"),  # the order of the travelers is not a change
        ("d1", "MOVED", "10:00", "11:00", "bc"),
        ("d1", "B", "12:00", "13:00", "ab"),
        ("d1", "A", "12:00", "13:00", "ab"),
        ("d1", "EARLY", "11:00", "11:30", "ab"),
        ("d1", "TWICE", "15:00", "16:00", "a"),
    )
    found = exporter().export_changes(before, after)
    assert [(c["kind"], c["date"], c["activity_id"], c["left"], c["joined"]) for c in found] == [
        ("added", "d1", "EARLY", [], []),
        ("removed", "d1", "R1", [], []),
        ("changed", "d1", "MOVED", ["a"], ["c"]),  # sorted by its earlier start, 12:00
        ("added", "d1", "A", [], []),
        ("added", "d1", "B", [], []),
        ("removed", "d1", "TWICE", [], []),
        ("removed", "d2", "R2", [], []),
    ]
    assert found[0]["before"] is None and found[1]["after"] is None
    assert found[5]["before"] == {"start": "18:00", "end": "19:00", "traveler_ids": ["a"]}


def test_replay_sends_nothing_and_writes_nothing(world, scenarios, monkeypatch) -> None:
    def files() -> dict:
        folders = (PROJECT / "demo_cache", PROJECT / ".runs", PROJECT / "web", OUTPUTS)
        return {
            path: (path.stat().st_mtime_ns, path.stat().st_size)
            for folder in folders
            for path in folder.rglob("*")
            if path.is_file()
        }

    def refuse(*args, **kwargs):
        raise AssertionError("a replay opened a connection")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    before = files()
    for sid in SCENARIO_IDS:
        output, trace = (
            read_json(OUTPUTS / f"{kind}_{sid}.json") for kind in ("trip_plan", "trace")
        )
        assert exporter().replay(world, scenarios[sid], output, trace)
    assert files() == before


@pytest.mark.parametrize("kind", ["plan", "trace"])
def test_a_replay_that_differs_from_the_outputs_stops(world, scenarios, kind) -> None:
    output, trace = (read_json(OUTPUTS / f"{name}_s2.json") for name in ("trip_plan", "trace"))
    if kind == "plan":
        output["days"][0]["items"][0]["start"] = "09:31"
    else:
        trace[-1]["summary"] += "."
    module = exporter()
    with pytest.raises(module.ExportError, match=f"s2.*{kind}.*outputs"):
        module.replay(world, scenarios["s2"], output, trace)


# --- trace ---


def test_trace_steps_lose_nothing(by_id) -> None:
    for sid in SCENARIO_IDS:
        trace = read_json(OUTPUTS / f"trace_{sid}.json")
        for shown, event in zip(by_id[sid]["trace_steps"], trace, strict=True):
            assert {k: shown[k] for k in ("step", "agent", "action", "round")} == {
                k: event[k] for k in ("step", "agent", "action", "round")
            }
            assert "".join(s["text"] for s in shown["segments"]) == event["summary"]


def test_segments_tell_code_from_model(by_id) -> None:
    for sid in SCENARIO_IDS:
        for step in by_id[sid]["trace_steps"]:
            kinds = [s["kind"] for s in step["segments"]]
            if step["agent"] in ("budget", "itinerary"):
                assert kinds == ["code", "model"]
                assert step["segments"][0]["text"].endswith("נימוק המודל:")
            elif step["action"] == "escalate":
                assert kinds == ["code", "mixed"]
                assert step["segments"][0]["text"].endswith("שאלה למארגנ/ת:")
            else:
                assert kinds == ["code"]


def test_phases(by_id) -> None:
    for sid in ("s1", "s2", "s3"):
        assert {s["phase"]["kind"] for s in by_id[sid]["trace_steps"]} == {"planning"}
    phases = [s["phase"] for s in by_id["s4"]["trace_steps"]]
    assert [(p["kind"], p["number"]) for p in phases] == (
        [("opening", None)]
        + [("alternative", 1)] * 6
        + [("alternative", 2)] * 3
        + [("alternative", 3)] * 6
        + [("closing", None)]
    )
    assert phases[1]["label_he"] == 'חלופה 1, משחררת יעד בחו"ל'
    assert all(p["label_he"] for p in phases)


def test_target_agents_only_on_a_return(by_id) -> None:
    for sid in SCENARIO_IDS:
        for step in by_id[sid]["trace_steps"]:
            back = step["agent"] == "travel_agent" and step["action"] == "revise"
            assert step["target_agents"] == (["itinerary"] if back else [])
    assert set(AGENT_HE) == {"budget", "itinerary"}


# --- texts taken from the documents ---


def _plain(markdown: str) -> str:
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", markdown)
    return text.replace("**", "").replace("`", "")


def test_known_gaps_equal_their_source(by_id) -> None:
    source = _plain(TRAVEL_AGENT_MD.read_text(encoding="utf-8"))
    gaps = {s: by_id[s]["known_gaps"] for s in SCENARIO_IDS}
    assert {s: [g["step"] for g in found] for s, found in gaps.items()} == {
        "s1": [None] * 2,
        "s2": [2, 3, 3] + [None] * 2,
        "s3": [2] + [None] * 2,
        "s4": [3, 8, 9, 12] + [None] * 4,
    }
    for found in gaps.values():
        for gap in found:
            assert gap["kind"] == ("plan" if gap["step"] is None else "trace")
            lines = gap["text_he"].split("\n")
            if gap["kind"] == "trace":
                assert [line.split(": ", 1)[0] for line in lines] == ["מה כתוב", "מה נכון"]
                lines = [line.split(": ", 1)[1] for line in lines]
            assert all(line and line in source for line in lines)
            assert not re.search(r"\*\*|`|\]\(", gap["text_he"])


def test_the_jeep_gap_reaches_each_scenario_with_its_own_part(by_id) -> None:
    def jeep(sid: str) -> str:
        [text] = [g["text_he"] for g in by_id[sid]["known_gaps"] if "A-ETH-02" in g["text_he"]]
        return text

    missed, wrong_hour = "מפספסת את היציאה", "השעה שגויה"
    assert missed in jeep("s2") and wrong_hour not in jeep("s2")
    for sid in ("s1", "s3", "s4"):
        assert wrong_hour in jeep(sid) and missed not in jeep(sid)
    assert all("למה זה קרה" in jeep(sid) for sid in SCENARIO_IDS)


def test_stage1_comparison(by_id) -> None:
    found = {
        s: [
            (c["run"], c["stage1_value"], c["team_value"], c["result"])
            for c in by_id[s]["stage1_comparison"]
        ]
        for s in SCENARIO_IDS
    }
    assert found == {
        "s1": [],
        "s2": [("s2_run2", 150, 0, "solved"), ("s2_run1", 1, 0, "solved")],
        "s3": [("s3_run1", 55, 6, "reduced"), ("s3_run1", 4, 0, "solved")],
        "s4": [],
    }
    log = (STAGE1 / "failure-log.md").read_text(encoding="utf-8")
    plain = _plain(log)
    entries = [c for s in SCENARIO_IDS for c in by_id[s]["stage1_comparison"]]
    assert sum(len(c["quotes"]) for c in entries) == log.count("<!-- quote:") == 7
    for entry in entries:
        raw = (STAGE1 / "runs" / entry["run"] / "raw.txt").read_text(encoding="utf-8")
        assert all(quote in log and quote in raw for quote in entry["quotes"])
        assert entry["title_he"] in plain and entry["what_happened_he"] in plain
        assert entry["measure_he"]


@pytest.mark.parametrize(
    ("team", "result"), [(0, "solved"), (3, "reduced"), (5, "not_solved"), (9, "not_solved")]
)
def test_result_of_a_comparison(team: int, result: str) -> None:
    module = importlib.import_module("scripts.export_site_data")
    assert module.comparison_result(5, team) == result


def test_a_middle_day_missing_from_the_plan_is_empty(scenarios) -> None:
    module = importlib.import_module("scripts.export_site_data")
    plan = submitted_plans("s2")[0]
    draft = draft_from_plan({**plan, "days": plan["days"][:1]})
    assert isinstance(draft, PlanDraft)
    trip = scenarios["s2"].trip
    middle = (date.fromisoformat(trip.end_date) - date.fromisoformat(trip.start_date)).days - 1
    assert module.empty_middle_days(scenarios["s2"], draft) == middle


# --- the committed file ---


def test_committed_file_is_a_fresh_export(site) -> None:
    assert read_json(SITE_DATA) == site


def test_committed_file_leaks_nothing() -> None:
    text = SITE_DATA.read_text(encoding="utf-8")
    patterns = {
        "windows path": r"(?<![A-Za-z])[A-Za-z]:[\\/]",
        "home path": r"(?i)[\\/](?:users|home)[\\/]",
        "file url": r"file:",
        "email": r"[\w.+-]+@[\w-]+\.\w+",
        "google key": r"AIza[0-9A-Za-z_\-]{20,}",
        "openai key": r"sk-[A-Za-z0-9]{20,}",
        "key name": r"API_KEY",
    }
    assert [name for name, pattern in patterns.items() if re.search(pattern, text)] == []


# --- images ---

IMAGE_FIELDS = {
    "file", "alt_he", "author", "license", "license_url", "source_url", "changes_he",
}
IMAGE_LIMIT = 250_000
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 "


def test_images_are_the_hero_and_every_destination(site) -> None:
    images = site["images"]
    shown = {plan["destination"] for s in site["scenarios"] for plan in s["plans"]}
    assert shown == {"ETH", "ATH", "LON"}
    assert set(images) == {"hero"} | shown
    assert images == read_json(PROJECT / "web" / "images" / "credits.json")
    for name, image in images.items():
        assert set(image) == IMAGE_FIELDS, name
        assert all(isinstance(v, str) and v.strip() for v in image.values()), name
        assert image["source_url"].startswith("https://"), name
        assert image["license_url"].startswith("https://"), name
        assert not re.search(r"\bNC\b|-nc", image["license"] + image["license_url"]), name
        content = (PROJECT / "web" / image["file"]).read_bytes()
        assert re.fullmatch(r"images/[a-z]+\.webp", image["file"]), name
        assert content[:4] == b"RIFF" and content[8:12] == b"WEBP", name
        assert len(content) <= IMAGE_LIMIT, name
    files = sorted(p.name for p in (PROJECT / "web" / "images").glob("*.webp"))
    assert files == sorted(Path(image["file"]).name for image in images.values())


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    """A made-up `web/` with a photo for the hero and for one destination."""
    (tmp_path / "images").mkdir()
    credits = {}
    for name in ("hero", "ETH"):
        file = f"images/{name.lower()}.webp"
        (tmp_path / file).write_bytes(WEBP)
        credits[name] = {
            "file": file, "alt_he": "תיאור", "author": "A", "license": "CC0 1.0",
            "license_url": "https://example.com/l", "source_url": "https://example.com/s",
            "changes_he": "הוקטן",
        }
    (tmp_path / "images" / "credits.json").write_text(json.dumps(credits), encoding="utf-8")
    return tmp_path


def test_good_images_are_copied_as_they_are(folder: Path) -> None:
    found = exporter().export_images({"ETH"}, folder)
    assert found == read_json(folder / "images" / "credits.json")


@pytest.mark.parametrize("field", sorted(IMAGE_FIELDS))
@pytest.mark.parametrize("value", [None, "", "  ", 7])
def test_a_missing_or_empty_image_field_stops(folder: Path, field: str, value) -> None:
    path = folder / "images" / "credits.json"
    credits = read_json(path)
    if value is None:
        del credits["ETH"][field]
    else:
        credits["ETH"][field] = value
    path.write_text(json.dumps(credits), encoding="utf-8")
    with pytest.raises(exporter().ExportError, match="image ETH"):
        exporter().export_images({"ETH"}, folder)


@pytest.mark.parametrize("field", ["source_url", "license_url"])
@pytest.mark.parametrize("value", ["http://example.com", "//example.com", "javascript:x", "a"])
def test_an_image_address_that_is_not_https_stops(folder: Path, field: str, value: str) -> None:
    path = folder / "images" / "credits.json"
    credits = read_json(path)
    credits["ETH"][field] = value
    path.write_text(json.dumps(credits), encoding="utf-8")
    with pytest.raises(exporter().ExportError, match=f"image ETH: {field} is not https"):
        exporter().export_images({"ETH"}, folder)


@pytest.mark.parametrize("kind", ["missing", "heavy", "not webp", "outside", "not in images"])
def test_a_bad_image_file_stops(folder: Path, kind: str) -> None:
    path = folder / "images" / "credits.json"
    credits = read_json(path)
    photo = folder / "images" / "eth.webp"
    if kind == "missing":
        photo.unlink()
    elif kind == "heavy":
        photo.write_bytes(WEBP.ljust(IMAGE_LIMIT + 1, b"\x00"))
    elif kind == "not webp":
        photo.write_bytes(b"\xff\xd8\xff" + WEBP)
    else:
        name = "../eth.webp" if kind == "outside" else "eth.webp"
        (folder / "images" / name).resolve().write_bytes(WEBP)
        (folder / name).resolve().write_bytes(WEBP)
        credits["ETH"]["file"] = f"images/{name}" if kind == "outside" else name
    path.write_text(json.dumps(credits), encoding="utf-8")
    with pytest.raises(exporter().ExportError, match="image ETH"):
        exporter().export_images({"ETH"}, folder)


@pytest.mark.parametrize("destinations", [set(), {"ETH", "ATH"}])
def test_the_images_are_exactly_the_ones_needed(folder: Path, destinations: set) -> None:
    with pytest.raises(exporter().ExportError, match="credits.json"):
        exporter().export_images(destinations, folder)


# --- the script as a process, on a copy of the repo ---


@pytest.fixture
def copy(tmp_path: Path) -> Path:
    """Only what the script reads. The path of the copy comes from its own `__file__`."""
    root = tmp_path / "repo"
    skip = shutil.ignore_patterns("__pycache__", ".*")
    for part in (
        "instructions_and_data/data",
        "instructions_and_data/scenarios",
        "your_solution/outputs",
        "your_solution/stage1-single-agent",
        "your_solution/stage2-team-design",
        "your_solution/stage4-travel-agent",
        "your_solution/yourProjectCode/src",
        "your_solution/yourProjectCode/scripts",
        "your_solution/yourProjectCode/demo_cache",
        "your_solution/yourProjectCode/prompts",
        "your_solution/yourProjectCode/web/images",
    ):
        shutil.copytree(REPO_ROOT / part, root / part, ignore=skip)
    return root


def run_script(root: Path, cwd: Path) -> subprocess.CompletedProcess:
    script = root / "your_solution" / "yourProjectCode" / "scripts" / "export_site_data.py"
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "GEMINI_API_KEY")}
    return subprocess.run(
        [sys.executable, "-B", os.path.relpath(script, cwd)],
        cwd=cwd, env=env, capture_output=True, timeout=120,
    )


def test_script_gives_the_same_file_from_both_directories(copy: Path, site) -> None:
    project = copy / "your_solution" / "yourProjectCode"
    target = project / "web" / "data" / "site_data.json"
    written = []
    for cwd in (copy, project):
        done = run_script(copy, cwd)
        assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
        written.append(target.read_bytes())
        target.unlink()
    assert written[0] == written[1]
    assert json.loads(written[0]) == site


@pytest.mark.parametrize(
    ("file", "old", "new", "reason"),
    [
        pytest.param(
            "stage1-single-agent/failure-log.md", '"total": 14755', '"total": 14756',
            "a quote is not in s2_run2", id="quote",
        ),
        pytest.param(
            "stage4-travel-agent/travel-agent.md", "## מגבלות ופערים", "## אחר",
            "no single", id="gap section",
        ),
        pytest.param(
            "stage4-travel-agent/travel-agent.md", "| s4, שורה 12 |", "| s4, שורה 99 |",
            "is not a step of a trace", id="gap step",
        ),
        pytest.param(
            "outputs/trace_s2.json", "נימוק המודל:", "נימוק:", "trace step 2", id="model label",
        ),
        pytest.param(
            "outputs/trace_s4.json", "שאלה למארגנ/ת:", "שאלה:", "trace step 17",
            id="question label",
        ),
        pytest.param(
            "outputs/trip_plan_s1.json", '"total": 18605', '"total": 18606',
            "differs from the calculator", id="total",
        ),
        pytest.param(
            "yourProjectCode/src/orchestrator/trace.py", '"passport": "כלל הדרכון"',
            '"passport": "אחר"', "does not name alternative 3", id="phase label, and src of the copy is the one used",
        ),
        pytest.param(
            "yourProjectCode/web/images/credits.json", "images/eth.webp", "images/other.webp",
            "image ETH", id="image file",
        ),
        pytest.param(
            "yourProjectCode/web/images/credits.json", '"source_url": "https:', '"source_url": "http:',
            "is not https", id="image address",
        ),
    ],
)
def test_a_missing_source_stops_and_keeps_the_old_file(
    copy: Path, file: str, old: str, new: str, reason: str
) -> None:
    source = copy / "your_solution" / file
    text = source.read_text(encoding="utf-8")
    assert old in text
    source.write_text(text.replace(old, new), encoding="utf-8")
    target = copy / "your_solution" / "yourProjectCode" / "web" / "data" / "site_data.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("old", encoding="utf-8")
    done = run_script(copy, copy)
    assert done.returncode != 0
    assert b"Traceback" not in done.stderr and reason in done.stderr.decode("utf-8")
    assert target.read_text(encoding="utf-8") == "old"
    assert [p.name for p in target.parent.iterdir()] == ["site_data.json"]


@pytest.mark.parametrize(
    ("change", "reason"), [("missing", "s3: the replay"), ("changed", "s3: the replayed plan")]
)
def test_a_saved_answer_that_does_not_fit_stops_and_keeps_the_old_file(
    copy: Path, change: str, reason: str
) -> None:
    project = copy / "your_solution" / "yourProjectCode"
    text = "הפרדה זו מאפשרת לאיתי"
    [answer] = [
        path
        for path in (project / "demo_cache").glob("*.json")
        if text in path.read_text(encoding="utf-8")
    ]
    if change == "missing":
        answer.unlink()
    else:
        saved = answer.read_text(encoding="utf-8")
        answer.write_text(saved.replace(text, "הפרדה אחרת מאפשרת לאיתי"), encoding="utf-8")
    target = project / "web" / "data" / "site_data.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("old", encoding="utf-8")
    done = run_script(copy, copy)
    assert done.returncode != 0
    assert b"Traceback" not in done.stderr and reason in done.stderr.decode("utf-8")
    assert target.read_text(encoding="utf-8") == "old"
