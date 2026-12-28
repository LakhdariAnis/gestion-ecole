// The page مجموعات الحصص: the list, and the window that makes or changes a set.
"use strict";

let subjects; // what GET settings/sets gave: see sets() in ecole/settings.py

function tick(text) {
  const label = element("label", "", "");
  const box = document.createElement("input");
  box.type = "checkbox";
  const some = element("span", "none", "");
  label.append(box, element("span", "", text), some);
  return { label, box, some };
}

// One subject: its box, and the boxes of its sessions. A half box: only some of them are in the set.
function subjectLine({ id, name, sessions }, set) {
  const item = element("li", "", "");
  const whole = tick(name);
  whole.box.checked = set.subjects.includes(id);
  const boxes = sessions.map(session => {
    const made = tick(session.name);
    made.lines = session.lines;
    made.before = session.lines.filter(line => set.lines.includes(line));
    made.box.checked = whole.box.checked || made.before.length === session.lines.length;
    made.box.indeterminate = !made.box.checked && made.before.length > 0;
    made.box.onchange = update;
    return made;
  });
  function update() {
    if (boxes.length) whole.box.checked = boxes.every(({ box }) => box.checked);
    whole.box.indeterminate = !whole.box.checked && boxes.some(({ box }) => box.checked || box.indeterminate);
    whole.some.textContent = whole.box.indeterminate ? "بعض حصصها فقط" : "";
    for (const { box, some } of boxes) some.textContent = box.indeterminate ? "في بعض المستويات فقط" : "";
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
  return { item, id, whole, boxes };
}

async function change(set) {
  const form = element("div", "form set", "");
  const problem = element("p", "refused", "");
  problem.setAttribute("role", "alert");
  const label = element("label", "", "الاسم");
  const name = document.createElement("input");
  Object.assign(name, { autocomplete: "off", maxLength: 80, autofocus: true, value: set.name, disabled: set.fixed });
  label.append(name);
  const lines = subjects.map(subject => subjectLine(subject, set));
  const list = element("ul", "", "");
  list.append(...lines.map(({ item }) => item));
  name.onkeydown = event => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    if (list.querySelector(":checked, :indeterminate")) name.closest("dialog").close("yes");
    else list.querySelector("input")?.focus(); // nothing chosen yet
  };
  form.append(problem, label, element("p", "", "ما فيها: ضع علامة أمام كل مادة تريدها."), list);

  while (await ask(set.id ? "تغيير مجموعة حصص" : "إضافة مجموعة حصص", "حفظ", "إلغاء", form)) {
    const rest = lines.filter(({ whole }) => !whole.box.checked).flatMap(({ boxes }) => boxes);
    try {
      return await api("POST", "settings/set", {
        id: set.id,
        name: name.value,
        subjects: lines.filter(({ whole }) => whole.box.checked).map(({ id }) => id),
        lines: rest.flatMap(({ box, lines, before }) => box.checked ? lines : box.indeterminate ? before : []),
      });
    } catch (error) {
      if (!(error instanceof Refused)) throw error;
      problem.textContent = error.message; // the dialog hides the message at the bottom
    }
  }
  return null;
}

load("settings/sets").then(data => {
  subjects = data.subjects;
  const list = showList({
    table: "sets",
    source: "settings/sets",
    rows: data.rows,
    onData: next => { subjects = next.subjects; },
    addText: "إضافة مجموعة",
    async onAdd() {
      const saved = await change({ name: "", subjects: [], lines: [] });
      if (saved) await list.showNew([saved]);
    },
    action() {
      const button = sign(element("button", "button", "تغيير"), "edit");
      button.onclick = async () => {
        const saved = await change(button.closest("tr").row); // not the row of the beginning: it may have changed
        if (!saved) return;
        await list.refresh();
        say("تم الحفظ");
      };
      return button;
    },
    columns: [
      { title: "الاسم", field: "name" },
      { title: "ما فيها", text: row => row.contents, none: "فارغة، فلا تعمل قواعدها. اضغط على «تغيير» واختر موادها." },
      { title: "القواعد التي تستعملها", text: row => row.rules, none: "لا توجد" },
    ],
  });
});
