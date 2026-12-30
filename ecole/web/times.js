// The page الأوقات: when each day starts, stops and has its break, for one shift of one level.
// A change is saved at once if the row is right. If not, the row stays red with what he chose, until it is right.
// The address keeps the choice: times.html#3-1 is the level with the id 3 and the shift with the id 1.
"use strict";

const STEP = 5, LAST = 24 * 60; // minutes
const PARTS = [["morning", "الفترة الصباحية"], ["break", "الاستراحة"], ["afternoon", "الفترة المسائية"]];
const place = id => document.getElementById(id);
const clock = minutes => `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, "0")}`;

let page; // what GET times gave: see page() in ecole/times.py
let level, shift; // the ids on show
const lines = new Map(); // id of a day -> its line
const wrong = new Map(); // id of a day -> its row as he chose it, not saved because it is not right

const nameOf = (list, id) => list.find(item => item.id === id).name;
const saved = day => page.rows.find(row => row.level_id === level && row.shift_id === shift && row.day_id === day)
  ?? { morning: null, break: null, afternoon: null, hours: "", other: null };

// One call after the other, so that two quick changes are saved in their order.
let last = Promise.resolve();
function inTurn(job) {
  const turn = last.then(job);
  last = turn.catch(() => {});
  return turn;
}

// Do it, then show the page as it is now. The answer null means: he said no.
async function act(job) {
  const answer = await inTurn(job);
  if (answer) page = answer;
  show();
  return answer;
}

// A box with all times of a day. They are added when he comes to it: 30 boxes with 289 times each are slow to make.
function timeBox(name, onPick) {
  const box = element("select", "time", "");
  box.setAttribute("aria-label", name);
  let value = null;
  const fill = () => {
    if (box.options.length > 1) return;
    const times = Array.from({ length: LAST / STEP + 1 }, (_, at) => at * STEP);
    if (value !== null && !times.includes(value)) times.push(value);
    times.sort((a, b) => a - b);
    box.replaceChildren(...(value === null ? [new Option("—", "")] : []), ...times.map(time => new Option(clock(time), time)));
    box.value = value ?? "";
  };
  box.onpointerdown = box.onfocus = fill;
  box.onchange = () => { if (box.value !== "") onPick(Number(box.value)); };
  box.show = next => {
    value = next;
    if (![...box.options].some(option => option.value === String(next ?? "")) || box.options.length < 2)
      box.replaceChildren(new Option(next === null ? "—" : clock(next), next ?? ""));
    box.value = next ?? "";
    if (box === document.activeElement) fill();
  };
  return box;
}

// The first times of a new part: as on another day, or else in another shift or level. Empty if there is nowhere one.
function guess(day, part) {
  const row = saved(day);
  const near = other => (other.level_id === level) * 2 + (other.shift_id === shift);
  const fits = ([start, end]) => part === "morning"
    || part === "afternoon" && start >= row.morning[1]
    || part === "break" && [row.morning, row.afternoon].some(period => period && period[0] < start && end < period[1]);
  return page.rows.filter(other => other[part] && fits(other[part])).sort((a, b) => near(b) - near(a))[0]?.[part]
    ?? [null, null];
}

async function change(day, part, times) {
  const row = { ...(wrong.get(day) ?? saved(day)), [part]: times };
  wrong.set(day, row); // until the server says that it is right
  const { morning, afternoon, break: pause } = row;
  const target = { level_id: level, shift_id: shift, day_id: day };
  const isLast = () => wrong.get(day) === row; // he may have changed the row again in the meantime
  try {
    const answer = await act(() => api("POST", "times/day", { ...target, morning, break: pause, afternoon }));
    if (isLast()) wrong.delete(day);
    show();
    if (answer) say("تم الحفظ");
  } catch (error) {
    if (isLast()) show();
    throw error;
  }
}

async function clear(day, part, name) {
  if (await ask(`حذف ${name} يوم ${nameOf(page.days, day)}؟`)) return change(day, part, null);
}

