// The rules of the level on show, on the page المستويات: each is a sentence with three choices, saved at once.
// A window adds or changes a rule. The page itself is in hours.js, the window of a set in sets.js.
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

let ruleData; // what GET settings/rules gave: see rules() in ecole/settings.py

const inLevel = () => ruleData.rules.filter(rule => rule.on.includes(chosen));

function showRules() {
  const rules = inLevel();
  place("rules").replaceChildren(...rules.map(line));
  if (!rules.length) place("rules").append(element("li", "none", "لا توجد. اضغط على «إضافة قاعدة»."));
  document.querySelector("[data-part=rules] .summary").textContent = ruleData.levels.find(({ id }) => id === chosen)?.summary ?? "";
}

async function refreshRules() {
  ruleData = await load("settings/rules");
  showRules();
}

// After a change: the rule where he sees it, or the levels where it is now.
async function showSaved(id, text) {
  await refreshRules();
  const at = inLevel().findIndex(rule => rule.id === id);
  if (at < 0) {
    const { on } = ruleData.rules.find(rule => rule.id === id);
    return say(`${text}. هذه القاعدة الآن في: ${levelNames(on)}.`);
  }
  const made = place("rules").children[at];
  made.classList.add("new");
  made.scrollIntoView({ block: "nearest" });
  made.querySelector(".end .button").focus({ preventScroll: true });
  say(text);
}

const levelNames = ids => page.levels.filter(({ id }) => ids.includes(id)).map(({ name }) => name).join("، ");

// "here": only the level on show, "all": all these levels, null: he said no.
async function askWhere(question, levels) {
  let answer = null;
  const choices = box("where", ...[["here", "هذا المستوى فقط", [chosen]], ["all", "كل المستويات", levels]].map(([value, name, ids]) => {
    const button = element("button", "button", "");
    button.append(element("b", "", name), element("span", "", levelNames(ids)));
    button.onclick = () => {
      answer = value;
      button.closest("dialog").close("yes");
    };
    return button;
  }));
  await ask(question, "نعم", "إلغاء", choices);
  return answer;
}

// A rule that acts on other levels too asks first.
const whereOf = (rule, question) => rule.acts.length > 1 ? askWhere(question, rule.acts) : "all";

// A sentence, with the names in it easy to find. sets: {name: id} of the names that open the window of the set.
function written(text, className, sets = {}) {
  const made = element("span", className, "");
  made.append(...text.split(/(«[^»]*»)/).map((part, i) => {
    if (i % 2 === 0) return part;
    const id = sets[part.slice(1, -1)];
    if (!id) return element("b", "", part);
    const button = element("button", "set-name", part);
    button.title = "ما في هذه المجموعة";
    button.onclick = async () => {
      if (!await changeSet(id)) return;
      await act(() => {});
      say("تم الحفظ");
    };
    return button;
  }));
  return made;
}

function line(rule) {
  const made = element("li", "", "");
  made.dataset.mode = rule.mode;
  const choices = element("div", "types", "");
  choices.setAttribute("role", "group");
  choices.setAttribute("aria-label", rule.sentence);
  for (const [mode, name] of MODES) {
    const button = element("button", "button", name);
    button.setAttribute("aria-pressed", mode === rule.mode);
    button.onclick = async () => {
      if (mode === rule.mode) return;
      const where = await whereOf(rule, `«${name}»: هذه القاعدة لعدة مستويات. أين تغيّرها؟\n${rule.sentence}`);
      if (!where) return;
      if (where === "here") { // a rule of its own now, at the end of the list
        const { id } = await api("POST", "settings/rule-here", { id: rule.id, level: chosen, mode });
        return showSaved(id, "تم الحفظ");
      }
      await save("rules", { mode }, rule.id);
      await refreshRules();
      place("rules").children[inLevel().findIndex(({ id }) => id === rule.id)]?.querySelector("[aria-pressed=true]").focus({ preventScroll: true });
      say("تم الحفظ");
    };
    choices.append(button);
  }
  const end = element("span", "end", "");
  const edit = sign(element("button", "button", "تعديل"), "edit");
  edit.onclick = async () => {
    const where = await whereOf(rule, `هذه القاعدة لعدة مستويات. أين تغيّرها؟\n${rule.sentence}`);
    const saved = where && await changeRule(rule.about, where === "here");
    if (saved) await showSaved(saved.id, "تم الحفظ");
  };
  const button = element("button", "button remove", "حذف");
  button.onclick = () => drop(rule);
  for (const each of [edit, button]) each.setAttribute("aria-label", `${each.textContent}: ${rule.sentence}`);
  end.append(edit, button);
  const sets = Object.fromEntries(ruleData.sets.filter(({ id }) => id === rule.about.set_a || id === rule.about.set_b).map(({ id, name }) => [name, id]));
  const sentence = written(rule.sentence, "sentence", sets);
  if (!rule.acts.length) sentence.append(element("small", "", "لا توجد الآن حصص لهذه القاعدة، فلا تغيّر شيئا."));
  made.append(sentence, choices, end);
  return made;
}

