// تعديل on the page عرض وطباعة: click a session, see its places, click one. The server judges every place: ecole/moves.py.
"use strict";

const START = "اضغط على حصة لترى أين يمكن نقلها.";
const CHOOSE = "اختر المكان الجديد. للإلغاء اضغط خارج الحصص أو على Esc.";
const WAIT = "انتظر لحظة…";
const IS_LOCKED = "هذه الحصة مثبتة في مكانها. لنقلها اضغط أولا على القفل لإلغاء تثبيتها.";
const LOCK = "تثبيت", UNLOCK = "إلغاء تثبيت";
const GRADES = { good: "ممكن", warning: "ممكن مع تنبيه", no: "غير ممكن" };

let editing = false;
let chosen = null; // the id of the session that he clicked
let busy = false; // one change at a time
const placeOf = new Map(); // a button -> the place that it shows

const paper = place("paper");
const line = text => { if (place("line").textContent !== text) place("line").textContent = text; };
const time = minutes => `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, "0")}`;
const dayName = id => sheetNow().days.find(day => day.id === id)?.name ?? "";

// Every session of the school, also those that are not on this sheet.
function sessionOf(id) {
  for (const { sheet } of itemsOf("groups"))
    for (const day of sheet.days)
      for (const piece of day.pieces)
        if (piece.id === id) return { ...piece, day: day.name, dayId: day.id, title: sheet.title };
}

// After every drawing of the sheet: the state on top, and the buttons on the sessions and days.
function arm() {
  chosen = null;
  placeOf.clear();
  const can = data.made && !isBest && (list === "groups" || list === "teachers");
  const active = editing && can;
  document.body.classList.toggle("editing", active);
  place("edit").hidden = !can;
  place("edit").lastChild.textContent = editing ? "إنهاء التعديل" : "تعديل";
  place("edit").classList.toggle("main", editing);
  place("tools").hidden = place("guide").hidden = !active;
  showState(active);
  if (!active) return;
  const sheet = sheetNow();
  place("undo").disabled = !data.undo;
  line(START);
  for (const item of paper.querySelectorAll("[data-session]")) {
    const id = Number(item.dataset.session);
    const { name, day, start, locked, title } = sessionOf(id);
    const pick = element("button", "pick", "");
    pick.dataset.key = `session-${id}`;
    pick.setAttribute("aria-label", `${name}، ${sheet.axis ? title + "، " : ""}${day} ${time(start)}`);
    pick.onclick = () => press(id, pick);
    item.append(pick, lockButton(`lock-${id}`, locked, name, { session: id }));
  }
  if (sheet.group) {
    const all = sheet.days.map(day => day.pieces.filter(({ type }) => type === "session"));
    sheet.days.forEach((day, index) => {
      if (all[index].length)
        paper.querySelector(`[data-day="${day.id}"] .day`).append(lockButton(`day-${day.id}`,
          all[index].every(({ locked }) => locked), `يوم ${day.name}`, { group: sheet.group, day_id: day.id }));
    });
    const locked = all.flat().every(piece => piece.locked);
    place("lock-all").textContent = `${locked ? "🔓 " + UNLOCK : "🔒 " + LOCK} كل الحصص`;
    place("lock-all").onclick = () => lock({ group: sheet.group }, !locked, "lock-all");
  }
  place("lock-all").hidden = !sheet.group;
  place("exchange").hidden = list !== "teachers";
  reach(paper.querySelector(".pick"));
}

function lockButton(key, locked, name, what) {
  const button = element("button", "lock", locked ? "🔒" : "🔓");
  button.dataset.key = key;
  button.title = `${locked ? UNLOCK : LOCK} ${name}`;
  button.setAttribute("aria-label", button.title);
  button.classList.toggle("on", locked);
  button.onclick = () => lock(what, !locked, key);
  return button;
}