function makeLine(day) {
  const line = document.createElement("tr");
  const title = element("th", "", day.name);
  title.scope = "row";
  line.append(title);
  const updates = PARTS.map(([part, name]) => {
    const cell = line.insertCell();
    const times = element("div", "span", "");
    const now = () => (wrong.get(day.id) ?? saved(day.id))[part];
    const boxes = ["من", "إلى"].map((word, at) => {
      const box = timeBox(`${name} يوم ${day.name}، ${word}`, time => change(day.id, part, now().map((old, other) => other === at ? time : old)));
      times.append(word, box);
      return box;
    });
    const off = element("button", "off", "✕");
    off.title = `حذف ${name}`;
    off.setAttribute("aria-label", `حذف ${name} يوم ${day.name}`);
    off.onclick = () => clear(day.id, part, name);
    times.append(off);
    const add = element("button", "button", "إضافة");
    add.setAttribute("aria-label", `إضافة ${name} يوم ${day.name}`);
    add.onclick = async () => {
      await change(day.id, part, guess(day.id, part));
      boxes[0].focus();
    };
    const alone = element("span", "none", part === "afternoon" ? "فترة واحدة" : "");
    cell.append(times, add, " ", alone);
    return row => {
      cell.hidden = !!row.other;
      times.hidden = !row[part];
      add.hidden = !!row[part] || part !== "morning" && !row.morning;
      alone.hidden = add.hidden || part !== "afternoon";
      off.hidden = part === "morning" && !!(row.break || row.afternoon);
      if (row[part]) boxes.forEach((box, at) => box.show(row[part][at]));
    };
  });

  const other = line.insertCell(); // times that the three parts cannot show
  other.colSpan = PARTS.length;
  const text = element("span", "", "");
  const again = element("button", "button", "كتابة أوقات أخرى");
  again.onclick = () => change(day.id, "morning", null);
  other.append(text, again);

  const hours = line.insertCell();
  const buttons = line.insertCell();
  buttons.className = "do";
  const copy = element("button", "button", "نسخ إلى");
  copy.setAttribute("aria-label", `نسخ أوقات يوم ${day.name} إلى`);
  copy.onclick = () => copyDay(day);
  const undo = element("button", "button", "إلغاء");
  undo.setAttribute("aria-label", `إلغاء التغيير يوم ${day.name}`);
  undo.onclick = () => {
    wrong.delete(day.id);
    say("");
    show();
    copy.focus();
  };
  buttons.append(copy, undo);

  line.show = () => {
    const isWrong = wrong.has(day.id);
    const row = wrong.get(day.id) ?? saved(day.id);
    line.classList.toggle("wrong", isWrong);
    for (const update of updates) update(row);
    other.hidden = !row.other;
    text.textContent = row.other ?? "";
    hours.textContent = isWrong ? "لم يحفظ" : row.hours || "لا دراسة";
    copy.hidden = isWrong || !row.hours;
    undo.hidden = !isWrong;
  };
  return line;
}

function show() {
  place("levels").replaceChildren(...page.levels.map(({ id, name, has_timetable, fits }) => {
    const button = element("button", "button", name);
    button.setAttribute("aria-pressed", id === level);
    if (has_timetable) button.append(element("b", fits ? "fine" : "stop", fits ? "✓" : "!"));
    button.onclick = () => choose(id, shift);
    const item = document.createElement("li");
    item.append(button);
    return item;
  }));
  const current = page.levels.find(({ id }) => id === level);
  place("shifts").replaceChildren(...page.shifts.map(({ id, name }, at) => {
    const button = element("button", "button", name);
    button.setAttribute("aria-pressed", id === shift);
    const { fits, used } = current.shifts[at];
    if (current.has_timetable && used) button.append(element("b", fits ? "fine" : "stop", fits ? "✓" : "!"));
    button.onclick = () => choose(level, id);
    return button;
  }));
  for (const line of lines.values()) line.show();

  const { time, of_time, fits, used } = current.shifts[page.shifts.findIndex(({ id }) => id === shift)];
  const box = (className, title, value) => {
    const item = element("li", className, title);
    item.append(element("b", "", value));
    return item;
  };
  place("totals").replaceChildren(...current.has_timetable
    ? [box("", "مجموع حصص المستوى", current.total),
       box(fits ? "fine" : used ? "stop" : "plain", "وقت الدراسة في هذا الدوام", time),
       box(fits ? "fine" : used ? "stop" : "plain", used ? "المقارنة" : "لا يوجد فوج من هذا المستوى في هذا الدوام", (fits ? "✓ " : "") + of_time)]
    : [box("plain", "وقت الدراسة في هذا الدوام", time), box("plain", "المقارنة", "مستوى بدون توقيت أسبوعي")]);

  place("messages").replaceChildren(...page.messages.map(sentence => {
    const link = element("a", "stop", sentence + " ");
    link.href = "links.html";
    link.append(element("b", "", "افتح «التوزيع»"));
    const item = document.createElement("li");
    item.append(link);
    return item;
  }));
}

// He must not lose what he chose, nor believe that it is saved.
function refuseWrong() {
  if (!wrong.size) return false;
  const names = page.days.filter(({ id }) => wrong.has(id)).map(({ name }) => name).join("، ");
  say(`أوقات يوم ${names} لم تحفظ. صحّحها أو اضغط على «إلغاء» أولا.`, true);
  return true;
}

function choose(newLevel, newShift) {
  if (refuseWrong()) return;
  const list = document.activeElement?.closest("#levels, #shifts");
  [level, shift] = [newLevel, newShift];
  history.replaceState(null, "", `#${level}-${shift}`);
  show();
  list?.querySelector("[aria-pressed=true]").focus(); // the button that he pressed is drawn again
}

beforeNext = async () => !refuseWrong();
addEventListener("beforeunload", event => { if (wrong.size) event.preventDefault(); });

