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


# --- brand: logo, font, colors ---

SPEC = WEB.parent / "specs" / "SPEC.md"
BACKGROUNDS = ("#ffffff", "#f4f6f9")
ACTION_TOKENS = ("propose", "veto", "revise", "approve", "escalate")


def test_the_logo_is_only_paths_and_light(page: Page) -> None:
    logo = WEB / "images" / "logo.svg"
    svg = logo.read_text(encoding="utf-8")
    assert svg_problems(svg) == [] and logo.stat().st_size <= 15_000
    root = ElementTree.fromstring(svg)
    tags = {node.tag.split("}")[-1] for node in root.iter()}
    assert "path" in tags and tags <= {"svg", "defs", "linearGradient", "stop", "g", "path"}
    assert "Place-IL" not in svg
    shown = [attrs for tag, attrs in page.tags if tag == "img"]
    assert [(i["src"], i["alt"]) for i in shown] == [("images/logo.svg", "PlaceAgents")]


def test_the_font_is_local_and_has_its_license(css: str) -> None:
    [face] = re.findall(r"@font-face\s*\{([^}]*)\}", css)
    [target] = re.findall(r'url\("?([^")]+)"?\)', face)
    assert target == "fonts/heebo-subset.woff2"
    assert re.search(r"font-weight:\s*400 700\s*;", face)
    assert (WEB / target).read_bytes()[:4] == b"wOF2"
    text = (WEB / "fonts" / "OFL.txt").read_text(encoding="utf-8")
    assert "SIL OPEN FONT LICENSE Version 1.1" in text and "Heebo" in text