function showState(active) {
  const { broken, problem } = data;
  const box = place("state");
  // Outside of تعديل only what is really wrong takes the room above the sheet.
  box.hidden = Boolean(problem) || !active && !broken.some(({ strict }) => strict);
  box.className = broken.some(({ strict }) => strict) ? "stop" : broken.length ? "warning" : "fine";
  if (!broken.length) return box.replaceChildren(element("p", "", "✓ التوقيت سليم"));
  const links = broken.map(one => {
    const link = element("button", one.strict ? "stop" : "warning", `${one.strict ? "✕" : "!"} ${one.sentence}`);
    link.onclick = () => go(one);
    return link;
  });
  if (links.length === 1) return box.replaceChildren(...links);
  const details = element("details", "", "");
  const all = element("div", "all", "");
  all.append(...links);
  details.append(element("summary", "", `قواعد غير محترمة: ${broken.length}. اضغط لترى القائمة.`), all);
  box.replaceChildren(details);
}

// To the place of a broken rule: a session on the sheet of its group, or the sheet of a teacher.
function go({ session, teacher }) {
  if (session === null)
    choose("teachers", Math.max(itemsOf("teachers").findIndex(({ id }) => id === teacher), 0));
  else showSessions([session]);
}

// On this sheet if they are here, else on the sheet of their group.
function showSessions(ids) {
  const here = () => ids.map(id => paper.querySelector(`[data-session="${id}"]`)).filter(Boolean);
  if (!here().length) {
    const index = itemsOf("groups").findIndex(({ sheet }) =>
      sheet.days.some(day => day.pieces.some(({ id }) => ids.includes(id))));
    if (index >= 0) choose("groups", index);
  }
  const items = here();
  for (const item of items) item.classList.add("marked");
  items[0]?.scrollIntoView({ block: "nearest" });
  items[0]?.querySelector(".pick")?.focus();
}

function cancel() {
  if (chosen === null) return;
  const focused = paper.contains(document.activeElement);
  const before = chosen;
  chosen = null;
  for (const button of placeOf.keys()) button.closest(".session")?.removeAttribute("data-grade");
  placeOf.clear();
  for (const spot of paper.querySelectorAll(".spot")) spot.remove();
  const pick = paper.querySelector(`[data-key="session-${before}"]`);
  pick.removeAttribute("aria-pressed");
  pick.closest(".session").classList.remove("chosen");
  line(START);
  if (focused) pick.focus();
}

function press(id, button) {
  if (busy) return;
  if (chosen === null || !placeOf.has(button) && id !== chosen) return select(id);
  if (id === chosen) return cancel();
  return move(placeOf.get(button));
}

async function select(id) {
  cancel();
  for (const item of paper.querySelectorAll(".marked")) item.classList.remove("marked");
  if (sessionOf(id).locked) return line(IS_LOCKED);
  chosen = id;
  const pick = paper.querySelector(`[data-key="session-${id}"]`);
  pick.setAttribute("aria-pressed", "true");
  pick.closest(".session").classList.add("chosen");
  line(WAIT);
  let places;
  try {
    places = await load(`moves/${id}`);
  } catch (error) {
    if (chosen === id) cancel();
    throw error;
  }
  if (chosen !== id) return; // he has cancelled, or clicked another one
  line(CHOOSE);
  if (sheetNow().axis) return showSpots(places);
  for (const found of places)
    for (const on of found.on) {
      const button = paper.querySelector(`[data-key="session-${on}"]`);
      button.closest(".session").dataset.grade = found.grade;
      placeOf.set(button, found);
    }
}

// The sheet of a shared teacher has only his own sessions: the places are drawn under them, at their time.
function showSpots(places) {
  const [from, to] = sheetNow().axis;
  const { minutes } = sessionOf(chosen);
  places.forEach((found, index) => {
    const next = places[index + 1];
    // Two places can overlap: the first one ends where the next one begins.
    const long = next?.day_id === found.day_id ? Math.min(minutes, next.start - found.start) : minutes;
    const spot = element("button", "spot", "");
    spot.dataset.grade = found.grade;
    spot.style.right = `${(found.start - from) / (to - from) * 100}%`;
    spot.style.width = `${long / (to - from) * 100}%`;
    spot.setAttribute("aria-label", `${dayName(found.day_id)} ${time(found.start)}، ${GRADES[found.grade]}`);
    spot.tabIndex = -1;
    spot.onclick = () => busy || move(found);
    placeOf.set(spot, found);
    paper.querySelector(`[data-day="${found.day_id}"] .pieces`).append(spot);
  });
}

