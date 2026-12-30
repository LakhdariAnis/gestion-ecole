// The page عرض وطباعة. One sheet at a time, in its real size: what he sees is what is printed.
// The address keeps the choice: sheets.html#groups-3 is the fourth group. #groups-3-level is for ecole/pdf.py: the page
// then holds all the sheets to print, here those of the level of this group.
"use strict";

const place = id => document.getElementById(id);

// sheets.html?best: the best timetable so far of a search that goes on. Only to look at and to print.
const isBest = location.search === "?best";
const SOURCE = isBest ? "generate/best" : "sheets";

let data; // what GET sheets gave: see answer() in ecole/sheets.py
let list = "groups", at = 0;
let compared = null; // the id of a saved table: the sessions that changed since then have a thick border on the screen

const itemsOf = name => data.lists[name].flatMap(head => head.items);
const sheetNow = () => itemsOf(list)[at].sheet;
const since = () => data.since.find(table => table.id === compared);
// The same key as _key in ecole/compare.py.
const keyOf = ({ id, sheet }) => list === "teachers" && sheet.group ? `${id}-${sheet.group}` : `${id}`;

// A session can be clicked in تعديل, see move.js. The lock is only for the screen.
function mark(item, { id, locked }) {
  if (id === undefined) return; // the hours of a room
  item.dataset.session = id;
  item.classList.toggle("changed", Object.values(since()?.[list] ?? {}).some(ids => ids.includes(id)));
  if (locked) item.prepend(element("span", "locked", "🔒"));
}

// The colour of a subject, lighter: it saves ink, and the text stays clear in black and white.
const light = color => "#" + [1, 3, 5].map(from =>
  Math.round(255 - (255 - parseInt(color.slice(from, from + 2), 16)) * 0.6).toString(16).padStart(2, "0")).join("");

const signatures = () => box("signatures",
  ...["sign_teacher", "sign_director", "sign_inspector"].map(key => {
    const place = element("div", "", data.school[key]);
    if (key === "sign_director") place.append(element("p", "", data.school.director));
    return place;
  }));

function subjects({ table, total }) {
  const made = element("table", "subjects", "");
  const { word_total, word_subject, word_count, word_hours } = data.school;
  const all = [...table, { name: word_total, ...total }];
  for (const [title, key] of [[word_subject, "name"], [word_count, "count"], [word_hours, "hours"]]) {
    const row = made.insertRow();
    const first = element("th", "", title);
    first.scope = "row";
    first.classList.toggle("long", title.length > 20);
    row.append(first, ...all.map(subject => {
      const cell = element(key === "name" ? "th" : "td", subject.other ? "other" : "", subject[key]);
      if (key === "name" && subject.color) cell.style.setProperty("--color", light(subject.color));
      return cell;
    }));
  }
  return made;
}

// The timetable of a group: pieces side by side, as wide as they are long.
function week(sheet) {
  const made = box("week");
  made.style.setProperty("--width", sheet.width);
  made.style.setProperty("--gaps", sheet.gaps);
  const wide = (item, minutes) => {
    item.style.setProperty("--minutes", minutes);
    return item;
  };
  const periods = [data.school.word_morning, data.school.word_afternoon];
  const usual = sheet.usual.map((period, index) => {
    const item = wide(box("period"), period.minutes);
    if (sheet.usual.length === periods.length) item.append(element("b", "", periods[index]), " ");
    item.append(period.text);
    return item;
  });
  made.append(box("line titles", element("b", "day", data.school.word_day),
    box("pieces", ...usual.flatMap((item, index) => index ? [box("gap"), item] : [item]))));
  for (const day of sheet.days) {
    const pieces = box("pieces", ...day.pieces.map(piece => {
      const { type, minutes, name, length, color, other } = piece;
      const item = wide(box(type), minutes);
      if (type === "break") item.append(element("span", "", data.school.word_break));
      if (type === "session") {
        item.append(element("b", "", name), element("span", "", length));
        item.classList.toggle("other", other);
        item.style.setProperty("--color", light(color));
        mark(item, piece);
      }
      return item;
    }));
    // A full day with fewer gaps than the others is stretched to the end of its line.
    const drawn = day.pieces.filter(({ type }) => type !== "gap");
    if (drawn.reduce((sum, { minutes }) => sum + minutes, 0) === sheet.width)
      pieces.style.setProperty("--gaps", day.pieces.length - drawn.length);
    const times = day.band ? [element("p", "band", `يوم ${day.name}: ${day.band}`)] : [];
    const row = box("line", element("b", "day", day.name), box("content", ...times, pieces));
    row.dataset.day = day.id;
    made.append(row);
  }
  return made;
}

