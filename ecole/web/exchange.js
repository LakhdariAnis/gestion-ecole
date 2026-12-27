// The window «تبديل أستاذين», on توزيع الأساتذة والحجرات and on a teacher's sheet. The server judges: ecole/exchange.py.
"use strict";

// first: the id of the first teacher, or null. saved(sentence): called after a save, to draw the page again.
async function exchangeTeachers(first, saved) {
  const GOOD = "✓ يمكن التبديل. التوقيت لا يتغير.";
  const BUSY = "البرنامج ينشئ التوقيت الآن. الحل: انتظر حتى ينتهي، ثم اطلب التبديل.";
  const SIGN = { warning: "!", clash: "✕" };
  await api("POST", "exchange/cancel", {}); // a repair of a window that was left
  const { kinds, teachers, rows } = await load("distribution");

  const dialog = element("dialog", "exchange", "");
  const title = element("h2", "", "تبديل أستاذين");
  title.id = "exchange-title";
  dialog.setAttribute("aria-labelledby", title.id);

  const sides = [0, 1].map(at => {
    const select = document.createElement("select");
    const label = element("label", "", ["الأستاذ الأول", "الأستاذ الثاني"][at]);
    label.append(select);
    const boxes = element("fieldset", "", "");
    const side = element("div", "side", "");
    side.append(label, boxes);
    return { side, select, boxes };
  });
  const pair = element("div", "pair", "");
  pair.append(...sides.map(({ side }) => side));
  const result = element("div", "result", "");
  result.setAttribute("aria-live", "polite");

  const button = (className, text) => {
    const made = element("button", className, text);
    made.type = "button";
    return made;
  };
  const main = button("button main", "تبديل");
  const enough = button("button main", "اكتفِ بهذه النتيجة");
  const longer = button("button", "");
  const close = button("button", "إلغاء");
  const buttons = element("div", "buttons", "");
  buttons.append(main, enough, longer, close);
  dialog.append(title, pair, result, buttons);

  const teacherOf = id => teachers.find(teacher => teacher.id === id);
  const chosen = () => sides.map(({ select }) => Number(select.value) || null);
  const body = () => ({
    teachers: chosen(),
    groups: sides.map(({ boxes }) => [...boxes.querySelectorAll("input:checked")].map(box => Number(box.value))),
  });
  let grade = null; // of the last look
  let ready = false; // a repair waits for حفظ
  let asked = 0; // only the answer of the last question counts
  let timer;
  let started = Promise.resolve(); // the call that started the repair: cancel comes after it

  function lines(...all) {
    result.replaceChildren(...all.map(([className, text]) => element("p", className, text)));
  }

  function buttonsFor({ mainText, on = true, canStop = false, more = null } = {}) {
    main.hidden = !mainText;
    main.textContent = mainText ?? "";
    main.disabled = !on;
    enough.hidden = !canStop;
    longer.hidden = !more;
    longer.textContent = `المواصلة لمدة أطول (${more})`;
  }

  const lock = isLocked => {
    for (const { select, boxes } of sides) select.disabled = boxes.disabled = isLocked;
  };

  // Every refusal is shown in the window: the message of the page is under it.
  async function call(job) {
    try {
      return await job();
    } catch (error) {
      if (!(error instanceof Refused)) throw error;
      clearTimeout(timer);
      ready = false;
      lock(false);
      lines(["stop", error.message]);
      buttonsFor({ mainText: "تبديل", on: false });
      if (error.message === CLOSED) timer = setTimeout(back, 2000);
    }
  }

  // The program was closed: a repair is lost. When it is open again, the window begins again with the same teachers.
  async function back() {
    try {
      await load("ping");
    } catch {
      if (dialog.open) timer = setTimeout(back, 2000);
      return;
    }
    if (dialog.open) look();
  }

  async function look() {
    const turn = ++asked;
    ready = false;
    grade = null;
    buttonsFor({ mainText: "تبديل", on: false });
    if (chosen().includes(null)) return lines();
    await call(async () => {
      const judged = await api("POST", "exchange/look", body());
      if (turn !== asked) return;
      grade = judged.grade;
      if (grade === "good") lines(["fine", GOOD]);
      else lines(...judged.reasons.map(text => [grade === "clash" ? "stop" : "warning", `${SIGN[grade]} ${text}`]));
      buttonsFor({ mainText: grade === "clash" ? "تبديل وتصحيح التوقيت" : "تبديل" });
    });
  }

  function fillGroups(at) {
    const { boxes } = sides[at];
    const teacher = teacherOf(chosen()[at]);
    const groups = teacher ? rows.filter(row => row.teachers[teacher.kind_id]?.id === teacher.id) : [];
    const items = groups.map(row => {
      const box = document.createElement("input");
      box.type = "checkbox";
      box.checked = true;
      box.value = row.id;
      box.onchange = look;
      const label = element("label", "", "");
      label.append(box, row.title);
      return label;
    });
    boxes.replaceChildren(element("legend", "", teacher ? `أفواج ${teacher.name}` : "الأفواج"), ...items);
    if (teacher && !items.length) boxes.append(element("p", "none", "بدون فوج"));
  }

  function fillTeachers(at, list) {
    const { select } = sides[at];
    select.replaceChildren(new Option("اختر الأستاذ", ""), ...kinds.flatMap(kind => {
      const options = list.filter(teacher => teacher.kind_id === kind.id).map(({ name, id }) => new Option(name, id));
      if (!options.length) return [];
      const group = document.createElement("optgroup");
      group.label = kind.name;
      group.append(...options);
      return [group];
    }));
  }

  // The second one is of the same type as the first.
  function fillSecond() {
    const teacher = teacherOf(chosen()[0]);
    const others = teacher ? teachers.filter(other => other.kind_id === teacher.kind_id && other !== teacher) : [];
    const before = chosen()[1];
    fillTeachers(1, others);
    sides[1].select.value = others.some(other => other.id === before) ? before : "";
    sides[1].select.disabled = !others.length;
    fillGroups(1);
    return !teacher || others.length;
  }

  sides[0].select.onchange = () => {
    fillGroups(0);
    const hasOther = fillSecond();
    look();
    if (!hasOther) lines(["warning", "لا يوجد أستاذ آخر من نفس النوع."]);
  };
  sides[1].select.onchange = () => {
    fillGroups(1);
    look();
  };

  async function done(sentence) {
    asked++;
    dialog.close();
    await saved(sentence);
  }

  // What the server says about the repair, every second while it runs.
  function follow(state) {
    clearTimeout(timer);
    if (!dialog.open) return;
    if (state.running) {
      lines(["plain", `جار تصحيح التوقيت: ${state.seconds}. المدة القصوى للبحث: ${state.limit}.`],
        ...(state.full ? [["fine", "يوجد توقيت كامل. نبحث الآن عن توقيت أحسن."]] : []));
      buttonsFor({ canStop: state.full });
      timer = setTimeout(() => call(async () => follow(await load("exchange"))), 1000);
      return;
    }
    if (state.ready) {
      ready = true;
      lines(["fine", state.moved], ["plain", "لم يحفظ شيء بعد. اضغط على «حفظ» أو «إلغاء»."]);
      buttonsFor({ mainText: "حفظ" });
      return main.focus();
    }
    lock(false);
    const found = state.found.map(({ sentence }) => ["stop", sentence]);
    lines(...(found.length || state.longer ? found : [["warning", BUSY]]));
    buttonsFor({ mainText: "تبديل وتصحيح التوقيت", more: state.longer });
  }

  // A call that starts or stops the run.
  function press(path, sent = {}) {
    clearTimeout(timer);
    started = api("POST", path, sent);
    return call(async () => follow(await started));
  }

  main.onclick = async () => {
    main.disabled = true;
    if (ready) return call(async () => {
      await api("POST", "exchange/accept", {});
      await done("تم حفظ التبديل والتوقيت المصحح.");
    });
    if (grade !== "clash") return call(async () => {
      await api("POST", "exchange", body());
      await done("تم التبديل.");
    });
    lock(true);
    close.focus();
    await press("exchange/repair", body());
  };
  enough.onclick = () => press("exchange/enough");
  longer.onclick = () => {
    lock(true);
    press("exchange/longer");
  };
  close.onclick = () => dialog.close();

  // Closing without a save, also with Esc: the repair stops and its result is forgotten.
  const forget = () => api("POST", "exchange/cancel", {});
  addEventListener("pagehide", forget);
  dialog.onclose = async () => {
    clearTimeout(timer);
    removeEventListener("pagehide", forget);
    dialog.remove();
    await started.catch(() => {});
    await forget();
  };

  fillTeachers(0, teachers);
  sides[0].select.value = teacherOf(first) ? first : "";
  fillGroups(0);
  fillSecond();
  buttonsFor({ mainText: "تبديل", on: false });
  document.body.append(dialog);
  dialog.showModal();
  sides[teacherOf(first) ? 1 : 0].select.focus();
}
