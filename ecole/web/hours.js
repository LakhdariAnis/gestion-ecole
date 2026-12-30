// The page المستويات. The lines of a level are a list of table.js, its rules are in rules.js; the rest of the page is here.
// The address keeps the choice: hours.html#3 is the level with the id 3, #3-rules its rules, #3-order its order in the week,
// #rules the rules of the first level. The order is in order.js.
"use strict";

let page; // what GET hours gave: see page() in ecole/hours.py
let chosen; // the id of the level on show
let list; // the lines, see table.js
let part = "hours"; // the part that is open. Only one is, so that the page is complete at 1366x768

const current = () => page.levels.find(level => level.id === chosen);

function show() {
  place("levels").replaceChildren(...page.levels.map(level => {
    const button = element("button", "button", level.name);
    button.setAttribute("aria-pressed", level.id === chosen);
    if (level.has_timetable && (level.ready || !level.fits)) {
      button.append(element("b", level.fits ? "fine" : "stop", level.fits ? "✓" : "!"));
      button.title = level.fits ? "رأيت هذا المستوى" : "مجموع الحصص لا يساوي وقت الدراسة";
    }
    button.onclick = () => choose(level.id);
    const item = document.createElement("li");
    item.append(button);
    return item;
  }));
  const level = current(), next = nextLevel();
  nextButton.textContent = next ? `هذا المستوى جاهز ← ${next.name}` : `التالي: ${STAGES[STAGE + 1][1]}`;
  place("level").hidden = !level;
  if (!level) return;
  if (document.activeElement !== place("title")) place("title").value = level.name;
  place("timed").checked = !!level.has_timetable;
  place("up").disabled = level === page.levels[0];
  place("down").disabled = level === page.levels.at(-1);
  for (const section of document.querySelectorAll(".part")) {
    const isOpen = section.dataset.part === part;
    section.hidden = !level.has_timetable;
    section.classList.toggle("open", isOpen);
    section.querySelector("h2 button")?.setAttribute("aria-expanded", isOpen);
  }
  document.querySelector("[data-part=hours] .summary").textContent = level.summary;
  place("slow").textContent = level.slow ?? "";
  place("untimed").hidden = !!level.has_timetable;

  const total = element("li", "", "المجموع");
  total.append(element("b", "", level.total));
  place("totals").replaceChildren(total, ...level.shifts.map(({ name, time, text, fits, used }) => {
    const item = element("li", fits ? "fine" : used ? "stop" : "plain", `${name}: ${time}`);
    item.append(element("b", "", (fits ? "✓ " : "") + text));
    if (!used) item.title = "لا يوجد فوج من هذا المستوى في هذا الدوام";
    return item;
  }));
  place("copy").hidden = !sources().length;
  showOrder();
  showRules();
}

// The level after this one that he has not looked at yet, else the first of them.
function nextLevel() {
  const left = page.levels.filter(level => level.has_timetable && !level.ready && level.id !== chosen);
  const at = page.levels.indexOf(current());
  return left.find(level => page.levels.indexOf(level) > at) ?? left[0];
}

beforeNext = async () => {
  const level = current(), next = nextLevel();
  if (level) await look({ level: level.id });
  if (!next) return true;
  level.ready = 1;
  part = "hours";
  choose(next.id);
  return false;
};

function choose(id) {
  chosen = id;
  picked = null;
  keepAddress();
  list.choose(chosen, page.rows);
  show();
  for (const part of document.querySelectorAll(".part .scroll")) part.scrollTop = 0;
}

const keepAddress = () => history.replaceState(null, "", `#${chosen}${part === "hours" ? "" : "-" + part}`);
const sources = () => page.levels.filter(other => other.id !== chosen && other.lines);

for (const head of document.querySelectorAll(".head:has(button)"))
  for (const item of head.querySelectorAll("h2 button, .summary"))
    item.onclick = () => {
      part = head.parentNode.dataset.part;
      keepAddress();
      show();
      if (part === "order") act(() => {}); // a rule may have changed what it says
    };

// Do it, then show the page as it is now, also when it was refused.
async function act(job) {
  let done;
  try {
    done = await job();
  } finally {
    [page, ruleData] = await Promise.all([load("hours"), load("settings/rules")]);
    if (!current()) chosen = page.levels[0]?.id;
    list.choose(chosen, page.rows);
    show();
  }
  return done;
}

place("copy").onclick = async () => {
  const from = document.createElement("select");
  from.append(...sources().map(({ id, name }) => new Option(name, id)));
  from.autofocus = true;
  const label = element("label", "", "نسخ الحصص والترتيب والقواعد من");
  label.append(from);
  if (!await ask(`نسخ من مستوى آخر إلى ${current().name}`, "نسخ", "إلغاء", box("form", label))) return;
  if (await act(() => api("POST", "hours/copy", { source: Number(from.value), target: chosen }))) say("تم النسخ");
};

