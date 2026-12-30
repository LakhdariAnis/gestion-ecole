// The page توزيع الأساتذة والحجرات. A change in a box is saved at once, and fixed: the proposal does not touch it.
"use strict";

const PIN = "اخترته أنت، ولا يغيّره الاقتراح. اضغط لإلغاء التثبيت.";
const place = id => document.getElementById(id);
const proposeButton = place("propose");

let page; // what GET distribution gave: see page() in ecole/links.py
const lines = new Map(); // id of a group -> its line in the table
let advice = null; // which groups get another shift when rooms are missing: it stays while he changes them
let marked = []; // the groups of the message that he clicked

const nameOf = (list, id) => list.find(item => item.id === id)?.name ?? "";

// One call after the other, so that quick changes are saved in their order. The page is drawn after the last one:
// before, it would put back the old value of a box that waits.
let last = Promise.resolve();
let waiting = 0;
function inTurn(job) {
  waiting++;
  const turn = last.then(async () => {
    try {
      await job();
    } finally {
      try {
        page = await load("distribution");
        place("undo").hidden = !(await load("exchange")).undo;
      } finally {
        if (--waiting === 0 && page) show();
      }
    }
  });
  last = turn.catch(() => {});
  return turn;
}

// The boxes of a line. now(row): {id, fixed} or undefined for a dash. save(row, id), free(row).
// others(row, id): the groups that already have this room or teacher.
function columns() {
  const saveGroup = (row, values) => save("groups", values, row.id);
  return [
    { title: "الدوام", options: page.shifts, now: row => ({ id: row.shift_id }),
      save: (row, id) => saveGroup(row, { shift_id: id }) },
    { title: "الحجرة", none: "بدون حجرة", busy: "مشغولة", isProblem: true, options: page.rooms,
      now: row => ({ id: row.room_id, fixed: row.fixed }),
      others: (row, id) => page.rows.filter(other => other.room_id === id && row.clash.includes(other.id)),
      save: (row, id) => saveGroup(row, { room_id: id, room_fixed: id === null ? 0 : 1 }),
      free: row => saveGroup(row, { room_fixed: 0 }) },
    ...page.kinds.map(({ id: kind, name, homeroom }) => ({
      title: name, none: "بدون أستاذ", busy: "له فوج",
      options: page.teachers.filter(teacher => teacher.kind_id === kind),
      now: row => row.teachers[kind],
      others: (row, id) => homeroom ? page.rows.filter(other => other !== row && other.teachers[kind]?.id === id) : [],
      save(row, id) {
        const link = `${row.id}-${kind}`;
        const old = row.teachers[kind].id;
        if (id === null) return old === null ? null : remove("links", link);
        if (old !== null) return save("links", { teacher_id: id, fixed: 1 }, link);
        return save("links", { group_id: row.id, kind_id: kind, teacher_id: id, fixed: 1 });
      },
      free: row => save("links", { fixed: 0 }, `${row.id}-${kind}`),
    })),
  ];
}

function makeLine(row) {
  const line = document.createElement("tr");
  const title = element("th", "", row.title);
  title.scope = "row";
  line.append(title);
  // Read again at each use: the row that was drawn first is old after a change.
  const current = () => page.rows.find(other => other.id === row.id);
  const updates = columns().map((column, at) => {
    const cell = element("div", "cell", "");
    line.insertCell().append(cell);
    const box = document.createElement("select");
    box.setAttribute("aria-label", `${column.title}، ${row.title}`);
    if (column.none) box.append(new Option(column.none, ""));
    for (const { id, name } of column.options) box.append(new Option(name, id));
    const pin = element("button", "pin", "📌");
    pin.title = PIN;
    pin.setAttribute("aria-label", PIN);
    const dash = element("span", "none", "—");
    cell.append(box, dash);
    if (column.free) cell.append(pin);

    box.onchange = () => {
      const id = box.value === "" ? null : Number(box.value);
      return inTurn(() => columns()[at].save(current(), id)).then(() => say("تم الحفظ"));
    };
    pin.onclick = () => {
      box.focus();
      return inTurn(() => columns()[at].free(current())).then(() => say("تم إلغاء التثبيت"));
    };
    return row => {
      const { now, others, busy, isProblem } = columns()[at];
      const value = now(row);
      box.hidden = !value;
      dash.hidden = !!value;
      pin.hidden = !value?.fixed;
      if (!value) return;
      box.value = value.id ?? "";
      box.classList.toggle("empty", value.id === null);
      if (!others) return;
      for (const option of box.options) {
        if (option.value === "") continue;
        const id = Number(option.value);
        const groups = others(row, id).map(other => other.title).join("، ");
        const text = nameOf(column.options, id) + (groups && ` — ${busy}: ${groups}`);
        if (option.text !== text) option.text = text;
      }
      const isTwice = value.id !== null && others(row, value.id).length > 0;
      box.title = isTwice ? box.selectedOptions[0].text : "";
      box.classList.toggle("empty", value.id === null || isTwice && !isProblem);
      if (isTwice && isProblem) box.setAttribute("aria-invalid", "true");
      else box.removeAttribute("aria-invalid");
    };
  });
  line.update = row => { for (const update of updates) update(row); };
  return line;
}

function show() {
  // Another window added or removed a group.
  if (page.rows.length !== lines.size || page.rows.some(row => !lines.has(row.id))) {
    lines.clear();
    for (const row of page.rows) lines.set(row.id, makeLine(row));
    place("groups").replaceChildren(...lines.values());
  }
  for (const row of page.rows) lines.get(row.id).update(row);
  showNumbers();
  showMessages();
  const isStill = page.messages.some(({ groups }) => groups.join() === marked.join());
  mark(isStill ? marked : []);
}

