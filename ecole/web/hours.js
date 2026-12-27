// The page المستويات والحجم الساعي. The lines of a level are a list of table.js; the rest of the page is here.
// The address keeps the choice: hours.html#3 is the level with the id 3.
"use strict";

const place = id => document.getElementById(id);

let page; // what GET hours gave: see page() in ecole/hours.py
let chosen; // the id of the level on show
let list; // the lines, see table.js

const current = () => page.levels.find(level => level.id === chosen);

function show() {
  place("levels").replaceChildren(...page.levels.map(level => {
    const button = element("button", "button", level.name);
    button.setAttribute("aria-pressed", level.id === chosen);
    if (level.has_timetable) button.append(element("b", level.fits ? "fine" : "stop", level.fits ? "✓" : "!"));
    button.onclick = () => choose(level.id);
    const item = document.createElement("li");
    item.append(button);
    return item;
  }));
  const level = current();
  place("level").hidden = !level;
  if (!level) return;
  if (document.activeElement !== place("title")) place("title").value = level.name;
  place("timed").checked = !!level.has_timetable;
  place("up").disabled = level === page.levels[0];
  place("down").disabled = level === page.levels.at(-1);
  for (const id of ["totals", "slow", "lines"]) place(id).hidden = !level.has_timetable;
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
  const sources = page.levels.filter(other => other !== level && other.lines);
  const old = source.value;
  source.replaceChildren(...sources.map(({ id, name }) => new Option(name, id)));
  if (sources.some(({ id }) => String(id) === old)) source.value = old;
  copyTools.hidden = !sources.length;
}

function choose(id) {
  chosen = id;
  history.replaceState(null, "", "#" + id);
  list.choose(chosen, page.rows);
  show();
}

// Do it, then show the page as it is now, also when it was refused.
async function act(job) {
  let done;
  try {
    done = await job();
  } finally {
    page = await load("hours");
    if (!current()) chosen = page.levels[0]?.id;
    list.choose(chosen, page.rows);
    show();
  }
  return done;
}

const copyTools = element("label", "", "نسخ الحصص من");
const source = document.createElement("select");
const copyButton = element("button", "button", "نسخ");
copyTools.append(source, copyButton);

copyButton.onclick = async () => {
  if (await act(() => api("POST", "hours/copy", { source: Number(source.value), target: chosen }))) say("تم النسخ");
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
  for (const [text, box] of [["الاسم", name], ["نسخ الحصص والأوقات من", like]]) {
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
    choose(page.added);
    return say("تم الحفظ. أضف الآن أفواج هذا المستوى في صفحة «الأفواج».");
  }
};

load("hours").then(data => {
  page = data;
  const wanted = page.levels.find(level => String(level.id) === location.hash.slice(1));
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
    onData: data => { page = data; show(); },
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
      { title: "في الفترة الأولى", field: "morning", type: "check" },
      { title: "الحجم الساعي", text: row => row.hours, none: "" },
    ],
  });
  place("lines").querySelector(".tools").append(copyTools);
  if (chosen === undefined) return show();
  list.choose(chosen, page.rows);
  show();
});