async function drop(rule) {
  const where = await whereOf(rule, `حذف القاعدة: ${rule.sentence}؟ هي لعدة مستويات. أين تحذفها؟`);
  if (!where) return;
  if (where === "here") await api("POST", "settings/rule-here", { id: rule.id, level: chosen, mode: null });
  else if (rule.acts.length > 1) await api("DELETE", `rules/${rule.id}?sure=1`); // he said yes already
  else if (!await remove("rules", rule.id)) return;
  await refreshRules();
  place("add-rule").focus({ preventScroll: true });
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

// The sets and the subjects, for one box of the sentence: {made, select, fill}. Its value: "set 3" or "subject 9".
// The last choice makes a new set. A button beside a chosen set opens its window. onChange: after a window changed the sets.
function sessions(name, side, about, isOptional, onChange) {
  const group = (label, kind, rows) => {
    const made = document.createElement("optgroup");
    made.label = label;
    made.append(...rows.map(row => new Option(row.name, `${kind} ${row.id}`)));
    return made;
  };
  const select = chooser(name, []);
  const open = sign(element("button", "button contents", ""), "edit");
  open.title = "ما في هذه المجموعة";
  open.setAttribute("aria-label", open.title);
  let last = "";
  const keep = () => {
    last = select.value;
    open.hidden = !last.startsWith("set ");
  };
  const fill = value => {
    select.replaceChildren(new Option(isOptional ? "(لا شيء)" : "اختر", ""),
      group("مجموعات الحصص", "set", ruleData.sets), group("المواد", "subject", ruleData.subjects), new Option("+ مجموعة جديدة", "new"));
    select.value = value;
    if (select.selectedIndex < 0) select.value = ""; // the set is removed
    keep();
  };
  const show = async id => {
    const saved = await changeSet(id);
    if (!saved) return;
    if (saved.id !== id) last = saved.isRemoved ? "" : `set ${saved.id}`;
    await onChange(() => fill(last));
  };
  select.onchange = event => {
    if (select.value !== "new") return keep();
    event.stopPropagation(); // nothing is chosen yet
    select.value = last;
    show(null);
  };
  open.onclick = () => show(Number(last.split(" ")[1]));
  const kind = ["set", "subject"].find(kind => about[`${kind}_${side}`]);
  fill(kind ? `${kind} ${about[`${kind}_${side}`]}` : "");
  return { made: box("sessions-of", select, open), select, refill: () => fill(last) };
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
// or "other": he wants another type. isHere: only for the level on show, the other levels keep the rule as it is.
async function changeRule(about, isHere) {
  const type = TYPES[about.type], boxes = {}, ofSets = [];
  const form = element("div", "form rule", "");
  const fill = element("div", "fill", "");
  for (const part of type.fill) {
    const side = part.replace("?", "");
    if (side === "choice") boxes.choice = chooser("المكان", type.choices.map(([value, name]) => new Option(name, value)));
    else if (side === "a" || side === "b") {
      const made = sessions(boxes.a || boxes.b ? "الحصص الأخرى" : "الحصص", side, about, side !== part, async refill => {
        ruleData = await load("settings/rules");
        for (const other of ofSets) other.refill();
        refill();
        update();
      });
      ofSets.push(made);
      boxes[side] = made.select;
      fill.append(made.made);
      continue;
    } else {
      fill.append(element("span", "", part));
      continue;
    }
    fill.append(boxes[side]);
  }
  if (boxes.choice && about.choice) boxes.choice.value = about.choice;
  fill.querySelector("select").autofocus = true;
  const days = about.type === "days" && ticks("الأيام", ruleData.days, about.days ?? []);
  const levels = ticks("المستويات", ruleData.levels, about.levels ?? [chosen]);
  const result = element("div", "result", "");
  result.setAttribute("role", "status");
  form.append(fill, ...(days ? [days.made] : []), isHere ? element("p", "", `في ${current().name} فقط. لا يتغير شيء في المستويات الأخرى.`) : levels.made, result);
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
    const body = { id: about.id ?? null, type: about.type, choice: boxes.choice?.value ?? "", days: days ? days.ids() : [], levels: isHere ? [chosen] : levels.ids() };
    if (isHere) body.only = chosen;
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

place("add-rule").onclick = async () => {
  let saved = "other";
  while (saved === "other") {
    const type = await chooseType();
    saved = type && await changeRule({ type });
  }
  if (saved) await showSaved(saved.id, "تمت الإضافة");
};
// The server asks first, with the rules that are missing.
place("inspector").onclick = async () => {
  const done = await api("POST", "settings/inspector", {});
  if (!done) return;
  if (!done.added) return say("كل قواعد السيد المفتش موجودة من قبل.");
  await act(() => {}); // the box «في الفترة الأولى» of some sessions changed too
  say("تمت الإضافة. يحترمها البرنامج عندما تنشئ التوقيت من جديد.");
};
sign(place("add-rule"), "add");
