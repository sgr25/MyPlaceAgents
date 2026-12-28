"""STD-65: the export behind the control room site (SPEC §8)."""

from __future__ import annotations

import importlib
import json
import os
import re
import shutil
import subprocess
import sys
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
    assert set(site) == {"meta", "agents", "catalog", "scenarios"}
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
    target.parent.mkdir(parents=True)
    target.write_text("old", encoding="utf-8")
    done = run_script(copy, copy)
    assert done.returncode != 0
    assert b"Traceback" not in done.stderr and reason in done.stderr.decode("utf-8")
    assert target.read_text(encoding="utf-8") == "old"
    assert [p.name for p in target.parent.iterdir()] == ["site_data.json"]