function describe({ grade, force, reasons, day_id, start, with: others }) {
  const why = reasons.slice(0, 2).join(" ") + (reasons.length > 2 ? " وأسباب أخرى." : ""); // two lines are free
  if (grade === "no") return `✕ ${GRADES.no}. ${why}${force ? " اضغط إذا أردت النقل رغم ذلك." : ""}`;
  const names = others.map(id => `«${sessionOf(id).name}»`).join("، ");
  return `${grade === "good" ? "✓" : "!"} ${GRADES[grade]}: يوم ${dayName(day_id)} على ${time(start)}. يتغير معها مكان ${names}. ${why}`;
}

// One change on the server, then the sheet as it is now. key: the button that gets the focus back.
async function change(path, body, key) {
  if (busy) return null;
  busy = true;
  try {
    const answer = await api("POST", path, body);
    if (!answer) return null; // he said no
    data = await load("sheets");
    show();
    paper.querySelector(`[data-key="${key}"]`)?.focus();
    return answer;
  } finally {
    busy = false;
  }
}

async function move(found) {
  if (found.grade === "no" && !found.force) return line(describe(found));
  const { name } = sessionOf(chosen), ids = [chosen, ...found.with];
  const { day_id, start } = found;
  if (!await change("moves", { session: chosen, day_id, start, with: found.with }, `session-${chosen}`)) return;
  showSessions(ids);
  line(`✓ تم نقل «${name}» إلى يوم ${dayName(day_id)} على ${time(start)}. للرجوع اضغط على «تراجع».`);
}

async function lock(what, locked, key) {
  if (!await change("moves/lock", { ...what, locked }, key)) return;
  line(locked ? "🔒 تم التثبيت. الحصص المثبتة تبقى في مكانها عند إعادة الإنشاء." : "🔓 تم إلغاء التثبيت.");
}

place("edit").onclick = () => {
  editing = !editing;
  show();
};
place("undo").onclick = async () => {
  const answer = await change("moves/undo", {});
  if (!answer) return;
  showSessions(answer.sessions);
  line(answer.exchange ? "✓ تم التراجع عن تبديل الأستاذين." : "✓ تم التراجع عن آخر نقل.");
};

place("exchange").onclick = () => exchangeTeachers(itemsOf("teachers")[at].id, async sentence => {
  data = await load("sheets");
  show();
  say(sentence);
  place("exchange").focus();
});

// The reason of the place under the mouse, or of the one with the focus.
function explain({ target }) {
  if (chosen === null || !(target instanceof Element)) return;
  const button = target.closest(".pick, .spot");
  if (placeOf.has(button)) line(describe(placeOf.get(button)));
  else if (placeOf.size) line(CHOOSE);
}
paper.addEventListener("pointerover", explain);
paper.addEventListener("focusin", explain);

addEventListener("click", ({ target }) => {
  if (!target.closest(".pick, .spot, .lock, dialog, .message")) cancel();
});

// Tab goes to one session and its lock; the arrows go to the others.
function reach(button) {
  if (!button) return;
  for (const other of paper.querySelectorAll(".pick, .session .lock, .spot")) other.tabIndex = -1;
  button.tabIndex = 0;
  const its = button.closest(".session")?.querySelector(".lock");
  if (its) its.tabIndex = 0;
}
paper.addEventListener("focusin", ({ target }) => { if (target.matches(".pick, .spot")) reach(target); });

const ARROWS = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
addEventListener("keydown", event => {
  if (document.querySelector("dialog")) return;
  if (event.key === "Escape") return cancel();
  const from = document.activeElement;
  if (!(event.key in ARROWS) || !from?.matches("#paper :is(.pick, .spot)")) return;
  event.preventDefault();
  const [x, y] = ARROWS[event.key];
  const middle = button => {
    const { left, right, top, bottom } = button.getBoundingClientRect();
    return [(left + right) / 2, (top + bottom) / 2];
  };
  const [fromX, fromY] = middle(from);
  let best, least = Infinity;
  for (const button of paper.querySelectorAll(".pick, .spot")) {
    const [atX, atY] = middle(button);
    const far = x ? (atX - fromX) * x : (atY - fromY) * y;
    const beside = x ? Math.abs(atY - fromY) : Math.abs(atX - fromX);
    if (far < 4 || x && beside > 4) continue;
    const cost = x ? far : far * 10000 + beside; // up and down: the nearest line first
    if (cost < least) [best, least] = [button, cost];
  }
  best?.focus();
});
