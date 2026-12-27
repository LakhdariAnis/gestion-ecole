// The page أستاذ غائب: who takes the sessions of a teacher for one day. Nothing is saved.
"use strict";

const place = id => document.getElementById(id);
const PICK = "اختر أستاذا"; // the first line of each list
const NOBODY = "لا يوجد أستاذ متفرغ";
const NO_SESSION = "لا توجد حصص لهذا الأستاذ في هذا اليوم.";

let data; // what GET absent gave: see answer() in ecole/absent.py
let day, sessions = [];

// أ, إ and آ are written as ا by some: الإثنين and الاثنين are one day.
const plain = name => name.replace(/[أإآ]/g, "ا").trim();

// The next date with this day, today included. The days of the school have only their names.
function dateOf({ name }) {
  for (let ahead = 0; ahead < 7; ahead++) {
    const date = new Date();
    date.setDate(date.getDate() + ahead);
    if (plain(date.toLocaleDateString("ar-DZ", { weekday: "long" })) === plain(name))
      return { ahead, text: `${date.getDate()}/${date.getMonth() + 1}/${date.getFullYear()}` };
  }
  return { ahead: null, text: "" };
}

// The free teachers are in the order of ecole/absent.py: they only get their titles here.
function choice(session) {
  const select = element("select", "", "");
  select.setAttribute("aria-label", `من يأخذ حصة ${session.group} على ${session.time}؟`);
  select.append(new Option(session.free.length ? `${PICK} (المتفرغون: ${session.free.length})` : NOBODY, ""));
  let group;
  for (const teacher of session.free) {
    const title = teacher.word ? "لا يستحسن" : teacher.same ? "من النوع نفسه"
      : teacher.present ? "في المدرسة في هذا الوقت" : "أساتذة آخرون";
    if (group?.label !== title) {
      group = document.createElement("optgroup");
      group.label = title;
      select.append(group);
    }
    group.append(new Option(teacher.word ? `${teacher.name} (${teacher.word})` : teacher.name, teacher.id));
  }
  return select;
}

async function show() {
  for (const button of place("days").children) button.setAttribute("aria-pressed", button.value === String(day.id));
  place("date").textContent = dateOf(day).text;
  const teacher = place("teacher").value, asked = day.id;
  const answer = await load(`absent/${teacher}/${day.id}`);
  if (teacher !== place("teacher").value || asked !== day.id) return; // he chose another one meanwhile
  sessions = answer.sessions;
  place("sessions").replaceChildren(...sessions.map(session => {
    const row = element("tr", "", "");
    row.append(...[session.time, session.group, session.subject, ""].map(text => element("td", "", text)));
    row.lastChild.append(choice(session));
    return row;
  }));
  place("list").hidden = !sessions.length;
  place("print").hidden = !sessions.length;
  place("none").hidden = sessions.length > 0;
  place("none").textContent = NO_SESSION;
}

function sheet() {
  const teacher = data.teachers.find(({ id }) => String(id) === place("teacher").value);
  const table = element("table", "absence", "");
  const titles = table.createTHead().insertRow();
  for (const title of ["الوقت", "الفوج", "المادة", "الأستاذ المعوِّض"]) titles.append(element("th", "", title));
  const body = table.createTBody();
  const choices = place("sessions").querySelectorAll("select");
  sessions.forEach(({ time, group, subject, free }, at) => {
    // Empty: he writes it by hand. Not the text of the list: it also says that it is a free day.
    const name = free.find(({ id }) => String(id) === choices[at].value)?.name ?? "";
    body.insertRow().append(...[time, group, subject, name].map(text => element("td", "", text)));
  });
  const director = element("div", "director", data.school.sign_director);
  director.append(element("p", "", data.school.director));
  return box("sheet",
    head(data.school, "تعويض أستاذ غائب", `يوم ${day.name} ${dateOf(day).text}`,
      [["الأستاذ(ة) الغائب(ة)", teacher.name], ["النوع", teacher.kind]]),
    table, director);
}

addEventListener("beforeprint", () => place("paper").replaceChildren(...(sessions.length ? [sheet()] : [])));
place("print").onclick = () => print();
place("teacher").onchange = show;

load("absent").then(answer => {
  data = answer;
  if (data.problem) {
    place("problem").textContent = data.problem;
    place("problem").hidden = false;
    return;
  }
  const kinds = new Map();
  for (const { id, name, kind } of data.teachers) {
    if (!kinds.has(kind)) {
      const group = document.createElement("optgroup");
      group.label = kind;
      kinds.set(kind, group);
    }
    kinds.get(kind).append(new Option(name, id));
  }
  place("teacher").append(...kinds.values());
  place("days").append(...data.days.map(one => {
    const button = element("button", "button", one.name);
    button.value = one.id;
    button.onclick = () => {
      day = one;
      show();
    };
    return button;
  }));
  day = data.days.find(one => dateOf(one).ahead === 0) ?? data.days[0];
  place("choose").hidden = false;
  show();
});
