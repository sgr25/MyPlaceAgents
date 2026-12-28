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
const CHANGES = {
  removed: { icon: "−", word: "הוסרה" },
  added: { icon: "+", word: "נוספה" },
  changed: { icon: "↔", word: "השתנתה" },
};
// The tabs of a result, in order. The ids are also used in the address (SPEC §8).
const TABS = {
  route: "מסלול",
  budget: "תקציב",
  tradeoffs: "פשרות ויעדים שנחסמו",
  changes: "מה השתנה אחרי הפסילה",
};
const HUB = "travel_agent";
// Relaxing this rule leaves a traveler without a valid document, so nothing can be booked yet.
const DOCUMENT_RULE = "passport";

// How long a step stays while playing at 1×, in seconds.
const PLAY = { base: 1.8, perCharacter: 0.004, longest: 3.2 };
const LONG_ACTIONS = ["veto", "escalate"];
const SPEEDS = [1, 1.5, 2];

// `due` is when the running timer ends. `traveler` filters the schedules, and `schedules` are the
// ones on the screen.
const state = {
  site: null, scenario: null, index: 0, timer: null, due: 0, speed: SPEEDS[0],
  tab: null, traveler: null, schedules: [],
};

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
      if (scenario !== state.scenario) {
        open(scenario);
        history.pushState(null, "", `#${scenario.id}`);
      }
      goToRoom();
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

function goToRoom() {
  byId("room-title").focus({ preventScroll: true });
  byId("room").scrollIntoView();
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
  byId("stage").dataset.action = step.action;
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

  card.scrollTop = 0;
  card.replaceChildren(
    box("header", "",
      box("h3", "", text("span", "", agent.name_he), chip(step),
        text("span", "step-count", placeOf(step, steps.length))),
      text("p", "about", agent.role_he)),
    ...segments,
  );
  // A long text scrolls inside the card, also with the keyboard.
  if (card.scrollHeight > card.clientHeight) card.tabIndex = 0;
  else card.removeAttribute("tabindex");
}

// --- the timeline and the controls ---