// A list to tick, with "all" on top. chosen(): the ids that are ticked.
function ticks(title, items, ticked) {
  const group = element("fieldset", "ticks", "");
  const tick = (name, isOn) => {
    const label = element("label", "", "");
    const box = document.createElement("input");
    box.type = "checkbox";
    box.checked = isOn;
    label.append(box, name);
    group.append(label);
    return box;
  };
  group.append(element("legend", "", title));
  const all = items.length > 2 ? tick("الكل", false) : null;
  const boxes = items.map(({ id, name }) => tick(name, ticked.includes(id)));
  const showAll = () => { if (all) all.checked = boxes.every(box => box.checked); };
  if (all) all.onchange = () => { for (const box of boxes) box.checked = all.checked; };
  for (const box of boxes) box.onchange = showAll;
  showAll();
  group.chosen = () => items.filter((_, at) => boxes[at].checked).map(({ id }) => id);
  return group;
}

// Ask with a form, again and again while the server refuses it: the dialog hides the message at the bottom.
async function askForm(question, yes, parts, send, done) {
  const form = element("div", "choices", "");
  const problem = element("p", "refused", "");
  problem.setAttribute("role", "alert");
  form.append(...parts, problem);
  while (await ask(question, yes, "إلغاء", form)) {
    try {
      if (await act(send)) say(done);
      return;
    } catch (error) {
      if (!(error instanceof Refused)) throw error;
      problem.textContent = error.message;
    }
  }
}

function copyDay(day) {
  if (refuseWrong()) return;
  const [first, second] = ["الفترة الصباحية واستراحتها", "الفترة المسائية واستراحتها"];
  const what = ticks("ماذا تنسخ؟", [{ id: "first", name: first }, { id: "second", name: second }], ["first", "second"]);
  const days = ticks("إلى الأيام", page.days, [day.id]);
  const levels = ticks("في المستويات", page.levels, [level]);
  return askForm(`نسخ أوقات يوم ${day.name}، ${nameOf(page.levels, level)}، ${nameOf(page.shifts, shift)}`, "نسخ", [what, days, levels],
    () => api("POST", "times/copy", { level_id: level, shift_id: shift, day_id: day.id, days: days.chosen(), levels: levels.chosen(),
      first: what.chosen().includes("first"), second: what.chosen().includes("second") }), "تم النسخ");
}

place("move").onclick = () => {
  if (refuseWrong()) return;
  const way = element("select", "", "");
  way.append(new Option("تأخير (تبدأ الدراسة بعد وقتها الحالي)", 1), new Option("تقديم (تبدأ الدراسة قبل وقتها الحالي)", -1));
  way.setAttribute("aria-label", "تأخير أو تقديم");
  const minutes = element("select", "", "");
  minutes.setAttribute("aria-label", "المدة");
  for (let n = STEP; n <= 180; n += STEP) minutes.append(new Option(`${n} دقيقة`, n));
  minutes.value = 30;
  const how = element("div", "how", "");
  how.append(way, minutes);
  const shifts = ticks("الدوام", page.shifts, [shift]);
  const levels = ticks("المستويات", page.levels, page.levels.map(({ id }) => id));
  return askForm("تأخير أو تقديم كل الأوقات، في كل الأيام", "تغيير الأوقات", [how, shifts, levels],
    () => api("POST", "times/move", { minutes: way.value * minutes.value, shifts: shifts.chosen(), levels: levels.chosen() }),
    "تم تغيير الأوقات");
};

load("times").then(data => {
  page = data;
  const missing = !page.levels.length ? "لا يوجد أي مستوى. أضف المستويات أولا في صفحة «المستويات»."
    : !page.shifts.length ? "لا يوجد أي دوام. أضفه أولا في «الأيام والدوام»."
    : !page.days.length ? "لا يوجد أي يوم دراسة. اختر أيام الدراسة أولا في «الأيام والدوام»." : "";
  place("nothing").textContent = missing;
  place("nothing").hidden = !missing;
  if (missing) return;
  const [wantedLevel, wantedShift] = location.hash.slice(1).split("-").map(Number);
  // First the times that need work.
  const timed = page.levels.filter(({ has_timetable }) => has_timetable);
  const current = page.levels.find(({ id }) => id === wantedLevel) ?? timed.find(({ fits }) => !fits) ?? timed[0] ?? page.levels[0];
  const used = page.shifts.filter((_, at) => current.shifts[at].used);
  const needsWork = page.shifts.find((_, at) => current.shifts[at].used && !current.shifts[at].fits);
  level = current.id;
  shift = (page.shifts.find(({ id }) => id === wantedShift) ?? needsWork ?? used[0] ?? page.shifts[0]).id;
  for (const day of page.days) lines.set(day.id, makeLine(day));
  place("days").append(...lines.values());
  place("level").hidden = false;
  show();
});