// The week of a shared teacher or of a room: every session at its time, what is empty is free.
function clock({ axis: [from, to], hours_shown, days }) {
  const right = minutes => `${(minutes - from) / (to - from) * 100}%`;
  const made = box("week clock");
  const marks = className => hours_shown.map(({ start, text }) => {
    const mark = element("span", className, className === "hour" ? text : "");
    mark.style.right = right(start);
    return mark;
  });
  made.append(box("line titles", element("b", "day", data.school.word_day), box("pieces", ...marks("hour"))));
  for (const day of days) {
    const cells = day.cells.map(cell => {
      const { start, minutes, color, time, texts } = cell;
      const [first, ...others] = texts.filter(Boolean);
      const item = box("session", element("span", "", time), element("b", "", first),
        ...others.map(text => element("span", "", text)));
      item.style.right = right(start);
      item.style.width = `${minutes / (to - from) * 100}%`;
      item.style.setProperty("--color", light(color));
      mark(item, cell);
      return item;
    });
    const free = day.free ? [element("b", "free", data.school.word_free_day)] : [];
    const row = box("line", element("b", "day", day.name), box("pieces", ...(day.free ? [] : marks("mark")), ...cells, ...free));
    row.dataset.day = day.id;
    made.append(row);
  }
  return made;
}

// The week of all groups, with only the sessions of shared teachers. Not along the clock: the names need the room.
// shortcut: one page for up to about 30 groups, a second page when a school has more
function general({ name, days, groups }) {
  const made = box("week general");
  made.append(box("line titles", element("b", "day", "الفوج"), ...days.map(day => element("b", "cell", day))));
  for (const { title, days } of groups)
    made.append(box("line", element("b", "day", title), ...days.map(sessions => box("cell", ...sessions.map(session => {
      const item = box("session", element("b", "", `${session.name} `), element("span", "", session.time),
        element("p", "", session.teacher));
      item.style.setProperty("--color", light(session.color));
      return item;
    })))));
  return box("sheet", officeHead(name), made);
}

function teachersTable({ name, teachers }) {
  const made = element("table", "staff", "");
  const titles = made.createTHead().insertRow();
  const body = made.createTBody();
  for (const title of ["الأستاذ", "النوع", "الأفواج", "الحجم الساعي"]) titles.append(element("th", "", title));
  for (const { name, kind, groups, hours } of teachers)
    body.insertRow().append(...[name, kind, groups, hours].map(text => element("td", "", text)));
  return box("sheet", officeHead(name), box("whole", made));
}

const officeHead = title => box("office-head", element("span", "", data.school.name), element("h2", "", title),
  element("span", "", `${data.school.word_year}: ${data.school.year}`));

// The word after "of", as of_name in ecole/wording.py.
const of = word => word.startsWith("ال") ? `لل${word.slice(2)}` : `ل${word}`;

function draw(sheet) {
  if (list === "office") return sheet.teachers ? teachersTable(sheet) : general(sheet);
  if (list === "rooms") {
    const title = box("room", element("h2", "", sheet.name), element("p", "", sheet.kind));
    return box("sheet", title, clock(sheet));
  }
  const { word_timetable, word_teacher, word_level, word_hours, word_others } = data.school;
  if (sheet.axis) {
    return box("sheet", head(data.school, `${word_timetable} ${of(word_teacher)}`, sheet.name, [["النوع", sheet.kind], [word_hours, sheet.hours, sheet.empty && `الوقت الفارغ: ${sheet.empty}`]]),
      clock(sheet), signatures());
  }
  const facts = [[word_level, sheet.level], [word_teacher, sheet.teacher]];
  if (sheet.own) facts.push([`${word_hours} ${of(word_teacher)}`, sheet.own]);
  const made = box("sheet", head(data.school, `${word_timetable} ${sheet.title}`, sheet.shift, facts), subjects(sheet), week(sheet));
  if (sheet.own) {
    made.classList.add("own");
    made.append(element("p", "note", word_others));
  }
  made.append(signatures());
  return made;
}

// Long names get smaller letters until they fit, whatever the letters of this PC are.
const SMALLEST = 7; // points
function fit(sheet) {
  for (const item of sheet.querySelectorAll(".session, .period, .break, .free, .day, .subjects th, .subjects td, .facts, .middle, .whole")) {
    let size = parseFloat(getComputedStyle(item).fontSize) * 0.75;
    const smallest = item.closest(".general") ? 5 : SMALLEST;
    while (size > smallest && (item.scrollHeight > item.clientHeight + 1 || item.scrollWidth > item.clientWidth + 1))
      item.style.fontSize = `${size -= 0.5}pt`;
  }
}

