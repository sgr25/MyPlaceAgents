"""STD-66: hygiene of the control room page and of its publishing workflow (SPEC §8)."""

from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree

import pytest

from src.world import WorldRepository
from tests.conftest import REPO_ROOT

WEB = REPO_ROOT / "your_solution" / "yourProjectCode" / "web"
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
    "font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'"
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


def web_files(suffix: str) -> list[Path]:
    found = sorted(WEB.rglob(f"*.{suffix}"))
    assert found, suffix
    return found


@pytest.fixture(scope="module")
def html() -> str:
    return (WEB / "index.html").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def page(html: str) -> Page:
    return Page(html)


@pytest.fixture(scope="module")
def css() -> str:
    return "\n".join(path.read_text(encoding="utf-8") for path in web_files("css"))


@pytest.fixture(scope="module")
def js() -> str:
    return "\n".join(path.read_text(encoding="utf-8") for path in web_files("js"))


def test_the_page_loads_exactly_the_scripts_of_the_site(page: Page) -> None:
    scripts = [attrs for tag, attrs in page.tags if tag == "script"]
    assert sorted(s["src"] for s in scripts) == [
        path.relative_to(WEB).as_posix() for path in web_files("js")
    ]
    assert all("defer" in s and "type" not in s for s in scripts)  # classic, not a module


def test_the_notice_shows_until_the_data_was_read(page: Page, js: str) -> None:
    """Also when the browser blocks the script itself, as on `file://`."""
    by_id = {attrs["id"]: attrs for _, attrs in page.tags if "id" in attrs}
    assert "hidden" not in by_id["notice"] and "hidden" in by_id["main"]
    hides = [m.start() for m in re.finditer(r'byId\("notice"\)\.hidden\s*=\s*true', js)]
    assert len(hides) == 1 and len(re.findall(r'byId\("notice"\)\.(?:hidden|remove)', js)) == 1
    assert js.index("await response.json()") < hides[0]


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
    assert not re.search(r"https?:|[\"'`]//", js)


def css_problems(css: str, folder: Path) -> list[str]:
    """Anything in a CSS file of this folder that is not a local file under `web/` (SPEC §8)."""
    problems = re.findall(r"https?:|data:|//|@import|image-set\(", css, re.I)
    targets = re.findall(r"""url\(\s*(["']?)([^"')]*)\1\s*\)""", css, re.I)
    if len(targets) != len(re.findall(r"url\(", css, re.I)):
        problems.append("unreadable url")
    for _, target in targets:
        if re.match(r"[a-z][a-z0-9+.-]*:|/", target, re.I) or "\\" in target:
            problems.append(target)
            continue
        path = (folder / target).resolve()
        if not path.is_relative_to(WEB.resolve()) or not path.is_file():
            problems.append(target)
    return problems


def test_css_loads_only_local_files() -> None:
    found = {p.name: css_problems(p.read_text(encoding="utf-8"), p.parent) for p in web_files("css")}
    assert found == {name: [] for name in found}


@pytest.mark.parametrize(
    "inside",
    [
        "url(http://example.com/a.png)",
        'url("https://example.com/a.woff2")',
        "URL(HTTPS://example.com/a.png)",
        "url(//example.com/a.png)",
        "url(data:image/png;base64,AAAA)",
        "url(ftp:a.png)",
        "url(/favicon.svg)",
        "url(../README.md)",  # exists, but outside `web/`
        "url(missing.woff2)",
        "url()",
        r"url(\66 avicon.svg)",
        "url('favicon.svg)",
        'image-set("favicon.svg" 1x)',
    ],
)
def test_css_check_finds_a_problem(inside: str) -> None:
    assert css_problems(f"a {{ background: {inside}; }}", WEB)


def test_css_check_finds_an_import() -> None:
    assert css_problems('@import "styles.css";', WEB)


@pytest.mark.parametrize("target", ["favicon.svg", "'favicon.svg'", '"data/../favicon.svg"'])
def test_css_check_accepts_a_local_file(target: str) -> None:
    assert css_problems(f"@font-face {{ font-family: X; src: url({target}); }}", WEB) == []
    assert css_problems("a { background: url(../favicon.svg); }", WEB / "data") == []


