// The page إنشاء التوقيت. The server runs the solver; this page only asks every second where it is.
"use strict";

const place = id => document.getElementById(id);

const FIRST = ["", "shared"]; // the phases of the first step, see ecole/solve.py

function show(state) {
  const wasRunning = !place("running").hidden;
  place("running").hidden = !state.running;
  ready = state.running ? null : state;
  nextButton.hidden = state.running;
  nextButton.classList.toggle("main", !!state.made);
  place("ready").hidden = state.running;
  if (state.running) return showRunning(state);
  showReady(state);
  if (!wasRunning) return;
  refreshStages();
  place("few").checked = true;
  if (state.cancelled) say("تم الإلغاء. لم يتغير التوقيت.");
  (state.made ? place("made") : place("start")).focus();
}

function showRunning({ phase, full, seconds, since, limit, quality }) {
  place("seconds").textContent = seconds;
  const now = phase === "why" ? "لم نجد توقيتا كاملا. نبحث الآن عن السبب."
    : full ? `يوجد توقيت كامل. نبحث الآن عن توقيت أفضل. ينتهي البحث وحده إذا مرت ${limit} بدون توقيت أفضل.`
    : `جار العمل. إذا لم نجد توقيتا كاملا خلال ${limit}، ينتهي البحث.`;
  if (place("now").textContent !== now) place("now").textContent = now; // so that it is read aloud only once
  place("since").hidden = !full || phase === "why";
  place("since").textContent = `وُجد أفضل توقيت قبل ${since}.`;
  // quality null: nothing that can be shown, as when the school was changed during the search.
  place("look").hidden = !quality;
  place("quality").hidden = !quality?.length;
  place("quality").textContent = quality?.join(" ") ?? "";
  place("enough").hidden = !full;
  place("steps").hidden = phase === "why";
  const step = full ? 2 : FIRST.includes(phase) ? 0 : 1;
  [...place("steps").children].forEach((item, at) => {
    item.className = at < step ? "done" : "";
    if (at === step) item.setAttribute("aria-current", "step");
    else item.removeAttribute("aria-current");
  });
}

function line({ level, sentence, page }) {
  const item = element(page ? "a" : "p", level, sentence + " ");
  if (page) {
    item.href = page;
    item.append(element("b", "", "افتح الصفحة"));
  }
  return item;
}

// One line for a preferred rule that is not always kept. It opens the places.
function wish({ sentence, kept, places }) {
  const line = element("summary", "warning", sentence + " ");
  line.append(element("b", "", kept));
  const all = element("ul", "", "");
  all.append(...places.map(text => element("li", "", text)));
  const box = document.createElement("details");
  box.append(line, all);
  return box;
}

// The stages that he has not looked at yet. It works anyway.
function showUnseen({ stages }) {
  const names = STAGES.filter((_, at) => at < STAGE && stages[at].state === "todo").map(([page, name]) => {
    const link = element("a", "", name);
    link.href = page + ".html";
    return link;
  });
  place("unseen").hidden = !names.length;
  place("unseen").replaceChildren("مراحل لم تراجعها بعد: ", ...names.flatMap((link, at) => at ? ["، ", link] : [link]), ". يمكنك المتابعة بدونها.");
}
onStages = showUnseen;
if (stagesNow) showUnseen(stagesNow);

// «التالي» makes the timetable first, when there is none.
let ready; // what the server said last, when nothing runs
beforeNext = async () => {
  if (ready?.made || ready?.exists) return true;
  if (!ready) return false;
  if (place("start").disabled) say("لا يمكن إنشاء التوقيت بعد. السبب والحل في الأسطر الحمراء: اضغط عليها.", true);
  else await press("generate");
  return false;
};

function showReady({ made, exists, moved, wishes, empty, old, locked, found, checks, longer, previous }) {
  place("previous").hidden = !previous;
  place("made").hidden = place("sheets").hidden = !made;
  place("made").textContent = made ?? "";
  const items = [...found, ...checks].map(line);
  if (old) items.push(element("p", "warning", old));
  items.push(...wishes.filter(({ places }) => places.length).map(wish));
  const always = wishes.filter(({ places }) => !places.length);
  if (always.length) {
    const line = element("details", "", "");
    const all = element("ul", "", "");
    all.append(...always.map(({ sentence }) => element("li", "", sentence)));
    line.append(element("summary", "fine", `القواعد المفضلة المحترمة في كل التوقيت: ${always.length}`), all);
    items.push(line);
  }
  if (empty) items.push(element("p", "plain", empty));
  if (!made && !items.length) items.push(element("p", "fine", "كل المعلومات جاهزة. اضغط على الزر."));
  if (locked) items.unshift(element("p", "plain", locked));
  if (moved) items.unshift(element("p", "fine", moved));
  place("messages").replaceChildren(...items.map(item => {
    const row = document.createElement("li");
    row.append(item);
    return row;
  }));
  place("messages").hidden = !items.length;

  place("ways").hidden = !exists;

  const start = place("start");
  start.disabled = checks.some(({ level }) => level === "stop");
  start.lastChild.textContent = made ? "إنشاء التوقيت من جديد" : "إنشاء التوقيت";
  // One main button: after a timetable is made, that is عرض وطباعة.
  start.classList.toggle("main", !made && !longer);
  start.classList.toggle("big", !made && !longer);
  place("longer").hidden = !longer || start.disabled;
  place("longer").textContent = `المواصلة لمدة أطول (${longer})`;
  place("longer").classList.toggle("main", !made);
}

let timer;
async function follow() {
  clearTimeout(timer);
  let state = { running: true };
  try {
    state = await load("generate");
    show(state);
  } finally {
    if (state.running) timer = setTimeout(follow, 1000);
  }
}

async function press(path, body = {}) {
  clearTimeout(timer);
  try {
    await api("POST", path, body);
  } finally {
    await follow();
  }
}

place("start").onclick = () => press("generate", place("new").checked ? { new: true } : {});
place("longer").onclick = () => press("generate?sure=1", { longer: true });
place("previous").onclick = async () => {
  if (!await api("POST", "copies/previous", {})) return;
  await follow();
  say("رجع التوقيت السابق.");
};
place("enough").onclick = () => press("generate/enough");
place("cancel").onclick = () => press("generate/cancel");
follow();
showUnsaved();
