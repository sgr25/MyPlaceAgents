"""STD-66: hygiene of the control room page (SPEC §8). The part about `web/`."""

from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from xml.etree import ElementTree

import pytest

from src.world import WorldRepository
from tests.conftest import REPO_ROOT

WEB = REPO_ROOT / "your_solution" / "yourProjectCode" / "web"
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
    "connect-src 'self'; base-uri 'none'; form-action 'none'"
)
FORBIDDEN = {
    "innerHTML": r"\binnerHTML\b",
    "outerHTML": r"\bouterHTML\b",
    "insertAdjacentHTML": r"\binsertAdjacentHTML\b",
    "document.write": r"\bdocument\s*\.\s*write(?:ln)?\b",
    "eval": r"\beval\b",
    "new Function": r"\bFunction\s*\(",
    "srcdoc": r"\bsrcdoc\b",
    "parsed HTML": r"\b(?:DOMParser|createContextualFragment|setHTMLUnsafe)\b",
    "javascript url": r"javascript:",
    "inline handler or style": r"setAttribute\(\s*[\"'`](?:on|style)",
}


class Page(HTMLParser):
    def __init__(self, text: str) -> None:
        super().__init__()
        self.tags: list[tuple[str, dict[str, str]]] = []
        self.inline: list[str] = []
        self._open: str | None = None
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, {key: value or "" for key, value in attrs}))
        self._open = tag if tag in ("script", "style") else None

    def handle_endtag(self, tag):
        self._open = None

    def handle_data(self, data):
        if self._open and data.strip():
            self.inline.append(self._open)


@pytest.fixture(scope="module")
def html() -> str:
    return (WEB / "index.html").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def page(html: str) -> Page:
    return Page(html)


@pytest.fixture(scope="module")
def css() -> str:
    return (WEB / "styles.css").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def js() -> str:
    return (WEB / "app.js").read_text(encoding="utf-8")


def test_nothing_turns_text_into_html_or_code(html: str, js: str) -> None:
    found = [name for name, pattern in FORBIDDEN.items() if re.search(pattern, js + html)]
    assert found == []


def test_page_is_hebrew_and_has_nothing_inline(page: Page) -> None:
    [(_, root)] = [t for t in page.tags if t[0] == "html"]
    assert (root["lang"], root["dir"]) == ("he", "rtl")
    assert page.inline == [] and not any(tag == "style" for tag, _ in page.tags)
    assert all(attrs.get("src") for tag, attrs in page.tags if tag == "script")
    assert not [k for _, attrs in page.tags for k in attrs if k == "style" or k.startswith("on")]


def test_content_security_policy_comes_before_every_resource(page: Page) -> None:
    policies = [
        (n, attrs["content"])
        for n, (_, attrs) in enumerate(page.tags)
        if attrs.get("http-equiv", "").lower() == "content-security-policy"
    ]
    assert [content for _, content in policies] == [CSP]
    first = min(n for n, (tag, _) in enumerate(page.tags) if tag in ("script", "link"))
    assert policies[0][0] < first


def test_resources_are_local_relative_and_exist(page: Page, css: str, js: str) -> None:
    loaded = [
        attrs[key]
        for tag, attrs in page.tags
        for key in ("src", "href")
        if key in attrs and tag != "a"
    ]
    assert {"styles.css", "app.js"} <= set(loaded)
    fetched = re.findall(r"fetch\(\s*([^),]+)", js)
    assert fetched == ["DATA_URL"]
    loaded += re.findall(r'const DATA_URL = "([^"]+)"', js)
    assert "data/site_data.json" in loaded
    for path in loaded:
        assert not re.match(r"[a-zA-Z][\w+.-]*:|/", path), path
        assert (WEB / path).is_file(), path
    assert not re.search(r"@import|@font-face|url\(", css)
    assert not re.search(r"https?:|[\"'`]//", js)


def svg_problems(svg: str) -> list[str]:
    """Anything in an SVG that runs code or loads something."""
    problems = re.findall(r"<!DOCTYPE|<!ENTITY|<\?xml-stylesheet", svg, re.I)
    for node in ElementTree.fromstring(svg).iter():
        tag = node.tag.split("}")[-1].lower()
        if tag in {"script", "foreignobject", "style", "a", "image", "use", "iframe"}:
            problems.append(tag)
        for key, value in node.attrib.items():
            name = key.split("}")[-1].lower()
            if name.startswith("on") or name in {"href", "src", "style"}:
                problems.append(name)
            if re.search(r"url\(|//|(?:javascript|data):", value, re.I):
                problems.append(value)
    return problems