const nameBox = place("title");
async function rename() {
  const { id, name } = current();
  if (nameBox.value.trim() === name) return nameBox.removeAttribute("aria-invalid");
  try {
    await save("levels", { name: nameBox.value }, id);
  } catch (error) {
    nameBox.setAttribute("aria-invalid", "true");
    throw error;
  }
  nameBox.removeAttribute("aria-invalid");
  await act(() => {});
  say("تم الحفظ");
}
nameBox.onchange = rename;
nameBox.onkeydown = event => {
  if (event.key === "Enter") nameBox.blur(); // that saves
  if (event.key !== "Escape") return;
  nameBox.value = current().name;
  nameBox.removeAttribute("aria-invalid");
  say("");
};

place("timed").onchange = async event => {
  const has_timetable = event.target.checked ? 1 : 0;
  await act(() => save("levels", { has_timetable }, chosen));
  say("تم الحفظ");
};

function move(by) {
  const ids = page.levels.map(level => level.id);
  const at = ids.indexOf(chosen);
  [ids[at], ids[at + by]] = [ids[at + by], ids[at]];
  return act(() => api("POST", "hours/order", ids));
}
place("up").onclick = () => move(-1);
place("down").onclick = () => move(1);

place("remove").onclick = async () => {
  if (await act(() => remove("levels", chosen))) say("تم الحذف");
};

place("add").onclick = async () => {
  const form = element("div", "form", "");
  const problem = element("p", "refused", "");
  problem.setAttribute("role", "alert");
  const name = document.createElement("input");
  name.autocomplete = "off";
  name.maxLength = 80;
  name.autofocus = true;
  name.onkeydown = event => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    name.closest("dialog").close("yes");
  };
  const like = document.createElement("select");
  like.append(...page.levels.map(({ id, name }) => new Option(name, id)));
  like.value = page.levels.findLast(level => level.has_timetable)?.id ?? page.levels[0]?.id;
  for (const [text, box] of [["الاسم", name], ["نسخ الحصص والأوقات والقواعد من", like]]) {
    const label = element("label", "", text);
    label.append(box);
    form.append(label);
  }
  form.append(problem);
  while (await ask("إضافة مستوى", "إضافة", "إلغاء", form)) {
    try {
      page = await api("POST", "hours/level", { name: name.value, like: Number(like.value) || null });
    } catch (error) {
      if (!(error instanceof Refused)) throw error;
      problem.textContent = error.message; // the dialog hides the message at the bottom
      continue;
    }
    ruleData = await load("settings/rules");
    choose(page.added);
    return say("تم الحفظ. أضف الآن أفواج هذا المستوى في صفحة «الأفواج».");
  }
};

Promise.all([load("hours"), load("settings/rules")]).then(([data, rules]) => {
  page = data;
  ruleData = rules;
  const [id] = location.hash.slice(1).split("-");
  part = ["order", "rules"].find(name => location.hash.endsWith(name)) ?? part;
  const wanted = page.levels.find(level => String(level.id) === id);
  const timed = page.levels.filter(level => level.has_timetable);
  // First the level that needs work.
  chosen = (wanted ?? timed.find(level => !level.fits) ?? timed[0] ?? page.levels[0])?.id;
  list = showList({
    table: "lines",
    source: "hours",
    place: place("lines"),
    rows: page.rows,
    addText: "إضافة حصة",
    filter: { field: "level_id" },
    onData: async data => {
      page = data;
      show();
      await refreshRules(); // a line more or less: other rules act on this level
    },
    // The length that this level has most often.
    start(rows) {
      const lengths = rows.map(row => row.minutes);
      const often = length => lengths.filter(other => other === length).length;
      return { count: 1, minutes: lengths.sort((a, b) => often(b) - often(a))[0] ?? null };
    },
    columns: [
      { title: "المادة", field: "subject_id", options: page.subjects, isFixed: true, text: row => row.subject, none: "",
        color: row => page.subjects.find(subject => subject.id === row.subject_id).color },
      { title: "اسم الحصة", field: "label", hint: "مثل المادة" },
      { title: "المدة بالدقائق", field: "minutes", type: "number" },
      { title: "العدد في الأسبوع", field: "count", type: "number" },
      { title: "في الفترة الأولى", field: "hard", type: "check" },
      { title: "الحجم الساعي", text: row => row.hours, none: "" },
    ],
  });
  document.querySelector("[data-part=hours] .head .tools").prepend(place("lines").querySelector(".tools .button"));
  place("lines").querySelector(".tools").remove();
  if (chosen === undefined) return show();
  list.choose(chosen, page.rows);
  show();
});
