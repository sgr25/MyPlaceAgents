"use strict";

// Replays web/data/site_data.json (SPEC §8). Every name, id and amount comes from that file, and
// all text reaches the page through textContent.

const DATA_URL = "data/site_data.json";

const ACTIONS = {
  propose: { icon: "✎", word: "מציע" },
  veto: { icon: "✕", word: "פוסל" },
  revise: { icon: "↻", word: "מתקן" },
  approve: { icon: "✓", word: "מאשר" },
  escalate: { icon: "?", word: "פונה לאדם" },
};
const AGENT_KINDS = {
  code: "קוד בלבד",
  llm_code: "LLM + קוד",
  code_llm_narrative: "קוד + LLM לניסוח",
};
const SEGMENTS = {
  code: "עובדות מקוד",
  model: "נוסח המודל, כפי שנכתב",
  mixed: "נוסח המודל, עם השלמות מקוד",
};
const COSTS = {
  transport: "תחבורה",
  lodging: "לינה",
  activities: "פעילויות",
  documents: "מסמכים",
  local_transport: "תחבורה מקומית",
};
const CATEGORIES = {
  nature: "טבע",
  culture: "תרבות",
  food: "אוכל",
  nightlife: "חיי לילה",
  relax: "מנוחה",
};
const DIETS = { vegetarian: "אוכל צמחוני" };
const ROOMS = { single: "חדר יחיד", double: "חדר זוגי" };
const RESULTS = {
  solved: { icon: "✓", word: "נפתר" },
  reduced: { icon: "↓", word: "הופחת, לא נפתר" },
  not_solved: { icon: "✕", word: "לא נפתר" },
};
const HUB = "travel_agent";
// Relaxing this rule leaves a traveler without a valid document, so nothing can be booked yet.
const DOCUMENT_RULE = "passport";

// Reading time of a step while playing, in milliseconds.
const PLAY = { base: 2200, perCharacter: 22, longest: 9500 };

const state = { site: null, scenario: null, index: 0, timer: null };

// --- small helpers ---

const byId = (id) => document.getElementById(id);

function text(tag, className, value) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  // An id such as A-1 next to a number would pull the number into its own left-to-right run,
  // so every Latin word is isolated.
  for (const part of value.split(/([A-Za-z]\w*(?:[-.]\w+)*)/)) {
    const piece = document.createElement(/^[A-Za-z]/.test(part) ? "bdi" : "span");
    piece.textContent = part;
    if (part) node.append(piece);
  }
  return node;
}

function box(tag, className, ...children) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  node.append(...children.filter(Boolean));
  return node;
}

function ltr(tag, className, value) {
  const node = text(tag, className, value);
  node.dir = "ltr";
  return node;
}

function icon(value) {
  const node = text("span", "icon", value);
  node.setAttribute("aria-hidden", "true");
  return node;
}

// A return by the hub is logged as `revise`, but the one who corrects is its target.
function wordOf(step) {
  return step.target_agents.length ? "מחזיר לתיקון" : ACTIONS[step.action].word;
}

function chip(step) {
  const node = box("span", "chip", icon(ACTIONS[step.action].icon), text("span", "", wordOf(step)));
  node.dataset.action = step.action;
  return node;
}

// A no-break space keeps the currency next to its number.
const NO_BREAK = "\u00a0";
const money = (amount) => `${amount.toLocaleString("en-US")}${NO_BREAK}ש"ח`;

function day(iso, options) {
  const format = new Intl.DateTimeFormat("he-IL", { timeZone: "UTC", ...options });
  return format.format(new Date(`${iso}T00:00:00Z`));
}
const shortDate = (iso) => day(iso, { day: "numeric", month: "numeric" });
const weekday = (iso) => day(iso, { weekday: "long" });

const agentOf = (id) => state.site.agents.find((agent) => agent.id === id);
const nameOf = (id) => state.scenario.travelers.find((person) => person.id === id).name;
const namesOf = (ids) => ids.map(nameOf).join(", ");
const cityOf = (id) => state.site.catalog.destinations[id].name;