function show() {
  place("compared").hidden = !since();
  if (since()) place("compared").textContent = `الحصص ذات الإطار السميك تغيرت منذ «${since().name}». إنهاء المقارنة ✕`;
  const all = itemsOf(list);
  at = Math.min(Math.max(at, 0), Math.max(all.length - 1, 0));
  for (const button of place("types").children) button.setAttribute("aria-pressed", button.dataset.list === list);
  let index = 0;
  place("choices").replaceChildren(...data.lists[list].flatMap(({ name, items }) => {
    // The box shows one line: the name of a group alone, أ, says nothing.
    const options = items.map(item => new Option(name && list === "groups" ? `${name} ${item.name}` : item.name, index++));
    if (!name) return options;
    const head = document.createElement("optgroup");
    head.label = name;
    head.append(...options);
    return [head];
  }));
  place("choices").value = at;
  place("before").disabled = at === 0;
  place("after").disabled = at >= all.length - 1;
  place("out").hidden = list === "rooms" || !all.length; // the rooms are only to look at
  place("paper").replaceChildren();
  if (!all.length) return;
  const sheet = draw(all[at].sheet);
  place("paper").append(sheet);
  arm();
  fit(sheet);
  if (!place("out").hidden) showRanges();
}

// What طباعة, حفظ PDF and حفظ Excel take: {range: [text, sheets, name of the file]}.
function ranges() {
  const all = itemsOf(list), mine = all[at];
  if (list === "office") return { one: ["هذه الورقة فقط", [mine], mine.name] };
  const changed = Object.fromEntries(data.since.map(table => [`since${table.id}`, [
    `الأوراق التي تغيرت منذ «${table.name}»`, all.filter(item => keyOf(item) in table[list]),
    `توقيت الأوراق المتغيرة منذ ${table.name}`,
  ]]).filter(([, [, sheets]]) => sheets.length));
  if (list === "teachers") {
    const shared = all.filter(({ sheet }) => sheet.axis);
    return {
      one: ["هذه الورقة فقط", [mine], `توقيت ${mine.name}`],
      ...(shared.length && { shared: ["أساتذة عدة أفواج", shared, "توقيت أساتذة عدة أفواج"] }),
      all: ["كل الأساتذة", all, "توقيت كل الأساتذة"],
      ...changed,
    };
  }
  const level = data.lists.groups.find(({ items }) => items.includes(mine));
  return {
    one: ["هذه الورقة فقط", [mine], `توقيت ${level.name} ${mine.name}`],
    level: [level.name, level.items, `توقيت ${level.name}`],
    all: ["كل الأفواج", all, "توقيت كل الأفواج"],
    ...changed,
  };
}

const range = () => ranges()[place("range").value];
const papers = n => n === 1 ? "ورقة واحدة" : n === 2 ? "ورقتان" : n < 11 ? `${n} أوراق` : `${n} ورقة`;

// Another sheet: back to this sheet only, so that he does not print 20 pages by mistake.
function showRanges() {
  const all = Object.entries(ranges());
  place("range").replaceChildren(...all.map(([key, [text, { length }]]) => {
    const option = element("option", "", length > 1 || key.startsWith("since") ? `${text} (${papers(length)})` : text);
    option.value = key;
    return option;
  }));
  place("range").hidden = all.length === 1;
  nameFile();
}

// The browser proposes the title as the name of the file when he prints to PDF.
const nameFile = () => { document.title = range()[2]; };

function drawRange() {
  const made = range()[1].map(({ sheet }) => draw(sheet));
  place("paper").replaceChildren(...made);
  made.forEach(fit);
}

function choose(name, index) {
  [list, at] = [name, index];
  history.replaceState(null, "", `#${list}-${at}`);
  show();
}

for (const button of place("types").children) button.onclick = () => choose(button.dataset.list, 0);
place("choices").onchange = () => choose(list, Number(place("choices").value));
place("before").onclick = () => choose(list, at - 1);
place("after").onclick = () => choose(list, at + 1);
place("range").onchange = nameFile;
place("compared").onclick = () => {
  compared = null;
  show();
};

// To the first sheet that changed since the compared table: of the groups, else of the teachers.
function showChanged() {
  for (const name of list === "teachers" ? ["teachers", "groups"] : ["groups", "teachers"]) {
    list = name; // keyOf reads it
    const found = itemsOf(name).findIndex(item => keyOf(item) in since()[name]);
    if (found >= 0) return choose(name, found);
  }
}

// The sheets as they are now, after the saved tables changed.
async function reload() {
  data = await load(SOURCE);
  if (data.made) show();
}
place("print").onclick = () => print();