def svg_problems(svg: str) -> list[str]:
    """Anything in an SVG that runs code or loads something."""
    problems = re.findall(r"<!DOCTYPE|<!ENTITY|<\?xml-stylesheet", svg, re.I)
    root = ElementTree.fromstring(svg)
    ids = [node.attrib["id"] for node in root.iter() if "id" in node.attrib]

    def without_own(value: str) -> str:
        """The value without references to an id that this file defines exactly once."""
        return re.sub(
            r"url\(#([\w-]+)\)", lambda m: "" if ids.count(m[1]) == 1 else m[0], value
        )

    for node in root.iter():
        tag = node.tag.split("}")[-1].lower()
        if tag in {"script", "foreignobject", "style", "a", "image", "use", "iframe"}:
            problems.append(tag)
        for key, value in node.attrib.items():
            name = key.split("}")[-1].lower()
            if name.startswith("on") or name in {"href", "src", "style"}:
                problems.append(name)
            if re.search(r"url\(|//|(?:javascript|data):", without_own(value), re.I):
                problems.append(value)
    return problems


def test_svg_files_run_nothing_and_load_nothing() -> None:
    found = {p.name: svg_problems(p.read_text(encoding="utf-8")) for p in web_files("svg")}
    assert "favicon.svg" in found and found == {name: [] for name in found}


@pytest.mark.parametrize(
    "inside",
    [
        "<script>1</script>",
        '<rect onload="x()"/>',
        '<image href="https://example.com/a.png"/>',
        '<a xmlns:xlink="http://www.w3.org/1999/xlink" xlink:href="x"/>',
        '<rect fill="url(https://example.com/a#b)"/>',
        "<style>*{}</style>",
        '<rect fill="url(#missing)"/>',
        '<g id="a"/><g id="a"/><rect fill="url(#a)"/>',
        '<g id="a"/><rect fill="url(other.svg#a)"/>',
        '<g id="a"/><rect fill="url(#a) url(//example.com/b)"/>',
        '<g id="a"/><use href="#a"/>',
        '<rect fill="data:image/png;base64,AAAA"/>',
    ],
)
def test_svg_check_finds_a_problem(inside: str) -> None:
    assert svg_problems(f'<svg xmlns="http://www.w3.org/2000/svg">{inside}</svg>')


def test_svg_check_accepts_its_own_gradient() -> None:
    inside = '<linearGradient id="pink"/><path fill="url(#pink)"/>'
    assert svg_problems(f'<svg xmlns="http://www.w3.org/2000/svg">{inside}</svg>') == []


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


# --- .github/workflows/pages.yml ---

SITE_PATH = "your_solution/yourProjectCode/web"
WORKFLOW = ".github/workflows/pages.yml"


@pytest.fixture(scope="module")
def workflow() -> list[str]:
    """Without comments and empty lines."""
    lines = (REPO_ROOT / WORKFLOW).read_text(encoding="utf-8").splitlines()
    return [line.rstrip() for line in lines if line.strip() and not line.lstrip().startswith("#")]


def block(lines: list[str], key: str) -> list[str]:
    """What is nested under the only `key:` in these lines, one level of indentation less."""
    [start] = [n for n, line in enumerate(lines) if re.fullmatch(rf"(?:- )?{key}:", line)]
    inside = []
    for line in lines[start + 1 :]:
        if not line.startswith("  "):
            break
        inside.append(line[2:])
    return inside


def test_workflow_triggers_only_on_the_site_and_itself(workflow: list[str]) -> None:
    on = block(workflow, "on")
    assert sorted(line for line in on if not line.startswith(" ")) == ["push:", "workflow_dispatch:"]
    push = block(on, "push")
    assert [line for line in push if not line.startswith(" ")] == ["branches: [main]", "paths:"]
    assert block(push, "paths") == [f"- {SITE_PATH}/**", f"- {WORKFLOW}"]


def test_workflow_uploads_only_the_site(workflow: list[str]) -> None:
    paths = [line.strip() for line in workflow if re.match(r"\s*(?:- )?path:", line)]
    assert paths == [f"path: {SITE_PATH}"]
    assert (REPO_ROOT / SITE_PATH / "index.html").is_file()


def test_workflow_has_minimal_permissions_and_no_secret(workflow: list[str]) -> None:
    assert sum("permissions:" in line for line in workflow) == 1
    assert block(workflow, "permissions") == ["contents: read", "pages: write", "id-token: write"]
    assert not re.search(r"\bsecrets\b|_KEY\b|\btoken:", "\n".join(workflow).replace("id-token:", ""))


def test_workflow_runs_only_official_actions(workflow: list[str]) -> None:
    used = [line.split("uses:")[1].strip() for line in workflow if "uses:" in line]
    assert [action.split("@")[0] for action in used] == [
        "actions/checkout",
        "actions/configure-pages",
        "actions/upload-pages-artifact",
        "actions/deploy-pages",
    ]
    assert all(re.fullmatch(r"[\w/-]+@v\d+", action) for action in used)
    assert not any(re.match(r"\s*(?:- )?run:", line) for line in workflow)