// --- the top of the page ---

function photo(image) {
  const node = document.createElement("img");
  node.src = image.file;
  node.alt = image.alt_he;
  return node;
}

function renderFrame() {
  const { meta, images } = state.site;
  byId("recording").textContent = meta.recording_note_he;
  byId("credit").textContent = `המודל: ${meta.model}`;
  byId("foot-credit").textContent = meta.copyright;
  byId("repo").href = meta.repo_url;
  byId("hero-photo").replaceChildren(photo(images.hero));

  const link = (label, address) => {
    const node = box("a", "", label);
    node.href = address;
    return node;
  };
  byId("photos").replaceChildren(...Object.values(images).map((image) => box("li", "",
    text("strong", "", image.alt_he),
    box("p", "", text("span", "", "צילום: "), ltr("bdi", "", image.author)),
    box("p", "", link(text("span", "", "דף המקור"), image.source_url), text("span", "", " · רישיון "),
      link(ltr("bdi", "", image.license), image.license_url)),
    text("p", "about", `שינויים: ${image.changes_he}`))));
}

// What the plan has to respect for this traveler, in the scenario on the screen.
function demandsOf(person) {
  const barred = state.scenario.blocked_destinations
    .filter((found) => found.reasons_he.some((reason) => reason.includes(person.name)))
    .map((found) => cityOf(found.destination));
  return [
    person.max_steps !== null && `עד ${person.max_steps} מדרגות`,
    person.dietary && DIETS[person.dietary],
    person.personal_budget_ils !== null && `תקרה אישית: ${money(person.personal_budget_ils)}`,
    person.wishes.length > 0 && `רוצה ${person.wishes.join(" וגם ")}`,
    barred.length > 0 && `חלק מהסיבה לחסימה של ${barred.join(", ")}`,
  ].filter(Boolean);
}

function renderTravelers() {
  const { title_he: title, travelers } = state.scenario;
  byId("travelers-note").textContent = `כפי שהוגדרו ב${title}`;
  byId("travelers").replaceChildren(...travelers.map((person) => {
    const initial = text("span", "initial", person.name.slice(0, 1));
    initial.setAttribute("aria-hidden", "true");
    const expires = day(person.passport_expires, { day: "numeric", month: "numeric", year: "numeric" });
    return box("li", "", initial, box("div", "",
      text("h3", "", person.name),
      box("ul", "", ...demandsOf(person).map((demand) => text("li", "", demand))),
      text("p", "about", `דרכון בתוקף עד ${expires}`)));
  }));
}

function tag(name, symbol, word) {
  return box("span", name, icon(symbol), text("span", "", word));
}

function renderChallenges() {
  const { images, scenarios } = state.site;
  byId("scenarios").replaceChildren(...scenarios.map((scenario) => {
    const { dates, plans } = scenario;
    const solved = scenario.status === "feasible";
    const status = tag("status", solved ? "✓" : "?", solved ? "אושר" : "נדרשת החלטת אדם");
    status.dataset.status = scenario.status;
    const button = text("button", "scenario", scenario.title_he);
    button.type = "button";
    button.addEventListener("click", () => {
      if (scenario !== state.scenario) open(scenario);
      byId("room-title").focus({ preventScroll: true });
      byId("room").scrollIntoView();
    });
    const cities = plans.map((plan) => cityOf(plan.destination)).join(", ");
    return box("li", "challenge",
      box("div", "pictures", ...plans.map((plan) => photo(images[plan.destination]))),
      box("div", "challenge-text",
        text("p", "about", solved ? `היעד שנבחר: ${cities}` : `חלופות: ${cities}`),
        box("h3", "", button),
        text("p", "story", scenario.story_he),
        text("p", "about",
          `${shortDate(dates.start)} עד ${shortDate(dates.end)} · תקציב ${money(scenario.group_budget_ils)}`),
        box("p", "scenario-tags", status,
          scenario.has_veto && tag("had-veto", "✕", "הייתה פסילה"))));
  }));
}

