// The page القواعد: each rule is a sentence with three choices, saved at once. A window adds or changes a rule of the sessions.
"use strict";

const place = id => document.getElementById(id);
const MODES = [["strict", "إجبارية"], ["preferred", "مفضلة"], ["off", "ملغاة"]];

// name: the type in short. drawing: an example that keeps it: a space between two days, | noon, · another session.
// fill: the sentence with its boxes: a, b, "b?" (may stay empty) and choice. sprint/rules.md says what each type means.
const TYPES = {
  together: { name: "حصة تحتاج إلى حصة أخرى قبلها في نفس اليوم", drawing: "أ··|ب·",
    fill: ["قبل كل حصة من", "b", "تأتي حصة من", "a", "في نفس اليوم"] },
  next: { name: "حصة مباشرة بعد حصة أخرى", drawing: "·أب·",
    fill: ["كل حصة من", "b", "تأتي مباشرة بعد حصة من", "a"] },
  not_same_day: { name: "حصتان لا تجتمعان في نفس اليوم", drawing: "أ·· ·ب·",
    fill: ["حصص", "a", "وحصص", "b", "لا تجتمع في نفس اليوم"] },
  not_next_day: { name: "حصص لا تأتي في يومين متتاليين", drawing: "أ· ·· أ·",
    fill: ["حصص", "a", "لا تأتي في يومين متتاليين، وكذلك حصص", "b?"] },
  part: { name: "حصص في الفترة الأولى من اليوم، أو بعدها", drawing: "·أأ|··",
    fill: ["كل حصة من", "a", "تأتي", "choice"],
    choices: [["first", "في الفترة الأولى من اليوم"], ["second", "بعد الفترة الأولى من اليوم"]] },
  place: { name: "حصص في أول الفترة أو آخرها", drawing: "أ··|··أ",
    fill: ["كل حصة من", "a", "تأتي", "choice"],
    choices: [["first", "في أول الفترة"], ["last", "في آخر الفترة"], ["either", "في أول الفترة أو آخرها"]] },
  not_after: { name: "حصة لا تأتي بعد حصة أخرى في نفس الفترة", drawing: "ب·أ·",
    fill: ["لا تأتي أي حصة من", "b", "بعد حصة من", "a", "في نفس الفترة"] },
  days: { name: "حصص في أيام تختارها", drawing: "·· ·أ ··", fill: ["كل حصة من", "a", "تأتي في أحد الأيام المختارة"] },
};

let page; // what GET settings/rules gave: see rules() in ecole/settings.py

// changed: the id of a rule of the sessions to show
async function refresh(changed) {
  page = await load("settings/rules");
  const part = (title, table) => {
    const list = element("ul", "", "");
    list.append(...page.rules.filter(rule => rule.table === table).map(line));
    if (!list.children.length) list.append(element("li", "none", "لا توجد. اضغط على «إضافة قاعدة»."));
    return [element("h2", "", title), list];
  };
  place("rules").replaceChildren(...part("قواعد الحصص", "rules"), ...part("قواعد الأساتذة", "kinds"));
  const at = page.rules.findIndex(rule => rule.table === "rules" && rule.id === changed);
  if (at < 0) return;
  const made = place("rules").querySelectorAll("li")[at];
  made.classList.add("new");
  made.scrollIntoView({ block: "nearest" });
  made.querySelector(".end .button").focus({ preventScroll: true });
}

// A sentence, with the names in it easy to find.
function written(text, className) {
  const made = element("span", className, "");
  made.append(...text.split(/(«[^»]*»)/).map((part, i) => i % 2 ? element("b", "", part) : part));
  return made;
}

function line(rule) {
  const made = element("li", "", "");
  made.dataset.mode = rule.mode;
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
      made.dataset.mode = mode;
      say("تم الحفظ");
    };
    choices.append(button);
  }
  const end = element("span", "end", "");
  if (rule.about) {
    const edit = sign(element("button", "button", "تعديل"), "edit");
    edit.onclick = async () => {
      const saved = await change(rule.about);
      if (!saved) return;
      await refresh(saved.id);
      say("تم الحفظ");
    };
    const button = element("button", "button remove", "حذف");
    button.onclick = () => drop(rule);
    for (const each of [edit, button]) each.setAttribute("aria-label", `${each.textContent}: ${rule.sentence}`);
    end.append(edit, button);
  }
  made.append(written(rule.sentence, "sentence"), choices, end);
  return made;
}

async function drop(rule) {
  if (!await remove(rule.table, rule.id)) return;
  await refresh();
  place("add").focus({ preventScroll: true });
  say("تم الحذف");
}

function drawing(text) {
  const made = element("span", "drawing", "");
  made.setAttribute("aria-hidden", "true");
  for (const day of text.split(" ")) {
    const box = element("span", "", "");
    for (const sign of day) box.append(sign === "|" ? document.createElement("hr")
      : element("i", { أ: "a", ب: "b" }[sign] ?? "", sign === "·" ? "" : sign));
    made.append(box);
  }
  return made;
}

// The first window. Gives back the type, or null.
async function chooseType() {
  let chosen = null;
  const types = element("div", "rule-types", "");
  types.append(element("p", "", "كل رسم مثال صحيح: «أ» و«ب» حصص تختارها أنت، والمربع الفارغ أي حصة أخرى. كل إطار يوم، والخط فيه منتصف النهار."));
  for (const [type, { name, drawing: text }] of Object.entries(TYPES)) {
    const button = element("button", "", "");
    button.append(drawing(text), element("b", "", name));
    button.autofocus = !types.querySelector("button");
    button.onclick = () => {
      chosen = type;
      button.closest("dialog").close("yes");
    };
    types.append(button);
  }
  await ask("إضافة قاعدة: ماذا تريد؟", "نعم", "إلغاء", types);
  return chosen;
}