def css_rules(css: str) -> list[tuple[str, dict[str, str]]]:
    """Every selector with its declarations, also inside `@media`."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    rules = []
    for names, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        pairs = [part.split(":", 1) for part in body.split(";") if ":" in part]
        declared = {key.strip().lower(): value.strip() for key, value in pairs}
        rules += [(name.strip(), declared) for name in names.split(",")]
    return rules


def contrast(one: str, two: str) -> float:
    """WCAG 2."""

    def luminance(color: str) -> float:
        parts = [int(color[n : n + 2], 16) / 255 for n in (1, 3, 5)]
        linear = [p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    high, low = sorted((luminance(one), luminance(two)), reverse=True)
    return (high + 0.05) / (low + 0.05)


@pytest.fixture(scope="module")
def tokens(css: str) -> dict[str, str]:
    [root] = [declared for name, declared in css_rules(css) if name == ":root"]
    return {key: value for key, value in root.items() if key.startswith("--")}


def test_color_tokens_equal_the_table_of_the_spec(css: str, tokens: dict[str, str]) -> None:
    rows = re.findall(
        r"^\s*\| `(--[\w-]+)` \| `(#[0-9a-f]{6})` \|[^|]*\| ([\d.]+) \| ([\d.]+) \|",
        SPEC.read_text(encoding="utf-8"), re.M,
    )
    names = {name for name, *_ in rows}
    assert names == {
        "--ink", "--brand-plum", "--accent", "--decor", "--muted",
        *(f"--{action}" for action in ACTION_TOKENS),
    }
    for name, color, *ratios in rows:
        assert tokens.get(name) == color, name
        assert len(re.findall(color, css, re.I)) == 1, name  # used only through its token
        assert len(re.findall(rf"{name}\s*:", css)) == 1, name  # never given another value
        found = [contrast(color, background) for background in BACKGROUNDS]
        assert [f"{ratio:.2f}" for ratio in found] == ratios, name
        assert (min(found) >= 4.5) == (name != "--decor"), name


def test_an_action_is_readable_on_its_soft_background(tokens: dict[str, str]) -> None:
    for action in ACTION_TOKENS:
        assert contrast(tokens[f"--{action}"], tokens[f"--{action}-soft"]) >= 4.5, action


def color_problems(css: str) -> list[str]:
    """Broken rules of use for the colors (SPEC §8)."""
    problems = []
    tone = rf"var\(--(?:tone|{'|'.join(ACTION_TOKENS)})\)"
    for name, declared in css_rules(css):
        for key, value in declared.items():
            where = f"{name} {{ {key}: {value} }}"
            if "var(--accent)" in value and not (
                re.match(r"\.cta\b", name)
                and key in {"background", "background-color", "border-color"}
                and declared.get("color") == "#fff"
            ):
                problems.append(where)
            if "var(--decor)" in value and not (
                re.search(r"::(?:before|after)$", name) and declared.get("content") == '""'
                and key != "color"
            ):
                problems.append(where)
            if "var(--brand-plum)" in value and not re.match(r"\.(?:hero|travelers)\b", name):
                problems.append(where)
            if key.startswith("background") and re.search(tone, value) and ".fill" not in name:
                problems.append(where)
            if key.startswith("--") and re.search(r"var\(--(?:accent|decor|brand-plum)\)", value):
                problems.append(where)
            if "url(" in value and name != "@font-face":
                problems.append(where)  # a photo behind text
    return problems


def test_every_color_keeps_to_its_place(css: str) -> None:
    assert color_problems(css) == []
    used = {name for name in ("accent", "decor", "brand-plum") if f"var(--{name})" in css}
    assert used == {"accent", "decor", "brand-plum"}


@pytest.mark.parametrize(
    "rule",
    [
        ".notice { border-color: var(--accent); }",
        '[data-action="veto"] { color: var(--accent); }',
        ".cta { color: var(--accent); }",
        ".cta { background: var(--accent); color: var(--ink); }",
        ".status { color: var(--decor); }",
        ".hero { background: var(--decor); }",
        ".hero::before { color: var(--decor); content: \"\"; }",
        ".hero::before { background: var(--decor); content: \"x\"; }",
        ".stage { background: var(--brand-plum); }",
        ".result h3 { color: var(--brand-plum); }",
        "@media (max-width: 9rem) { .status { color: var(--brand-plum); } }",
        ".chip { background: var(--tone); }",
        ".hero, .warning { background-color: var(--veto); }",
        ":root { --tone: var(--accent); }",
        ".hero { background: url(images/hero.webp); }",
    ],
)
def test_color_check_finds_a_problem(rule: str) -> None:
    assert color_problems(rule)


def test_an_action_tag_is_soft_and_has_a_border(css: str) -> None:
    [chip] = [declared for name, declared in css_rules(css) if name == ".chip" and "color" in declared]
    assert (chip["background"], chip["color"]) == ("var(--tone-soft)", "var(--tone)")
    assert "var(--tone)" in chip["border"]


def test_no_text_sits_on_the_hero_photo(html: str) -> None:
    assert re.search(r'<div class="hero-photo" id="hero-photo"></div>', html)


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
        "CHANGES": {c["kind"] for p in plans for r in p["revisions"] for c in r["changes"]},
        "DIETS": {t["dietary"] for s in scenarios for t in s["travelers"]} - {None},
    }
    for name, values in used.items():
        table = re.search(rf"^const {name} = \{{(.*?)\}};$", js, re.M | re.S)
        assert table, name
        assert values and values <= set(re.findall(r"(\w+):", table[1])), name


# --- the result (M8.3) ---


def function(js: str, name: str) -> str:
    """The source of one top-level function."""
    [body] = re.findall(rf"^(?:async )?function {name}\(.*?^\}}$", js, re.M | re.S)
    return body


def test_every_kind_of_change_has_its_hebrew_word(js: str) -> None:
    table = re.search(r"^const CHANGES = \{(.*?)\};$", js, re.M | re.S)
    assert table
    words = dict(re.findall(r'(\w+): \{ icon: "[^"]+", word: "([^"]+)" \}', table[1]))
    assert words == {"removed": "הוסרה", "added": "נוספה", "changed": "השתנתה"}


def test_tabs_have_the_names_of_the_spec(js: str) -> None:
    table = re.search(r"^const TABS = \{(.*?)\};$", js, re.M | re.S)
    assert table
    assert re.findall(r'(\w+): "([^"]+)"', table[1]) == [
        ("route", "מסלול"),
        ("budget", "תקציב"),
        ("tradeoffs", "פשרות ויעדים שנחסמו"),
        ("changes", "מה השתנה אחרי הפסילה"),
    ]


def test_tabs_follow_the_aria_pattern(js: str) -> None:
    for name in ('"tablist"', '"tab"', '"tabpanel"'):
        assert f'"role", {name}' in js, name
    for name in ("aria-selected", "aria-controls", "aria-labelledby"):
        assert f'"{name}"' in js, name
    keys = function(js, "onTabKey")
    assert all(key in keys for key in ("ArrowLeft", "ArrowRight", "Home", "End"))
    assert "event.preventDefault()" in keys


def test_keys_inside_the_result_do_not_reach_the_replay(js: str) -> None:
    keys = function(js, "onKey")
    guard = re.search(r'if \(.*closest\("#result"\)\) return;', keys)
    assert guard and guard.start() < keys.index("event.key")


def test_a_direct_link_is_read_and_written(js: str) -> None:
    assert '"hashchange"' in js and "history.pushState" in js and "history.replaceState" in js


def test_gaps_of_the_plan_are_open_and_counted(js: str) -> None:
    gaps = function(js, "renderGaps")
    assert "gapsOfPlan()" in gaps and "details" not in gaps
    assert js.count("known_gaps") == 1 and "הערות קריאה" not in js  # the notes on the trace
    assert 'gap.kind === "plan"' in function(js, "gapsOfPlan") and "gapsOfPlan()" in function(js, "tabLabel")


def test_an_absence_without_a_reason_gives_none(js: str) -> None:
    body = function(js, "absenceOf")
    assert "plan.absences" in body
    assert "reason" in function(js, "missingLine") and "null" in function(js, "missingLine")


def test_colors_of_the_result(css: str) -> None:
    rules = css_rules(css)
    [play] = [d for name, d in rules if name == ".controls .play" and "background" in d]
    assert (play["background"], play["color"]) == ("var(--ink)", "#fff")
    [tab] = [d for name, d in rules if name == '.tab[aria-selected="true"]']
    assert (tab["background"], tab["color"]) == ("var(--ink)", "#fff")
    kinds = [d for name, d in rules if name.startswith(".change")]
    assert kinds and not any(re.search(rf"--(?:{'|'.join(ACTION_TOKENS)})", v) for d in kinds for v in d.values())


def test_sections_are_in_order(page: Page) -> None:
    ids = [attrs["id"] for _, attrs in page.tags if "id" in attrs]
    order = ["cta", "scenarios", "travelers", "room", "stage", "timeline", "result", "photos"]
    assert [i for i in ids if i in order] == order


def test_photo_credits_are_closed_in_the_footer(html: str, js: str) -> None:
    footer = html[html.index("<footer") : html.index("</footer>")]
    [(attributes, inside)] = re.findall(r"<details([^>]*)>(.*?)</details>", footer, re.S)
    assert not re.search(r"\bopen\b", attributes)
    assert "<summary>קרדיטים לצילומים</summary>" in inside
    assert "להמחשה בלבד" in inside and 'id="photos"' in inside
    assert 'id="foot-credit"' in footer and html.count("קרדיטים לצילומים") == 1
    frame = function(js, "renderFrame")
    fields = ("author", "source_url", "license", "license_url", "changes_he")
    assert all(f"image.{field}" in frame for field in fields)


def test_the_page_does_not_name_the_model(html: str, js: str) -> None:
    site = json.loads((WEB / "data" / "site_data.json").read_text(encoding="utf-8"))
    assert site["meta"]["model"]
    assert not re.search(r"\bmeta\.model\b|המודל:", js + html)


def test_the_page_does_not_compare_with_stage_1(html: str, css: str, js: str) -> None:
    """The data stays in the JSON (STD-65), as with `meta.model`."""
    site = json.loads((WEB / "data" / "site_data.json").read_text(encoding="utf-8"))
    assert any(scenario["stage1_comparison"] for scenario in site["scenarios"])
    assert not re.search(r"stage1|comparison|סוכן יחיד|\bRESULTS\b", js + html, re.I)
    assert not re.search(r"\.(?:comparison|outcome|measure|figure|failure)\b", css)


def test_days_are_pressed_buttons_and_not_a_second_tablist(js: str) -> None:
    days = function(js, "renderDayPicker") + function(js, "drawSchedule")
    assert '"aria-pressed"' in days and "tablist" not in days and "כל הימים" in days
    assert js.count('"role", "tablist"') == 1


def test_the_schedule_is_one_column(css: str) -> None:
    lists = [d for name, d in css_rules(css) if name in (".day ul", ".more .day ul")]
    assert lists and not any("auto-fi" in d.get("grid-template-columns", "") for d in lists)


# --- the timing of the replay ---


def test_play_moves_at_once_and_then_waits(js: str) -> None:
    assert "setInterval" not in js
    body = function(js, "toggle")
    assert re.search(r"if \(atEnd\(\)\) \{\s*show\(0\);\s*waitForNext\(\);", body)
    assert re.search(r"\} else \{\s*move\(1, true\);\s*\}", body)


def test_the_wait_follows_the_text_of_the_step(js: str) -> None:
    assert "const PLAY = { base: 1.8, perCharacter: 0.004, longest: 3.2 };" in js
    assert 'const LONG_ACTIONS = ["veto", "escalate"];' in js
    body = function(js, "readingTime")
    assert "LONG_ACTIONS.includes(step.action)" in body and "PLAY.longest" in body
    assert "Math.min(PLAY.base + length * PLAY.perCharacter, PLAY.longest)" in body


def test_one_button_changes_the_speed_also_while_playing(page: Page, js: str) -> None:
    assert "const SPEEDS = [1, 1.5, 2];" in js and "speed: SPEEDS[0]" in js
    [button] = [attrs for tag, attrs in page.tags if attrs.get("id") == "speed"]
    assert (button["type"], button["dir"]) == ("button", "ltr")  # "1×", not "×1"
    assert re.search(r'"aria-label", `מהירות הניגון [^`]*×`', function(js, "showSpeed"))
    body = function(js, "changeSpeed")
    assert "clearTimeout(state.timer)" in body and "state.due" in body and "schedule(" in body
    assert "/ state.speed" in function(js, "waitForNext")


def test_the_dot_follows_the_speed_and_respects_reduced_motion(css: str, js: str) -> None:
    dots = [d["animation"] for name, d in css_rules(css) if name == ".link[data-flow] .dot"]
    assert dots == ["run-across calc(0.65s / var(--speed, 1)) ease-in-out", "none"]
    reduced = css[css.index("prefers-reduced-motion") :]
    assert ".link[data-flow] .dot { animation: none; }" in reduced
    assert 'byId("stage").style.setProperty("--speed"' in function(js, "showSpeed")


def test_page_and_script_hold_no_data(html: str, js: str) -> None:
    """Scenario ids, travelers, catalog items, photo credits and amounts come only from the JSON."""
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
    for image in site["images"].values():
        words |= {image[key] for key in ("file", "author", "source_url", "license_url")}
    amounts.discard(0)
    assert len(words) > 40 and len(amounts) > 20
    pattern = rf"(?<!\w)(?:{'|'.join(map(re.escape, sorted(words, key=len, reverse=True)))})(?!\w)"
    assert re.findall(pattern, js) == [] and re.findall(pattern, html) == []
    numbers = {int(n.replace(",", "").replace("_", "")) for n in re.findall(r"\d[\d,_]*", js)}
    assert numbers & amounts == set()
    assert not re.search(r"\d\s*(?:ש\"ח|₪)", js + html)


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