function markScenario() {
  [...byId("scenarios").querySelectorAll("button")].forEach((button, position) => {
    const current = state.site.scenarios[position] === state.scenario;
    button.closest(".challenge").classList.toggle("current", current);
    if (current) button.setAttribute("aria-current", "true");
    else button.removeAttribute("aria-current");
  });
}

// --- the stage ---

function renderStage() {
  const nodes = state.site.agents.map((agent) => {
    const node = box("div", "agent",
      text("strong", "agent-name", agent.name_he),
      ltr("span", "agent-id", agent.id),
      text("span", "agent-kind", AGENT_KINDS[agent.kind]),
      box("span", "agent-action"));
    node.dataset.agent = agent.id;
    node.dataset.kind = agent.kind;
    node.title = agent.role_he;
    return node;
  });
  const links = state.site.agents.filter((agent) => agent.id !== HUB).map((agent) => {
    const link = box("div", "link", box("span", "dot"));
    link.dataset.link = agent.id;
    link.setAttribute("aria-hidden", "true");
    return link;
  });
  byId("stage").replaceChildren(...nodes, ...links);
}

function showOnStage(step) {
  for (const node of byId("stage").querySelectorAll("[data-agent]")) {
    const active = node.dataset.agent === step.agent;
    const target = step.target_agents.includes(node.dataset.agent);
    node.classList.toggle("active", active);
    node.classList.toggle("target", target);
    if (active || target) node.dataset.action = step.action;
    else delete node.dataset.action;
    const label = node.querySelector(".agent-action");
    if (active) label.replaceChildren(chip(step));
    else label.replaceChildren(...(target ? [text("span", "receives", "מקבל לתיקון")] : []));
  }
  for (const link of byId("stage").querySelectorAll("[data-link]")) {
    delete link.dataset.flow;
    delete link.dataset.action;
    const agent = link.dataset.link;
    const flow = step.agent === agent ? "in" : step.target_agents.includes(agent) ? "out" : null;
    if (!flow) continue;
    void link.offsetWidth; // restarts the animation when the same link is used twice in a row
    link.dataset.flow = flow;
    link.dataset.action = step.action;
  }
}

// --- the step card ---

// The round restarts in every alternative, so it is shown only next to its phase.
function placeOf(step, total) {
  const { kind, label_he: label } = step.phase;
  const parts = [`צעד ${step.step} מתוך ${total}`];
  if (kind !== "planning") parts.push(label);
  if (kind === "planning" || kind === "alternative") parts.push(`סבב ${step.round}`);
  return parts.join(" · ");
}

function showCard(step) {
  const { trace_steps: steps } = state.scenario;
  const agent = agentOf(step.agent);
  const card = byId("step");
  card.dataset.action = step.action;

  const segments = step.segments.map((segment, position) => {
    // The label that opens the next segment is already its heading.
    const last = position === step.segments.length - 1;
    const shown = last ? segment.text : segment.text.replace(/[^.]*:\s*$/, "");
    const node = box("div", "segment",
      text("h4", "", SEGMENTS[segment.kind]), text("p", "", shown.trim()));
    node.dataset.kind = segment.kind;
    return node;
  });

  card.replaceChildren(
    box("header", "",
      text("p", "step-count", placeOf(step, steps.length)),
      box("h3", "", text("span", "", agent.name_he), chip(step))),
    ...segments,
  );
}

// --- the timeline and the controls ---

