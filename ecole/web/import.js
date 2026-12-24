// The page استيراد من Excel: he picks a file, sees what will be added, and saves it.
"use strict";

const MAX_FILE = 5_000_000; // as in teachers_file.py
const TOO_BIG = "هذا الملف كبير جدا (أكثر من 5 ميغابايت). احفظ قائمة الأساتذة وحدها في ملف جديد، ثم أعد المحاولة.";
const NO_TYPE = "ينقصه النوع";
const STATES = { new: "جديد", exists: "موجود من قبل", twice: "مكرر في الملف" };

const part = id => document.getElementById(id);
let content; // the bytes of the file
let page; // what the server found in it

function show(id) {
  for (const section of document.querySelectorAll("main > section")) section.hidden = section.id !== id;
}

part("choose").onclick = part("other").onclick = () => part("file").click();
part("file").onchange = async event => {
  const [file] = event.target.files;
  if (!file) return;
  if (file.size > MAX_FILE) {
    event.target.value = "";
    return say(TOO_BIG, true);
  }
  let bytes;
  try {
    bytes = await file.arrayBuffer();
  } catch {
    return say("لم نستطع قراءة الملف. أغلقه في Excel، ثم اختره من جديد.", true);
  } finally {
    event.target.value = ""; // the same file can be chosen again
  }
  await read(bytes, {});
};

// choice: what he changed himself
async function read(bytes, choice) {
  say("جار قراءة الملف…");
  const found = await api("POST", "teachers-file/read?" + new URLSearchParams(choice), bytes);
  say("");
  content = bytes;
  page = found;
  for (const row of page.rows) row.isOn = row.state === "new";
  drawColumns();
  drawUnknown();
  drawRows();
  show("preview");
}

function drawColumns() {
  const columns = page.columns.map(({ id, name }) => new Option(name, id));
  const none = () => new Option("لا يوجد", -1);
  const copies = () => columns.map(option => option.cloneNode(true));
  part("sheets").hidden = page.sheets.length < 2;
  part("sheet").replaceChildren(...page.sheets.map((name, i) => new Option(name, i)));
  part("sheet").value = page.sheet;
  part("first").replaceChildren(...copies());
  part("second").replaceChildren(none(), ...copies());
  part("kind").replaceChildren(none(), ...copies());
  part("first").value = page.names[0];
  part("second").value = page.names[1] ?? -1;
  part("kind").value = page.kind;
}

async function readAgain(choice) {
  try {
    await read(content, choice);
  } catch (error) {
    drawColumns();
    throw error;
  }
}
part("sheet").onchange = () => readAgain({ sheet: part("sheet").value });
part("first").onchange = part("second").onchange = part("kind").onchange = () => {
  const names = [part("first").value, part("second").value].filter((id, i, all) => id !== "-1" && all.indexOf(id) === i);
  return readAgain({ sheet: page.sheet, names: names.join(","), kind: part("kind").value });
};

function kindBox(chosen, title) {
  const box = document.createElement("select");
  box.append(new Option("اختر النوع", ""), ...page.kinds.map(({ id, name }) => new Option(name, id)));
  box.value = chosen ?? "";
  box.setAttribute("aria-label", title);
  return box;
}

// A type that the program does not know is asked once, for all rows that have it.
function drawUnknown() {
  const texts = new Set(page.rows.filter(row => row.state === "new" && row.text && !row.kind_id).map(row => row.text));
  part("unknown").hidden = !texts.size;
  part("unknown").replaceChildren(element("b", "", "أنواع لم يعرفها البرنامج. اختر النوع المناسب لكل كتابة:"));
  for (const text of texts) {
    const rows = page.rows.filter(row => row.text === text);
    const label = element("label", "", `«${text}» (${rows.length})`);
    const box = kindBox(null, text);
    box.onchange = () => {
      for (const row of rows) row.kind_id = Number(box.value) || null;
      drawRows();
    };
    label.append(box);
    part("unknown").append(label);
  }
}

// The new ones take the places in the order of the file, each the place of an invented teacher of the same type.
function givePlaces() {
  const free = part("replace").checked ? [...page.invented] : [];
  for (const row of page.rows) {
    const at = row.isOn ? free.findIndex(teacher => teacher.kind_id === row.kind_id) : -1;
    row.place = at < 0 ? null : free.splice(at, 1)[0];
  }
}

function drawRows() {
  givePlaces();
  part("replacing").hidden = !page.invented.length;
  part("rows").replaceChildren(...page.rows.map(row => {
    const line = document.createElement("tr");
    const isNew = row.state === "new";
    const tick = element("input", "", "");
    Object.assign(tick, { type: "checkbox", checked: row.isOn, disabled: !isNew });
    tick.setAttribute("aria-label", `إضافة ${row.name}`);
    const again = () => {
      const at = [...part("rows").rows].indexOf(line);
      const cell = line.contains(document.activeElement) ? document.activeElement.closest("td").cellIndex : 0;
      drawRows();
      part("rows").rows[at].cells[cell].querySelector("input, select")?.focus();
    };
    tick.onchange = () => { row.isOn = tick.checked; again(); };
    line.insertCell().append(tick);
    line.insertCell().textContent = row.name;
    if (isNew) {
      const box = kindBox(row.kind_id, `نوع ${row.name}`);
      box.onchange = () => { row.kind_id = Number(box.value) || null; again(); };
      line.insertCell().append(box);
    } else line.insertCell().textContent = row.text;
    const lacks = isNew && !row.kind_id;
    line.insertCell().textContent = lacks ? NO_TYPE : STATES[row.state];
    line.className = !isNew ? "old" : lacks ? "new" : "";
    line.insertCell().textContent = row.place ? [row.place.name, row.place.groups.join("، ")].filter(Boolean).join(" ← ") : "";
    return line;
  }));
  const count = page.rows.filter(row => row.isOn).length;
  part("count").textContent = `المختارون: ${count}`;
  part("save").disabled = !count;
}
part("replace").onchange = drawRows;

part("save").onclick = async () => {
  const chosen = page.rows.filter(row => row.isOn);
  const lacking = page.rows.findIndex(row => row.isOn && !row.kind_id);
  if (lacking >= 0) {
    const line = part("rows").rows[lacking];
    line.scrollIntoView({ block: "center" });
    line.querySelector("select").focus({ preventScroll: true });
    return say("بعض المختارين ينقصهم النوع. اختر نوع كل واحد، أو أزل العلامة أمام اسمه.", true);
  }
  part("save").disabled = true;
  try {
    const { message } = await api("POST", "teachers-file/save", chosen.map(
      ({ name, kind_id, place }) => ({ name, kind_id, replaces: place?.id ?? null })));
    part("result").textContent = message;
    show("done");
    say("تم الحفظ");
  } finally {
    part("save").disabled = false;
  }
};
