"""Content checks the official validator does not do. Flags items for manual judgment.

Usage: python stage1_checks.py [runs_dir]
"""
import datetime as dt
import importlib.util
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
DATA = REPO / "instructions_and_data"

spec = importlib.util.spec_from_file_location("validate", DATA / "selfValidationTool" / "validate.py")
V = importlib.util.module_from_spec(spec)
spec.loader.exec_module(V)
WORLD = V.World(str(DATA / "data"))


def dicts(value):
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


def ids(value):
    return [x for x in value if isinstance(x, str)] if isinstance(value, list) else []


def schedule(plan):
    """(traveler, date, activity_id, start, end) for every well formed participation."""
    rows = []
    for day in dicts(plan.get("days")):
        for item in dicts(day.get("items")):
            try:
                start, end = V.tmin(item["start"]), V.tmin(item["end"])
            except Exception:
                continue
            for traveler in ids(item.get("traveler_ids")):
                rows.append((traveler, day.get("date"), item.get("activity_id"), start, end))
    return rows


def alternatives(plan, scn, person, date, start, end, done, per_traveler, total):
    """Unused activities that fit the same slot, the person's limits and the money left."""
    day = V.dow(V.d_of(date))
    found = []
    for act in WORLD.acts.values():
        if act["city"] != plan.get("destination") or act["id"] in done or day not in act["days"]:
            continue
        if person["max_steps"] is not None and act["steps"] > person["max_steps"]:
            continue
        if person["dietary"] == "vegetarian" and act["category"] == "food" and not act["vegetarian_ok"]:
            continue
        opens, closes = V.hours_for(act, day)
        if max(start, V.tmin(opens)) + act["duration_min"] > min(end, V.tmin(closes)):
            continue
        cap = person["personal_budget_ils"]
        if total + act["price_pp"] > scn["group_budget_ils"]:
            continue
        if cap is not None and per_traveler + act["price_pp"] > cap:
            continue
        found.append(f'{act["id"]} ({act["category"]})')
    return found


def check(plan, scn):
    travelers = {t["id"]: t for t in scn["travelers"]}
    start_date = V.d_of(scn["trip"]["start_date"])
    nights = (V.d_of(scn["trip"]["end_date"]) - start_date).days
    rows = schedule(plan)
    flags = []

    try:
        V.compute(WORLD, scn, plan, [])
        computed = plan.pop("_computed")
    except Exception as exc:
        computed = {"total": 0, "per_traveler": {}}
        flags.append(f"cost_not_computable: {type(exc).__name__}")

    busy_days = {r[1] for r in rows}
    for k in range(1, nights):
        date = str(start_date + dt.timedelta(days=k))
        if date not in busy_days:
            flags.append(f"empty_middle_day: {date}")

    for tid, person in travelers.items():
        mine = sorted((r for r in rows if r[0] == tid), key=lambda r: (str(r[1]), r[3]))
        if not mine:
            flags.append(f"no_activity_at_all: {tid}")
        for a, b in zip(mine, mine[1:]):
            if a[1] == b[1] and b[3] < a[4]:
                flags.append(f"overlap: {tid} {a[1]} {a[2]} / {b[2]}")
        done = {r[2] for r in mine}
        seen = {}
        for _, date, act_id, start, end in mine:
            act = WORLD.acts.get(act_id)
            if not act:
                continue
            if person["dietary"] == "vegetarian" and act["category"] == "food" and not act["vegetarian_ok"]:
                flags.append(f"not_vegetarian: {tid} {date} {act_id}")
            if act_id in seen:
                if date == seen[act_id]:
                    flags.append(f"same_activity_same_day: {tid} {date} {act_id}")
                else:
                    try:
                        options = alternatives(plan, scn, person, date, start, end, done,
                                               computed["per_traveler"].get(tid, 0), computed["total"])
                    except Exception:
                        options = []
                    flags.append(f"repeat: {tid} {act_id} ({act['category']}) on {date}, "
                                 f"first on {seen[act_id]}; unused options: {options}")
            seen.setdefault(act_id, date)
        categories = {WORLD.acts[r[2]]["category"] for r in mine if r[2] in WORLD.acts}
        wishes = person.get("wishes", [])
        if "טבע" in wishes and "nature" not in categories:
            flags.append(f"wish_unmet: {tid} טבע")
        if "חיי לילה" in wishes and "nightlife" not in categories:
            flags.append(f"wish_unmet: {tid} חיי לילה")
        if "שקט" in wishes:
            for lodging in dicts(plan.get("lodging")):
                hotel = WORLD.hotels.get(lodging.get("hotel_id"))
                sleeps = any(tid in ids(room.get("traveler_ids")) for room in dicts(lodging.get("rooms")))
                if hotel and sleeps and not hotel["quiet"]:
                    flags.append(f"wish_unmet: {tid} שקט ({hotel['id']})")
    return flags


def main():
    runs = Path(sys.argv[1]) if len(sys.argv) > 1 else REPO / "your_solution" / "stage1-single-agent" / "runs"
    for run_dir in sorted(p for p in runs.iterdir() if p.is_dir()):
        sid = run_dir.name.split("_")[0]
        path = run_dir / f"trip_plan_{sid}.json"
        if not path.exists():
            print(f"{run_dir.name}: no plan file")
            continue
        scn = json.loads((DATA / "scenarios" / f"{sid}.json").read_text(encoding="utf-8"))
        flags = check(json.loads(path.read_text(encoding="utf-8")), scn)
        (run_dir / "checks.json").write_text(json.dumps(flags, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"{run_dir.name}: {len(flags)} flags")
        for flag in flags:
            print("   ", flag)


if __name__ == "__main__":
    main()