function renderTimeline() {
  const phases = [];
  state.scenario.trace_steps.forEach((step, index) => {
    const button = box("button", "moment",
      box("span", "moment-mark", icon(ACTIONS[step.action].icon), text("span", "", String(step.step))),
      text("span", "moment-agent", agentOf(step.agent).name_he),
      text("span", "moment-word", wordOf(step)));
    button.type = "button";
    button.dataset.action = step.action;
    button.addEventListener("click", () => { stop(); show(index); });
    const { label_he: label } = step.phase;
    if (phases.at(-1)?.label !== label) phases.push({ label, moments: [] });
    phases.at(-1).moments.push(box("li", "", button));
  });

  const grouped = phases.length > 1;
  const timeline = byId("timeline");
  timeline.classList.toggle("grouped", grouped);
  if (!grouped) {
    timeline.replaceChildren(...phases[0].moments);
    return;
  }
  timeline.replaceChildren(...phases.map(({ label, moments }) => {
    const node = box("li", "phase", text("p", "phase-name", label), box("ol", "", ...moments));
    node.style.setProperty("--count", String(moments.length));
    return node;
  }));
}

function show(index) {
  const steps = state.scenario.trace_steps;
  state.index = Math.max(0, Math.min(index, steps.length - 1));
  const step = steps[state.index];
  showOnStage(step);
  showCard(step);
  [...byId("timeline").querySelectorAll("button")].forEach((button, position) => {
    button.classList.toggle("done", position < state.index);
    if (position === state.index) button.setAttribute("aria-current", "step");
    else button.removeAttribute("aria-current");
  });
  // aria-disabled keeps the focus on the button at both ends.
  byId("back").setAttribute("aria-disabled", String(state.index === 0));
  byId("forward").setAttribute("aria-disabled", String(atEnd()));
  showPlay();
}

const atEnd = () => state.index === state.scenario.trace_steps.length - 1;

function showPlay() {
  const playing = state.timer !== null;
  const label = playing ? "עצור" : atEnd() ? "נגן מההתחלה" : "נגן";
  byId("play").replaceChildren(icon(playing ? "❚❚" : "◀"), text("span", "", label));
}

function waitForNext() {
  const length = state.scenario.trace_steps[state.index].segments
    .reduce((sum, segment) => sum + segment.text.length, 0);
  const delay = Math.min(PLAY.base + length * PLAY.perCharacter, PLAY.longest);
  state.timer = setTimeout(() => {
    state.timer = null;
    move(1, true);
  }, delay);
}

function move(by, playing) {
  if (!playing) stop();
  show(state.index + by);
  if (playing && !atEnd()) waitForNext();
  showPlay();
}

function stop() {
  clearTimeout(state.timer);
  state.timer = null;
  showPlay();
}

function toggle() {
  if (state.timer !== null) {
    stop();
    return;
  }
  if (atEnd()) show(0);
  waitForNext();
  showPlay();
}

function onKey(event) {
  if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
  if (event.key === " ") {
    // On a button or a link the browser already does what the focused element says.
    if (event.target.closest("button, a, summary")) return;
    event.preventDefault();
    if (!event.repeat) toggle();
  } else if (event.key === "ArrowLeft") {
    event.preventDefault();
    move(1);
  } else if (event.key === "ArrowRight") {
    event.preventDefault();
    move(-1);
  }
}

// --- the result ---

function panel(title, className, ...children) {
  return box("section", `panel ${className}`, text("h3", "", title), ...children);
}

// Rides and check-in of one day, each with the time that places it in the day.
function renderTravel(plan, iso) {
  const { transport, hotels } = state.site.catalog;
  const rows = plan.transport.filter((booking) => booking.date === iso).map((booking) => {
    const ride = transport[booking.transport_id];
    const row = box("li", "travel",
      ltr("span", "time", `${ride.depart}–${ride.arrive}`),
      box("div", "",
        text("strong", "", ride.name),
        booking.traveler_ids.length < plan.traveler_ids.length
          && text("p", "who", namesOf(booking.traveler_ids))));
    return { at: ride.depart, row };
  });
  const arrival = rows.map((entry) => entry.at).sort().pop() ?? "";
  const checkIns = plan.lodging.filter((stay) => stay.check_in === iso).map((stay) => {
    const hotel = hotels[stay.hotel_id];
    const rooms = stay.rooms.map((room) => `${ROOMS[room.room_type]}: ${namesOf(room.traveler_ids)}`);
    const row = box("li", "travel",
      text("span", "time", "לינה"),
      box("div", "",
        text("strong", "", hotel.name),
        text("p", "note", hotel.notes),
        ...rooms.map((room) => text("p", "who", room))));
    return { at: arrival, row };
  });
  return [...rows, ...checkIns];
}

