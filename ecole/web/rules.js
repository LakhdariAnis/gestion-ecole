// The page القواعد: each rule is a sentence with three choices. A choice is saved at once.
"use strict";

const place = id => document.getElementById(id);
const MODES = [["strict", "إجبارية"], ["preferred", "مفضلة"], ["off", "ملغاة"]];

let page; // what GET settings/rules gave: see rules() in ecole/settings.py

async function refresh(next) {
  page = next ?? await load("settings/rules");
  place("rules").replaceChildren(...page.rules.map(line));
  fill(place("subject"), page.subjects.filter(subject => !subject.has_edge));
  fill(place("a"), page.subjects);
  fill(place("b"), page.subjects);
}

function fill(select, subjects) {
  const before = select.value;
  select.replaceChildren(new Option("اختر مادة", ""), ...subjects.map(({ id, name }) => new Option(name, id)));
  if (subjects.some(({ id }) => String(id) === before)) select.value = before;
}

function line(rule) {
  const made = element("li", "", "");
  const choices = element("div", "types", "");
  choices.setAttribute("role", "group");
  choices.setAttribute("aria-label", rule.sentence);
  for (const [mode, name] of MODES) {
    if (!rule.modes.includes(mode)) continue;
    const button = element("button", "button", name);
    button.setAttribute("aria-pressed", mode === rule.mode);
    button.onclick = async () => {
      await save(rule.table, { [rule.field]: mode }, rule.id);
      for (const other of choices.children) other.setAttribute("aria-pressed", other === button);
      say("تم الحفظ");
    };
    choices.append(button);
  }
  made.append(element("span", "sentence", rule.sentence), choices);
  const end = element("span", "end", "");
  // The two rules of a pair are removed together: one button, at the first.
  if (rule.table === "subjects" || rule.field === "same_day") {
    const button = element("button", "button remove", "حذف");
    button.setAttribute("aria-label", `حذف: ${rule.sentence}`);
    button.onclick = () => drop(rule);
    end.append(button);
  }
  made.append(end);
  return made;
}

async function drop(rule) {
  if (rule.table === "pairs") {
    if (!await remove("pairs", rule.id)) return;
  } else {
    if (!await ask(`حذف القاعدة: ${rule.sentence}؟`)) return;
    await save("subjects", { edge: "off", edge_rule: 0 }, rule.id);
  }
  await refresh();
  say("تم الحذف");
}

// A new rule is strict: he can choose another mode in the list.
async function add(form, isReady, job) {
  if (!isReady) return say("اختر المادة أولا.", true);
  await job();
  form.reset();
  const before = page.rules;
  await refresh();
  const at = page.rules.findIndex(rule =>
    !before.some(old => ["table", "id", "field"].every(key => old[key] === rule[key])));
  const added = place("rules").children[at];
  added?.classList.add("new");
  added?.scrollIntoView({ block: "nearest" });
  say("تمت الإضافة");
}

place("edge").onsubmit = event => {
  event.preventDefault();
  const id = place("subject").value;
  return add(event.target, id, () => save("subjects", { edge: "strict", edge_rule: 1 }, id));
};

place("pair").onsubmit = event => {
  event.preventDefault();
  const [a, b] = [Number(place("a").value), Number(place("b").value)];
  return add(event.target, a && b, () => save("pairs", { subject_a: a, subject_b: b, [place("field").value]: "strict" }));
};

refresh();