function renderTimeline() {
  const phases = [];
  state.scenario.trace_steps.forEach((step, index) => {
    const button = box("button", "moment",
      box("span", "moment-mark", icon(ACTIONS[step.action].icon), text("span", "", String(step.step)),
        text("span", "moment-word", wordOf(step))),
      text("span", "moment-agent", agentOf(step.agent).name_he));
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

function readingTime(step) {
  if (LONG_ACTIONS.includes(step.action)) return PLAY.longest;
  const length = step.segments.reduce((sum, segment) => sum + segment.text.length, 0);
  return Math.min(PLAY.base + length * PLAY.perCharacter, PLAY.longest);
}

function waitForNext() {
  schedule(readingTime(state.scenario.trace_steps[state.index]) * 1000 / state.speed);
}

function schedule(delay) {
  state.due = performance.now() + delay;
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
  if (atEnd()) {
    show(0);
    waitForNext();
    showPlay();
  } else {
    move(1, true);
  }
}

function showSpeed() {
  const button = byId("speed");
  button.textContent = `${state.speed}×`;
  button.setAttribute("aria-label", `מהירות הניגון ${state.speed}×`);
  byId("stage").style.setProperty("--speed", String(state.speed));
}

// While playing, the time that is left is scaled, so the change acts at once.
function changeSpeed() {
  const before = state.speed;
  state.speed = SPEEDS[(SPEEDS.indexOf(before) + 1) % SPEEDS.length];
  showSpeed();
  if (state.timer === null) return;
  clearTimeout(state.timer);
  schedule(Math.max(0, state.due - performance.now()) * before / state.speed);
}

function onKey(event) {
  if (event.defaultPrevented || event.target.closest("#result")) return;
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
function renderTravel(plan, iso, traveler) {
  const joins = (ids) => !traveler || ids.includes(traveler);
  const { transport, hotels } = state.site.catalog;
  const rides = plan.transport
    .filter((booking) => booking.date === iso && joins(booking.traveler_ids));
  const rows = rides.map((booking) => {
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
    const rooms = stay.rooms.filter((room) => joins(room.traveler_ids))
      .map((room) => `${ROOMS[room.room_type]}: ${namesOf(room.traveler_ids)}`);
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

function absenceOf(plan, date, item, traveler) {
  return plan.absences.find((entry) => entry.date === date && entry.activity_id === item.activity_id
    && entry.start === item.start && entry.traveler_id === traveler);
}

// Without a reason in the data the line only says who is missing.
function missingLine(absence, name) {
  const { reason } = absence;
  return reason === null ? name : `${name}: ${reason.text_he}`;
}

function renderActivity(plan, date, item) {
  const activity = state.site.catalog.activities[item.activity_id];
  const time = ltr("span", "time", `${item.start}–${item.end}`);
  const { traveler } = state;
  if (traveler && !item.traveler_ids.includes(traveler)) {
    return box("li", "activity skipped", time, box("div", "",
      text("p", "", activity.name),
      text("p", "missing",
        missingLine(absenceOf(plan, date, item, traveler), `בלי ${nameOf(traveler)}`))));
  }
  const missing = plan.traveler_ids.filter((id) => !item.traveler_ids.includes(id));
  return box("li", "activity", time,
    box("div", "",
      box("p", "activity-name",
        text("strong", "", activity.name),
        text("span", "category", CATEGORIES[activity.category] ?? activity.category)),
      text("p", "price", `${money(activity.price_pp)} לאדם`),
      activity.notes && text("p", "note", `הערת הקטלוג: ${activity.notes}`),
      text("p", "who", missing.length ? `משתתפים: ${namesOf(item.traveler_ids)}` : "כולם משתתפים"),
      missing.length > 0 && box("div", "missing",
        text("p", "", "לא משתתפים:"),
        box("ul", "reasons", ...missing.map((id) =>
          text("li", "", missingLine(absenceOf(plan, date, item, id), nameOf(id))))))));
}

function renderFree(free) {
  return box("li", "free",
    free.end ? ltr("span", "time", `${free.start}–${free.end}`) : text("span", "time", `מ-${free.start}`),
    text("p", "", "זמן חופשי"));
}

// One day of the plan, or all of them when `date` is null.
function scheduleOf(plan, date) {
  const { traveler } = state;
  const shown = plan.days.filter((entry) => date === null || entry.date === date);
  const dates = shown.map((entry) => {
    const busy = new Set(entry.items.flatMap((item) => item.traveler_ids));
    const idle = plan.traveler_ids
      .filter((id) => !busy.has(id) && (!traveler || id === traveler));
    return box("li", "day",
      text("h4", "", `${weekday(entry.date)}, ${shortDate(entry.date)}`),
      box("ul", "", ...[
        ...renderTravel(plan, entry.date, traveler),
        ...entry.items.map((item) => ({ at: item.start, row: renderActivity(plan, entry.date, item) })),
        ...plan.free_time.filter((free) => free.date === entry.date)
          .map((free) => ({ at: free.start, row: renderFree(free) })),
      ].sort((a, b) => a.at.localeCompare(b.at)).map((entryRow) => entryRow.row)),
      idle.length > 0 && text("p", "idle", busy.size
        ? `בלי פעילות ביום הזה: ${namesOf(idle)}`
        : "בלי פעילות ביום הזה לאף אחד"));
  });
  return [box("ol", "", ...dates), text("p", "free-note", state.site.meta.free_time_note_he)];
}

function activityCount(entry) {
  const { traveler } = state;
  const count = entry.items
    .filter((item) => !traveler || item.traveler_ids.includes(traveler)).length;
  if (!count) return "בלי פעילות";
  return count === 1 ? "פעילות אחת" : `${count} פעילויות`;
}

function drawSchedule(schedule) {
  const { node, plan, picker } = schedule;
  node.replaceChildren(...scheduleOf(plan, schedule.date));
  if (!picker) return;
  for (const { button, entry, count } of picker) {
    button.setAttribute("aria-pressed", String(schedule.date === (entry?.date ?? null)));
    if (entry) count.textContent = activityCount(entry);
  }
}

function daysOf(plan) {
  const schedule = { node: box("div", "days"), plan, date: null, picker: null };
  state.schedules.push(schedule);
  drawSchedule(schedule);
  return schedule.node;
}

// The days of the trip in their order, one open at a time. They stay the same when the filter changes.
function renderDayPicker(plan) {
  const schedule = { node: box("div", "days"), plan, date: plan.days[0].date };
  schedule.picker = [...plan.days, null].map((entry) => {
    const count = text("span", "day-count", "");
    const label = entry
      ? `${weekday(entry.date).replace(/^יום /, "")} · ${shortDate(entry.date)}`
      : "כל הימים";
    const button = box("button", "day-choice", text("strong", "", label), entry && count);
    button.type = "button";
    button.addEventListener("click", () => {
      schedule.date = entry?.date ?? null;
      drawSchedule(schedule);
    });
    return { button, entry, count };
  });
  const group = box("div", "day-picker", ...schedule.picker.map(({ button }) => button));
  group.setAttribute("role", "group");
  group.setAttribute("aria-label", "בחירת יום");
  state.schedules.push(schedule);
  drawSchedule(schedule);
  return [group, schedule.node];
}

// The schedule of everyone or of one traveler. It changes every schedule on the screen.
function renderFilter() {
  const choices = [{ id: null, name: "כולם" }, ...state.scenario.travelers];
  const buttons = choices.map(({ id, name }) => {
    const button = text("button", "choice", name);
    button.type = "button";
    button.setAttribute("aria-pressed", String(id === state.traveler));
    button.addEventListener("click", () => {
      state.traveler = id;
      buttons.forEach((other) => other.setAttribute("aria-pressed", String(other === button)));
      for (const schedule of state.schedules) {
        drawSchedule(schedule);
        // In an alternative the schedule starts closed, and the choice would show nothing.
        const closed = id && schedule.node.closest("details:not([open])");
        if (closed) closed.open = true;
      }
    });
    return button;
  });
  const group = box("div", "filter", text("span", "about", "לוח הימים של:"), ...buttons);
  group.setAttribute("role", "group");
  group.setAttribute("aria-label", "סינון לוח הימים לפי מטייל");
  return group;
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

function gapsOfPlan() {
  return state.scenario.known_gaps.filter((gap) => gap.kind === "plan");
}

function renderGaps() {
  return panel("פערים ומגבלות מתועדים", "gaps",
    text("p", "intro", "מה שמצאנו בקריאה אנושית אחרי ההרצה, כפי שכתוב במסמכי ההגשה."),
    box("ul", "", ...gapsOfPlan().map((gap) => box("li", "",
      ...gap.text_he.split("\n").map((line) => text("p", "", line))))));
}

// --- what changed after a veto ---

function costRow(name, before, after) {
  const difference = after - before;
  const sign = difference > 0 ? "+" : difference < 0 ? "−" : "";
  const who = text("th", "", name);
  who.scope = "row";
  return box("tr", "", who, text("td", "", money(before)), text("td", "", money(after)),
    box("td", "", ltr("bdi", "", `${sign}${Math.abs(difference).toLocaleString("en-US")}`)));
}

function costsOf({ before, after }) {
  const heads = ["", "לפני", "אחרי", "הפרש"].map((name) => {
    const cell = text(name ? "th" : "td", "", name);
    if (name) cell.scope = "col";
    return cell;
  });
  const people = before.per_traveler.map((person) => ({
    person, then: after.per_traveler.find((other) => other.traveler_id === person.traveler_id),
  })).filter(({ person, then }) => person.cost_ils !== then.cost_ils);
  return box("table", "costs",
    box("thead", "", box("tr", "", ...heads)),
    box("tbody", "",
      costRow("כל הקבוצה", before.total, after.total),
      ...people.map(({ person, then }) =>
        costRow(nameOf(person.traveler_id), person.cost_ils, then.cost_ils))));
}

// What is left after the correction, only for a limit that the rejected draft exceeded.
function backInside({ before, after }) {
  const lines = [];
  const add = (who, was, now) => {
    if (was < 0) lines.push(text("p", "", `${who}: ${remaining(was)} לפני, ${remaining(now)} אחרי`));
  };
  add("תקציב הקבוצה", before.remaining_group_ils, after.remaining_group_ils);
  for (const person of before.per_traveler.filter((entry) => entry.cap_ils !== null)) {
    const then = after.per_traveler.find((other) => other.traveler_id === person.traveler_id);
    add(`התקרה האישית של ${nameOf(person.traveler_id)}`, person.remaining_ils, then.remaining_ils);
  }
  return lines;
}

function renderChange({ kind, date, activity_id: id, before, after, left, joined }) {
  const hours = (side) => `${side.start}–${side.end}`;
  const moved = before && after && hours(before) !== hours(after);
  return box("li", "change",
    box("p", "activity-name",
      box("span", "change-kind", icon(CHANGES[kind].icon), text("span", "", CHANGES[kind].word)),
      text("strong", "", state.site.catalog.activities[id].name)),
    box("p", "note", text("span", "", `${weekday(date)}, ${shortDate(date)}, `),
      ltr("bdi", "", hours(before ?? after)),
      moved && text("span", "", " ← "), moved && ltr("bdi", "", hours(after))),
    left.length > 0 && text("p", "", `יצאו: ${namesOf(left)}`),
    joined.length > 0 && text("p", "", `הצטרפו: ${namesOf(joined)}`));
}

function changesOf(plan) {
  return box("div", "revisions", ...plan.revisions.map((revision) => box("div", "revision",
    text("p", "about", `צעד ${revision.veto_step} ביומן, סבב ${revision.round_before}`),
    box("div", "", text("h4", "", "למה נפסל"),
      box("ul", "", ...revision.reasons.map((reason) => text("li", "", reason.text_he)))),
    box("div", "", text("h4", "", "העלות, לפני התיקון ואחריו"), costsOf(revision),
      ...backInside(revision)),
    box("div", "", text("h4", "", "מה השתנה בלוח"),
      box("ul", "changes", ...revision.changes.map(renderChange)),
      text("p", "note", revision.logistics_changed
        ? "השתנו גם היעד, הנוסעים, התחבורה או הלינה."
        : "היעד, הנוסעים, התחבורה והלינה לא השתנו.")),
    text("p", "note", "זו השוואה בין שתי טיוטות. היא לא מסבירה למה המודל בחר דווקא בתיקון הזה."))));
}

// --- the tabs of a result ---

function tabsOf(plan) {
  return Object.keys(TABS).filter((id) => id !== "changes" || plan.revisions.length > 0);
}

function tabLabel(id) {
  const count = gapsOfPlan().length;
  if (id !== "tradeoffs" || !count) return TABS[id];
  return `${TABS[id]} (${count === 1 ? "פער אחד" : `${count} פערים`})`;
}

function showTab(id) {
  state.tab = id;
  for (const tab of byId("result").querySelectorAll(".tab")) {
    const current = tab.dataset.tab === id;
    tab.setAttribute("aria-selected", String(current));
    tab.tabIndex = current ? 0 : -1;
    byId(tab.getAttribute("aria-controls")).hidden = !current;
  }
}

function chooseTab(id) {
  showTab(id);
  history.replaceState(null, "", `#${state.scenario.id}/${id}`);
}

// Right to left: the next tab is on the left.
function onTabKey(event) {
  if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
  const tabs = [...event.currentTarget.children];
  const at = tabs.indexOf(event.target.closest(".tab"));
  const to = {
    ArrowLeft: (at + 1) % tabs.length,
    ArrowRight: (at - 1 + tabs.length) % tabs.length,
    Home: 0,
    End: tabs.length - 1,
  }[event.key];
  if (to === undefined) return;
  event.preventDefault();
  chooseTab(tabs[to].dataset.tab);
  tabs[to].focus();
}

function renderTabs(plan) {
  const contents = {
    route: () => [renderFilter(), panel("לוח הימים", "", ...renderDayPicker(plan))],
    budget: () => [panel("תקציב", "", headlineOf(plan), budgetOf(plan))],
    tradeoffs: () => [renderGaps(), panel("פשרות", "", tradeoffsOf(plan)), renderBlocked()],
    changes: () => [panel("מה השתנה אחרי הפסילה", "", changesOf(plan))],
  };
  const list = box("div", "tabs");
  list.setAttribute("role", "tablist");
  list.setAttribute("aria-label", "חלקי התוצאה");
  list.addEventListener("keydown", onTabKey);
  const panels = tabsOf(plan).map((id) => {
    const tab = text("button", "tab", tabLabel(id));
    tab.type = "button";
    tab.id = `tab-${id}`;
    tab.dataset.tab = id;
    tab.setAttribute("role", "tab");
    tab.setAttribute("aria-controls", `panel-${id}`);
    tab.addEventListener("click", () => chooseTab(id));
    list.append(tab);
    const content = box("div", "tab-panel", ...contents[id]());
    content.id = `panel-${id}`;
    content.tabIndex = 0;
    content.setAttribute("role", "tabpanel");
    content.setAttribute("aria-labelledby", tab.id);
    return content;
  });
  return [list, ...panels];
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
    photo(state.site.images[plan.destination]),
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
    more(`פשרות (${plan.tradeoffs.length})`, tradeoffsOf(plan)),
    plan.revisions.length > 0 && more(TABS.changes, changesOf(plan)));
}

// --- the whole result ---

function renderResult() {
  state.schedules = [];
  state.traveler = null;
  const { dates, plans, status, trace_steps: steps } = state.scenario;
  const range = text("span", "", `${shortDate(dates.start)} עד ${shortDate(dates.end)}`);
  let parts;
  if (status === "infeasible") {
    parts = [
      box("p", "summary", text("strong", "", "אין יעד שעומד בכל הדרישות"), range),
      renderBlocked(),
      renderQuestion(),
      panel("החלופות", "alternatives", renderFilter(), box("ol", "", ...plans.map(renderAlternative))),
      renderGaps(),
    ];
  } else {
    const [plan] = plans;
    parts = [
      box("p", "summary", text("strong", "", cityOf(plan.destination)), range,
        text("span", "", `אושר בסבב ${steps.at(-1).round}`)),
      ...renderTabs(plan),
    ];
  }
  byId("result").replaceChildren(...parts.filter(Boolean));
}

// --- start ---

// Without a tab, or with one that this result does not have, the first one is shown.
function open(scenario, tab) {
  clearTimeout(state.timer);
  state.timer = null;
  state.scenario = scenario;
  markScenario();
  renderTravelers();
  byId("room-title").textContent = scenario.title_he;
  byId("room-story").textContent = scenario.story_he;
  renderTimeline();
  renderResult();
  if (scenario.status === "feasible") {
    const tabs = tabsOf(scenario.plans[0]);
    showTab(tabs.includes(tab) ? tab : tabs[0]);
  }
  show(0);
}

// The address is #<scenario id> or #<scenario id>/<tab>.
function followAddress() {
  const [id, tab] = location.hash.slice(1).split("/");
  const { meta, scenarios } = state.site;
  const linked = scenarios.find((scenario) => scenario.id === id);
  open(linked ?? scenarios.find((scenario) => scenario.id === meta.default_scenario_id), tab);
  return linked && (tab ? byId("result-title") : byId("room"));
}

async function start() {
  let target;
  try {
    const response = await fetch(DATA_URL);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    state.site = await response.json();
    renderFrame();
    renderChallenges();
    renderStage();
    target = followAddress();
  } catch (error) {
    byId("notice").classList.add("failed");
    byId("notice-detail").textContent = `פרטי השגיאה: ${error.message}`;
    return;
  }
  showSpeed();
  byId("play").addEventListener("click", toggle);
  byId("speed").addEventListener("click", changeSpeed);
  byId("back").addEventListener("click", () => move(-1));
  byId("forward").addEventListener("click", () => move(1));
  document.addEventListener("keydown", onKey);
  byId("notice").hidden = true;
  byId("main").hidden = false;
  byId("cta").hidden = false;
  byId("photo-credits").hidden = false;
  byId("cta").addEventListener("click", (event) => {
    event.preventDefault(); // keeps the scenario in the address
    goToRoom();
  });
  target?.scrollIntoView({ behavior: "instant" });
  window.addEventListener("hashchange", () => followAddress()?.scrollIntoView());
}

start();