function renderActivity(plan, item) {
  const activity = state.site.catalog.activities[item.activity_id];
  const missing = plan.traveler_ids.filter((id) => !item.traveler_ids.includes(id));
  return box("li", "activity",
    ltr("span", "time", `${item.start}–${item.end}`),
    box("div", "",
      box("p", "activity-name",
        text("strong", "", activity.name),
        text("span", "category", CATEGORIES[activity.category] ?? activity.category)),
      text("p", "price", `${money(activity.price_pp)} לאדם`),
      activity.notes && text("p", "note", `הערת הקטלוג: ${activity.notes}`),
      text("p", "who", missing.length ? `משתתפים: ${namesOf(item.traveler_ids)}` : "כולם משתתפים"),
      missing.length > 0 && text("p", "missing", `לא משתתפים: ${namesOf(missing)}`)));
}

function renderFree(free) {
  return box("li", "free",
    free.end ? ltr("span", "time", `${free.start}–${free.end}`) : text("span", "time", `מ-${free.start}`),
    text("p", "", "זמן חופשי"));
}

function daysOf(plan) {
  const dates = plan.days.map((entry) => {
    const busy = new Set(entry.items.flatMap((item) => item.traveler_ids));
    const idle = plan.traveler_ids.filter((id) => !busy.has(id));
    return box("li", "day",
      text("h4", "", `${weekday(entry.date)}, ${shortDate(entry.date)}`),
      box("ul", "", ...[
        ...renderTravel(plan, entry.date),
        ...entry.items.map((item) => ({ at: item.start, row: renderActivity(plan, item) })),
        ...plan.free_time.filter((free) => free.date === entry.date)
          .map((free) => ({ at: free.start, row: renderFree(free) })),
      ].sort((a, b) => a.at.localeCompare(b.at)).map((entryRow) => entryRow.row)),
      idle.length > 0 && text("p", "idle", busy.size
        ? `בלי פעילות ביום הזה: ${namesOf(idle)}`
        : "בלי פעילות ביום הזה לאף אחד"));
  });
  return box("div", "days", box("ol", "", ...dates),
    text("p", "free-note", state.site.meta.free_time_note_he));
}

function bar(amount, scale, over, mark) {
  const fill = box("span", over ? "fill over" : "fill");
  fill.style.setProperty("--size", `${Math.min(100, (100 * amount) / scale)}%`);
  const track = box("span", "track", fill);
  if (mark) {
    const tick = box("span", "tick");
    tick.style.setProperty("--at", `${Math.min(100, (100 * mark) / scale)}%`);
    track.append(tick);
  }
  track.setAttribute("aria-hidden", "true");
  return track;
}

function remaining(amount) {
  return amount < 0 ? `חריגה של ${money(-amount)}` : `נשארו ${money(amount)}`;
}

// What remains, or by how much it is exceeded: the group and everyone with a personal cap.
function headlineOf({ budget }) {
  const left = (who, amount) => box("li", amount < 0 ? "over" : "",
    text("span", "", who), text("strong", "", remaining(amount)));
  return box("ul", "headline",
    left("תקציב הקבוצה", budget.remaining_group_ils),
    ...budget.per_traveler.filter((person) => person.cap_ils !== null).map((person) =>
      left(`התקרה האישית של ${nameOf(person.traveler_id)}`, person.remaining_ils)));
}