// The paper gets what he chose, and the whole sheet instead of the one of تعديل. Then the page is as before.
let printing = false;
addEventListener("beforeprint", () => {
  if (!data?.made || inFile || list === "rooms") return;
  if (editing) {
    editing = false;
    show();
  }
  const [, sheets] = range();
  if (sheets.length === 1 && sheets[0] === itemsOf(list)[at]) return; // it is on the page already
  printing = true;
  drawRange();
});
addEventListener("afterprint", () => {
  if (!printing) return;
  printing = false;
  const chosen = place("range").value;
  show();
  place("range").value = chosen;
  nameFile();
});

const BY_PRINTING = "الحل: افتح نافذة الطباعة، ثم اختر «حفظ بتنسيق PDF» مكان اسم الطابعة.";

// Makes a file of what he chose, with the button held until it is there, and puts it in the downloads.
async function saveFile(button, path, body, extension, note = "") {
  const text = button.lastChild.textContent;
  // No sign that Windows refuses in the name of a file.
  const name = range()[2].replace(/[\s\\/:*?"<>|]+/g, "_") + extension;
  button.disabled = true;
  button.lastChild.textContent = "انتظر…";
  say(`يتم إعداد الملف (${papers(range()[1].length)})…`);
  let made;
  try {
    made = await api("POST", path, body);
  } finally {
    button.disabled = false;
    button.lastChild.textContent = text;
  }
  if (!(made instanceof Blob)) return false;
  const link = element("a", "", "");
  link.href = URL.createObjectURL(made);
  link.download = name;
  // The link is not in the page: app.js, which follows every link by itself, does not see this click.
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 60000);
  say(`✓ تم حفظ الملف في مجلد التنزيلات: ${name}${note}`);
  return true;
}

place("pdf").onclick = async () => {
  if (await saveFile(place("pdf"), "pdf", { list, at, range: place("range").value }, ".pdf")) return;
  if (await ask("تعذر إعداد ملف PDF على هذا الحاسوب.", "فتح نافذة الطباعة", "إلغاء", element("p", "", BY_PRINTING))) print();
};

place("excel").onclick = () => {
  const all = itemsOf(list);
  return saveFile(place("excel"), "excel", { list, sheets: range()[1].map(item => all.indexOf(item)) }, ".xlsx",
    ". هو للقراءة والطباعة فقط: ما تغيره فيه لا يرجع إلى البرنامج.");
};

// Asks where the search is. The sheets stay as he sees them until he wants the better ones.
async function watch() {
  let state = { running: true };
  try {
    state = await load("generate");
  } finally {
    if (state.running) setTimeout(watch, 2000);
  }
  const better = place("better");
  if (state.running) {
    better.hidden = !state.quality || state.number === data.number;
    better.textContent = "يوجد توقيت أفضل: اعرضه";
    better.onclick = () => location.reload(); // the address keeps the sheet that he looks at
    return;
  }
  // It ended by itself, or in another window.
  const saved = state.made && !state.cancelled && !state.found.length;
  place("best-line").textContent = saved ? "انتهى البحث، وحُفظ أفضل توقيت." : "توقف البحث، ولم يُحفظ هذا التوقيت.";
  place("enough").hidden = true;
  better.hidden = false;
  better.textContent = saved ? "عرض التوقيت المحفوظ" : "العودة إلى «إنشاء التوقيت»";
  better.onclick = () => { location.href = saved ? `sheets.html${location.hash}` : "generate.html"; };
}

place("enough").onclick = async () => {
  place("enough").disabled = true;
  const state = await api("POST", "generate/enough", {});
  // Not saved: إنشاء التوقيت says why.
  location.href = state.made && !state.found.length ? `sheets.html${location.hash}` : "generate.html";
};

function start(answer) {
  if (answer.over) return location.replace("sheets.html");
  data = answer;
  const { problem, made } = data;
  if (isBest) {
    place("best").hidden = false;
    // PDF and Excel are made from the saved timetable, and saved tables are compared with it.
    for (const id of ["saved", "pdf", "excel"]) place(id).hidden = true;
    watch();
  }
  place("problem").hidden = !problem;
  if (problem) place("problem").append(problem + " ", element("b", "", "افتح الصفحة"));
  place("side").classList.toggle("nothing", !made);
  if (!made) return;
  const [name, index] = asked;
  if (name in data.lists) [list, at] = [name, Number(index) || 0];
  show();
  if (!inFile) return;
  place("range").value = asked[2];
  drawRange();
}

const asked = location.hash.slice(1).split("-");
const inFile = asked.length === 3;
if (inFile) {
  // The browser makes the file as soon as the page is loaded: the page must wait for the data here.
  addEventListener("DOMContentLoaded", () => {
    const call = new XMLHttpRequest();
    call.open("GET", "/api/sheets", false);
    call.send();
    start(JSON.parse(call.responseText));
  });
} else load(SOURCE).then(start);