function chooser(name, options) {
  const made = document.createElement("select");
  made.setAttribute("aria-label", name);
  made.append(...options);
  return made;
}

// The sets and the subjects, for one box of the sentence. Its value: "set 3" or "subject 9".
function sessions(name, side, about, isOptional) {
  const group = (label, kind, rows) => {
    const made = document.createElement("optgroup");
    made.label = label;
    made.append(...rows.map(row => new Option(row.name, `${kind} ${row.id}`)));
    return made;
  };
  const made = chooser(name, [new Option(isOptional ? "(لا شيء)" : "اختر", ""),
    group("مجموعات الحصص", "set", page.sets), group("المواد", "subject", page.subjects)]);
  const kind = ["set", "subject"].find(kind => about[`${kind}_${side}`]);
  if (kind) made.value = `${kind} ${about[`${kind}_${side}`]}`;
  return made;
}

function ticks(title, rows, chosen) {
  const made = element("fieldset", "ticks", "");
  made.append(element("legend", "", title), ...rows.map(({ id, name }) => {
    const label = element("label", "", "");
    const box = document.createElement("input");
    Object.assign(box, { type: "checkbox", value: id, checked: chosen.includes(id) });
    label.append(box, name);
    return label;
  }));
  return { made, ids: () => [...made.querySelectorAll(":checked")].map(box => Number(box.value)) };
}

// The second window. about: a rule as settings/rules gives it, or only a type. Gives back what was saved, null: nothing,
// or "other": he wants another type.
async function change(about) {
  const type = TYPES[about.type], boxes = {};
  const form = element("div", "form rule", "");
  const fill = element("div", "fill", "");
  for (const part of type.fill) {
    const side = part.replace("?", "");
    if (side === "choice") boxes.choice = chooser("المكان", type.choices.map(([value, name]) => new Option(name, value)));
    else if (side === "a" || side === "b") boxes[side] = sessions(boxes.a || boxes.b ? "الحصص الأخرى" : "الحصص", side, about, side !== part);
    else {
      fill.append(element("span", "", part));
      continue;
    }
    fill.append(boxes[side]);
  }
  if (boxes.choice && about.choice) boxes.choice.value = about.choice;
  fill.querySelector("select").autofocus = true;
  const days = about.type === "days" && ticks("الأيام", page.days, about.days ?? []);
  const levels = ticks("المستويات", page.levels, about.levels ?? page.levels.map(({ id }) => id));
  const result = element("div", "result", "");
  result.setAttribute("role", "status");
  form.append(fill, ...(days ? [days.made] : []), levels.made, result);
  let isOther = false;
  if (!about.id) {
    const other = element("button", "button other", "نوع آخر من القواعد");
    other.onclick = () => {
      isOther = true;
      other.closest("dialog").close();
    };
    form.append(other);
  }

  const values = () => {
    const body = { id: about.id ?? null, type: about.type, choice: boxes.choice?.value ?? "", days: days ? days.ids() : [], levels: levels.ids() };
    for (const side of ["a", "b"]) {
      const [kind, id] = boxes[side]?.value.split(" ") ?? [];
      if (id) body[`${kind}_${side}`] = Number(id);
    }
    return body;
  };
  let last = 0; // only the newest answer counts
  const update = async () => {
    const turn = ++last;
    const isEmpty = !boxes.a.value || type.fill.includes("b") && !boxes.b.value || days && !days.ids().length;
    let found;
    if (!isEmpty) {
      try {
        found = await api("POST", "settings/try-rule", values());
      } catch (error) {
        if (!(error instanceof Refused)) throw error;
        found = { problem: error.message };
      }
    }
    if (turn !== last) return;
    if (!found) return result.replaceChildren(element("p", "", days && boxes.a.value ? "اختر الأيام." : "اختر الحصص، ثم تظهر القاعدة هنا."));
    result.replaceChildren(...[
      found.sentence && written(found.sentence, "sentence"),
      found.now && element("p", found.isKept ? "fine" : "warning", found.now),
      found.problem && element("p", "refused", found.problem),
    ].filter(Boolean));
  };
  form.onchange = update;
  update();

  while (await ask(about.id ? "تعديل القاعدة" : "إضافة قاعدة", "حفظ", "إلغاء", form)) {
    last++;
    try {
      const saved = await api("POST", "settings/rule", values());
      if (saved) return saved;
      update();
    } catch (error) {
      if (!(error instanceof Refused)) throw error;
      result.replaceChildren(element("p", "refused", error.message)); // the dialog hides the message at the bottom
    }
  }
  return isOther ? "other" : null;
}

place("add").onclick = async () => {
  let saved = "other";
  while (saved === "other") {
    const type = await chooseType();
    saved = type && await change({ type });
  }
  if (!saved) return;
  await refresh(saved.id);
  say("تمت الإضافة");
};
// The server asks first, with the rules that are missing.
place("inspector").onclick = async () => {
  const done = await api("POST", "settings/inspector", {});
  if (!done) return;
  if (!done.added) return say("كل قواعد السيد المفتش موجودة من قبل.");
  await refresh();
  say("تمت الإضافة. يحترمها البرنامج عندما تنشئ التوقيت من جديد.");
};
sign(place("add"), "add");
refresh();