function budgetOf(plan) {
  const { group_budget_ils: limit } = state.scenario;
  const { budget } = plan;
  const scale = Math.max(...budget.per_traveler.flatMap((p) => [p.cost_ils, p.cap_ils ?? 0]));

  const categories = Object.entries(budget.by_category).map(([key, amount]) =>
    box("div", "", text("dt", "", COSTS[key]), text("dd", "", money(amount))));

  const people = budget.per_traveler.map((person) => {
    const capped = person.cap_ils !== null;
    return box("li", capped ? "person capped" : "person",
      text("strong", "", nameOf(person.traveler_id)),
      text("span", "cost", money(person.cost_ils)),
      bar(person.cost_ils, scale, capped && person.remaining_ils < 0, person.cap_ils),
      text("p", "", capped
        ? `תקרה אישית ${money(person.cap_ils)}. ${remaining(person.remaining_ils)}`
        : "בלי תקרה אישית"));
  });

  return box("div", "budget money",
    box("div", "group",
      box("p", "", text("strong", "total", money(budget.total)),
        text("span", "", `מתוך ${money(limit)} לקבוצה`)),
      bar(budget.total, limit, budget.remaining_group_ils < 0),
      box("dl", "", ...categories)),
    box("div", "", text("h4", "", "עלות לכל מטייל"),
      box("ul", "people", ...people)));
}

function tradeoffsOf(plan) {
  return box("ul", "tradeoffs", ...plan.tradeoffs.map((entry) =>
    box("li", "",
      text("p", "about", entry.traveler_id ? nameOf(entry.traveler_id) : "כל הקבוצה"),
      text("strong", "", entry.issue),
      text("p", "", entry.decision),
      text("p", "why", entry.reason))));
}

function renderBlocked() {
  if (!state.scenario.blocked_destinations.length) return null;
  return panel("יעדים שנחסמו לפני התכנון", "blocked",
    box("ul", "", ...state.scenario.blocked_destinations.map((found) =>
      box("li", "",
        box("strong", "", icon("✕"), text("span", "", cityOf(found.destination))),
        ...found.reasons_he.map((reason) => text("p", "", reason))))));
}

function renderGaps() {
  const { known_gaps: gaps } = state.scenario;
  const list = (found) => box("ul", "", ...found.map((gap) => box("li", "",
    gap.step !== null && text("p", "about", `צעד ${gap.step} ביומן`),
    ...gap.text_he.split("\n").map((line) => text("p", "", line)))));
  const ofPlan = gaps.filter((gap) => gap.kind === "plan");
  const ofWording = gaps.filter((gap) => gap.kind === "trace");
  return panel("פערים ומגבלות מתועדים", "gaps",
    text("p", "intro", "מה שמצאנו בקריאה אנושית אחרי ההרצה, כפי שכתוב במסמכי ההגשה."),
    list(ofPlan),
    ofWording.length > 0 && box("details", "",
      text("summary", "", `הערות קריאה על נוסח המודל ביומן (${ofWording.length})`),
      list(ofWording)));
}

// --- the alternatives of a scenario with no solution ---

function more(title, content) {
  return box("details", "more", text("summary", "", title), content);
}

function renderQuestion() {
  const { question_for_human: question } = state.scenario;
  return panel("השאלה למארגנ/ת הטיול", "question",
    text("p", "", question), text("p", "note", SEGMENTS.mixed));
}

function renderAlternative(plan, position) {
  const blocked = state.scenario.blocked_destinations
    .find((found) => found.destination === plan.destination);
  const undocumented = plan.relaxes.includes(DOCUMENT_RULE);
  return box("li", undocumented ? "alternative undocumented" : "alternative",
    box("header", "",
      text("p", "about", `חלופה ${position + 1}`),
      text("h4", "", cityOf(plan.destination)),
      text("p", "released", `משחררת: ${plan.relaxes_he.join(", ")}`)),
    undocumented && box("p", "warning", icon("⚠"),
      text("span", "", " החלטת ניהול, לא תוכנית מוכנה להזמנה")),
    box("div", "reason",
      text("p", "about", "מה חסם את היעד"),
      ...blocked.reasons_he.map((reason) => text("p", "", reason))),
    text("p", "total", money(plan.budget.total)),
    headlineOf(plan),
    more("לוח הימים", daysOf(plan)),
    more("פירוט התקציב", budgetOf(plan)),
    more(`פשרות (${plan.tradeoffs.length})`, tradeoffsOf(plan)));
}

