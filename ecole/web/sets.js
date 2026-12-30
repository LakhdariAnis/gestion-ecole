// The window that makes or changes a set of sessions. It shows the sessions of the level on show, see hours.js.
"use strict";

function tick(text) {
  const label = element("label", "", "");
  const box = document.createElement("input");
  box.type = "checkbox";
  const some = element("span", "none", "");
  label.append(box, element("span", "", text), some);
  return { label, box, some };
}

// One subject: its box, and the boxes of its sessions in this level. A half box: only some of them are in the set.
function subjectLine({ id, name, sessions }, set, here) {
  const item = element("li", "", "");
  const whole = tick(name);
  const boxes = sessions.map(session => {
    const made = tick(session.name);
    made.lines = session.lines.filter(line => here.has(line));
    made.others = session.lines.filter(line => !here.has(line));
    made.before = made.lines.filter(line => set.subjects.includes(id) || set.lines.includes(line));
    made.box.checked = made.before.length === made.lines.length;
    made.box.indeterminate = !made.box.checked && made.before.length > 0;
    made.box.onchange = update;
    return made;
  }).filter(({ lines }) => lines.length);
  function update() {
    whole.box.checked = boxes.every(({ box }) => box.checked);
    whole.box.indeterminate = !whole.box.checked && boxes.some(({ box }) => box.checked || box.indeterminate);
    whole.some.textContent = whole.box.indeterminate ? "بعض حصصها فقط" : "";
    for (const { box, some } of boxes) some.textContent = box.indeterminate ? "بعضها فقط" : "";
  }
  whole.box.onchange = () => {
    for (const { box } of boxes) Object.assign(box, { checked: whole.box.checked, indeterminate: false });
    update();
  };
  update();
  item.append(whole.label);
  if (boxes.length > 1) {
    const inside = box("sessions", ...boxes.map(({ label }) => label));
    inside.id = `sessions-${id}`;
    const open = element("button", "button", "");
    open.setAttribute("aria-controls", inside.id);
    const show = isOpen => {
      inside.hidden = !isOpen;
      open.textContent = isOpen ? "▲ إخفاء حصصها" : "▼ اختيار حصصها";
      open.setAttribute("aria-expanded", isOpen);
      open.setAttribute("aria-label", `${open.textContent.slice(2)}: ${name}`);
    };
    open.onclick = () => {
      show(inside.hidden);
      if (!inside.hidden) inside.scrollIntoView({ block: "nearest" });
    };
    show(whole.box.indeterminate);
    item.append(open, inside);
  }
  return { item, boxes, elsewhere: sessions.flatMap(({ lines }) => lines.filter(line => !here.has(line))) };
}

// id: of the set, null: a new one. Gives back what was saved, {isRemoved}, or null: nothing changed.
async function changeSet(id) {
  const { rows, subjects } = await load("settings/sets");
  const set = rows.find(row => row.id === id) ?? { name: "", subjects: [], lines: [], rules: "" };
  const levelOf = new Map(page.rows.map(row => [row.id, row.level_id]));
  const here = new Set(page.rows.filter(row => row.level_id === chosen).map(row => row.id));
  const form = element("div", "form set", "");
  const problem = element("p", "refused", "");
  problem.setAttribute("role", "alert");
  const label = element("label", "", id ? "الاسم، في كل المستويات" : "الاسم");
  const name = document.createElement("input");
  Object.assign(name, { autocomplete: "off", maxLength: 80, autofocus: true, value: set.name, disabled: set.fixed });
  label.append(name);
  const lines = subjects.map(subject => subjectLine(subject, set, here)).filter(({ boxes }) => boxes.length);
  const list = element("ul", "", "");
  list.append(...lines.map(({ item }) => item));
  name.onkeydown = event => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    if (list.querySelector(":checked, :indeterminate")) name.closest("dialog").close("yes");
    else list.querySelector("input")?.focus(); // nothing chosen yet
  };
  form.append(problem, label, element("p", "", `ما فيها من حصص ${current().name}:`), list);
  if (set.rules.includes("\n")) form.append(element("p", "used", `تستعملها هذه القواعد:\n${set.rules}`));
  let isRemoved = false;
  if (id && !set.rules && !set.fixed) {
    const button = sign(element("button", "button remove", "حذف المجموعة"), "remove");
    button.onclick = async () => {
      if (!await remove("sets", id)) return;
      isRemoved = true;
      button.closest("dialog").close();
    };
    form.append(button);
  }

  while (await ask(id ? "تعديل مجموعة حصص" : "مجموعة حصص جديدة", "حفظ", "إلغاء", form)) {
    const boxes = lines.flatMap(({ boxes }) => boxes);
    const inSet = ({ box, lines, before }) => box.checked ? lines : box.indeterminate ? before : [];
    // The same sessions in other levels: he says whether they change too.
    const others = lines.flatMap(({ boxes, elsewhere }) => {
      const changed = boxes.filter(made => inSet(made).length !== made.before.length);
      const isWhole = boxes.every(({ box }) => box.checked) || !boxes.some(made => inSet(made).length); // or gone
      return !changed.length ? [] : isWhole ? elsewhere : changed.flatMap(({ others }) => others);
    }).map(line => levelOf.get(line));
    const where = others.length ? await askWhere("هذه الحصص موجودة في مستويات أخرى أيضا. أين تتغير المجموعة؟", [chosen, ...others]) : "here";
    if (!where) continue;
    try {
      return await api("POST", "settings/set-here", { id, name: name.value, level: chosen, lines: boxes.flatMap(inSet), all: where === "all" });
    } catch (error) {
      if (!(error instanceof Refused)) throw error;
      problem.textContent = error.message; // the dialog hides the message at the bottom
    }
  }
  return isRemoved ? { isRemoved } : null;
}