def test_icon_runs_nothing_and_loads_nothing() -> None:
    assert svg_problems((WEB / "favicon.svg").read_text(encoding="utf-8")) == []


@pytest.mark.parametrize(
    "inside",
    [
        "<script>1</script>",
        '<rect onload="x()"/>',
        '<image href="https://example.com/a.png"/>',
        '<a xmlns:xlink="http://www.w3.org/1999/xlink" xlink:href="x"/>',
        '<rect fill="url(https://example.com/a#b)"/>',
        "<style>*{}</style>",
    ],
)
def test_icon_check_finds_a_problem(inside: str) -> None:
    assert svg_problems(f'<svg xmlns="http://www.w3.org/2000/svg">{inside}</svg>')


def test_script_and_page_agree_on_ids(page: Page, js: str) -> None:
    ids = [attrs["id"] for _, attrs in page.tags if "id" in attrs]
    assert len(ids) == len(set(ids))
    wanted = set(re.findall(r'\bbyId\("([\w-]+)"\)', js))
    assert wanted and wanted <= set(ids)


def test_every_value_in_the_data_has_a_word(js: str) -> None:
    """A new action, category or result in the JSON must not reach the page as a raw key."""
    site = json.loads((WEB / "data" / "site_data.json").read_text(encoding="utf-8"))
    scenarios = site["scenarios"]
    steps = [step for s in scenarios for step in s["trace_steps"]]
    plans = [plan for s in scenarios for plan in s["plans"]]
    rooms = [r for p in plans for stay in p["lodging"] for r in stay["rooms"]]
    used = {
        "ACTIONS": {step["action"] for step in steps},
        "AGENT_KINDS": {agent["kind"] for agent in site["agents"]},
        "SEGMENTS": {segment["kind"] for step in steps for segment in step["segments"]},
        "COSTS": {key for plan in plans for key in plan["budget"]["by_category"]},
        "CATEGORIES": {row["category"] for row in site["catalog"]["activities"].values()},
        "ROOMS": {room["room_type"] for room in rooms},
        "RESULTS": {c["result"] for s in scenarios for c in s["stage1_comparison"]},
    }
    for name, values in used.items():
        table = re.search(rf"^const {name} = \{{(.*?)\}};$", js, re.M | re.S)
        assert table, name
        assert values and values <= set(re.findall(r"(\w+):", table[1])), name


def test_script_holds_no_data(js: str) -> None:
    """Scenario ids, travelers, catalog items and amounts come only from the JSON."""
    world = WorldRepository.load()
    words = {*world.rules["destinations"], *world.rules["documents"]}
    words |= {d["name"] for d in world.rules["destinations"].values()}
    for table in (world.transport_by_id, world.hotels_by_id, world.activities_by_id):
        words |= set(table) | {row["name"] for row in table.values()}
    amounts: set[int] = set()
    site = json.loads((WEB / "data" / "site_data.json").read_text(encoding="utf-8"))
    for scenario in site["scenarios"]:
        words.add(scenario["id"])
        words |= {t[key] for t in scenario["travelers"] for key in ("id", "name")}
        amounts.add(scenario["group_budget_ils"])
        for plan in scenario["plans"]:
            amounts.add(plan["budget"]["total"])
            for person in plan["budget"]["per_traveler"]:
                amounts |= {person["cost_ils"], person["cap_ils"] or 0}
    amounts.discard(0)
    assert len(words) > 40 and len(amounts) > 20
    pattern = rf"(?<!\w)(?:{'|'.join(map(re.escape, sorted(words, key=len, reverse=True)))})(?!\w)"
    assert re.findall(pattern, js) == []
    numbers = {int(n.replace(",", "").replace("_", "")) for n in re.findall(r"\d[\d,_]*", js)}
    assert numbers & amounts == set()
    assert not re.search(r"\d\s*(?:ש\"ח|₪)", js)