// --- Stage 1 against the team ---

function renderComparison() {
  const { stage1_comparison: found } = state.scenario;
  if (!found.length) return null;
  const figure = (who, value) =>
    box("div", "figure", text("dt", "", who), text("dd", "", value.toLocaleString("en-US")));
  return panel("סוכן יחיד מול צוות", "comparison",
    text("p", "intro", "ריצה אחת של סוכן יחיד (שלב 1) מול ריצה אחת של הצוות, באותו מדד. זו לא טענה סטטיסטית."),
    box("ul", "", ...found.map((entry) => {
      const result = box("span", "outcome",
        icon(RESULTS[entry.result].icon), text("span", "", RESULTS[entry.result].word));
      result.dataset.result = entry.result;
      return box("li", "",
        box("div", "failure",
          text("h4", "", entry.title_he),
          text("p", "", entry.what_happened_he),
          text("p", "about", `ציטוט מהפלט של הסוכן היחיד, ריצה ${entry.run}`),
          ...entry.quotes.map((quote) => {
            const node = document.createElement("pre");
            node.dir = "ltr";
            node.textContent = quote;
            return node;
          })),
        box("div", "measure",
          result,
          box("dl", "", figure("סוכן יחיד", entry.stage1_value), figure("הצוות", entry.team_value)),
          text("p", "", `מה נספר: ${entry.measure_he}`)));
    })));
}

// --- the whole result ---

function renderResult() {
  const { dates, plans, status, trace_steps: steps } = state.scenario;
  const range = text("span", "", `${shortDate(dates.start)} עד ${shortDate(dates.end)}`);
  let parts;
  if (status === "infeasible") {
    parts = [
      box("p", "summary", text("strong", "", "אין יעד שעומד בכל הדרישות"), range),
      renderBlocked(),
      renderQuestion(),
      panel("החלופות", "alternatives", box("ol", "", ...plans.map(renderAlternative))),
    ];
  } else {
    const [plan] = plans;
    parts = [
      box("p", "summary", text("strong", "", cityOf(plan.destination)), range,
        text("span", "", `אושר בסבב ${steps.at(-1).round}`)),
      panel("לוח הימים", "", daysOf(plan)),
      panel("תקציב", "", headlineOf(plan), budgetOf(plan)),
      panel("פשרות", "", tradeoffsOf(plan)),
      renderBlocked(),
    ];
  }
  byId("result").replaceChildren(
    ...[...parts, renderComparison(), renderGaps()].filter(Boolean));
}

// --- start ---

function open(scenario) {
  clearTimeout(state.timer);
  state.timer = null;
  state.scenario = scenario;
  markScenario();
  renderTravelers();
  byId("room-title").textContent = scenario.title_he;
  byId("room-story").textContent = scenario.story_he;
  renderTimeline();
  renderResult();
  show(0);
}

async function start() {
  try {
    const response = await fetch(DATA_URL);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    state.site = await response.json();
    const { meta, scenarios } = state.site;
    renderFrame();
    renderChallenges();
    renderStage();
    open(scenarios.find((scenario) => scenario.id === meta.default_scenario_id));
  } catch (error) {
    byId("notice").classList.add("failed");
    byId("notice-detail").textContent = `פרטי השגיאה: ${error.message}`;
    return;
  }
  byId("play").addEventListener("click", toggle);
  byId("back").addEventListener("click", () => move(-1));
  byId("forward").addEventListener("click", () => move(1));
  document.addEventListener("keydown", onKey);
  byId("notice").hidden = true;
  byId("main").hidden = false;
  byId("cta").hidden = false;
}

start();