function showNumbers() {
  const used = new Set(page.rows.map(row => row.room_id).filter(id => id !== null)).size;
  const number = (name, value) => {
    const place = element("span", "", name + ": ");
    place.append(element("b", "", value));
    return place;
  };
  place("numbers").replaceChildren(
    number("الحجرات المستعملة", `${used} من ${page.rooms.length}`),
    ...page.teachers.filter(teacher => !page.kinds.find(kind => kind.id === teacher.kind_id).homeroom)
      .map(teacher => number(teacher.name, teacher.hours)),
    element("span", "none", "📌 اخترته أنت: الاقتراح لا يغيّره. اضغط عليه لإلغاء التثبيت."));
}

function showMessages() {
  const items = page.messages.map(({ level, sentence, groups }) => {
    const button = element("button", level, sentence);
    button.onclick = () => goTo(groups);
    return button;
  });
  if (!items.length) {
    const empty = page.rows.flatMap(row => [row.room_id, ...Object.values(row.teachers).map(cell => cell.id)])
      .filter(id => id === null).length;
    items.push(empty ? element("p", "warning", `خانات فارغة: ${empty}. اضغط على «اقتراح توزيع تلقائي» لملئها.`)
      : element("p", "fine", "لا توجد مشكلة في هذا التوزيع."));
  }
  if (advice && page.rows.some(row => row.room_id === null)) items.unshift(element("p", "warning", advice));
  place("messages").replaceChildren(...items.map(item => {
    const line = document.createElement("li");
    line.append(item);
    return line;
  }));
}

function mark(groups) {
  marked = groups;
  for (const [id, line] of lines) line.classList.toggle("marked", groups.includes(id));
}

function goTo(groups) {
  mark(groups);
  const line = lines.get(groups[0]);
  line.scrollIntoView({ block: "center" });
  const boxes = [...line.querySelectorAll("select:not([hidden])")];
  (boxes.find(box => box.matches("[aria-invalid], .empty")) ?? boxes[0]).focus({ preventScroll: true });
}

function showChanges({ changes, messages }) {
  const details = element("div", "changes", "");
  if (messages.length) details.append(element("b", "", "يبقى بعد الاقتراح:"), ...messages.map(text => element("p", "", text)));
  const sheet = document.createElement("table");
  const head = sheet.createTHead().insertRow();
  for (const title of ["الفوج", "", "الآن", "الاقتراح"]) head.append(element("th", "", title));
  const body = sheet.createTBody();
  // First what he already had: that is what he must look at.
  for (const change of [...changes].sort((a, b) => (a.old === null) - (b.old === null))) {
    const { group_id, kind_id, old } = change;
    const list = kind_id === null ? page.rooms : page.teachers;
    const line = body.insertRow();
    if (old !== null) line.className = "new";
    for (const text of [page.rows.find(row => row.id === group_id).title,
                        kind_id === null ? "الحجرة" : nameOf(page.kinds, kind_id),
                        nameOf(list, old) || "فارغ", nameOf(list, change.new) || "فارغ"])
      line.insertCell().textContent = text;
  }
  details.append(sheet);
  const filled = changes.filter(change => change.old === null).length;
  return ask(`خانات فارغة تمتلئ: ${filled}. خانات تتغير: ${changes.length - filled}.`, "حفظ الاقتراح", "إلغاء", details);
}

proposeButton.onclick = async () => {
  proposeButton.disabled = true;
  say("جار البحث عن توزيع...");
  try {
    let isSaved = false;
    await inTurn(async () => {
      page = await load("distribution"); // the names of the changes come from here
      const found = await load("distribution/proposal");
      say("");
      advice = found.advice;
      if (!found.changes.length)
        return say(["لا يوجد ما يغيّره الاقتراح.", ...found.messages].join(" "), found.messages.length > 0);
      if (!await showChanges(found)) return;
      await api("POST", "distribution/proposal", found.changes);
      isSaved = true;
    });
    if (isSaved) say("تم الحفظ");
  } finally {
    proposeButton.disabled = false;
    proposeButton.focus();
  }
};

inTurn(() => {}).then(() => {
  place("titles").append(...["الفوج", ...columns().map(column => column.title)].map(title => element("th", "", title)));
  proposeButton.disabled = place("exchange").disabled = false;
});

// «التالي» fills the empty boxes first, once, and he stays to look at it. What he had is only changed when he says yes.
let isFilled = false;
beforeNext = async () => {
  await last;
  const isEmpty = page.rows.some(row => row.room_id === null || Object.values(row.teachers).some(({ id }) => id === null));
  if (isFilled || !isEmpty) return true;
  isFilled = true;
  say("جار ملء الخانات الفارغة...");
  const found = await load("distribution/proposal");
  say("");
  advice = found.advice;
  if (!found.changes.length) return true;
  if (found.changes.some(({ old }) => old !== null) && !await showChanges(found)) return true;
  await inTurn(() => api("POST", "distribution/proposal", found.changes));
  say("ملأ البرنامج الخانات الفارغة. راجعها، ثم اضغط على «التالي» مرة أخرى.");
  return false;
};

place("exchange").onclick = () => exchangeTeachers(null, async sentence => {
  await inTurn(() => {});
  say(sentence);
  place("exchange").focus();
});

place("undo").onclick = async () => {
  await inTurn(() => api("POST", "exchange/undo", {}));
  say("تم التراجع عن تبديل الأستاذين.");
  place("exchange").focus();
};
