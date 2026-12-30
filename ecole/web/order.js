// The order in the week, part 2 of the level page: the sessions of a subject are cards in numbered boxes.
// Click a card, then its new box. Every change saves the whole order of this subject. sprint/rules.md says what it means.
"use strict";

const ARROWS = { any: "في أي وقت بعدها", day: "في نفس اليوم", next: "مباشرة بعدها" };
const TONES = ["#cfe3f7", "#d6f0da", "#fff0b8", "#ffd9c2", "#e6d6fb", "#c8eeee", "#fbd0e2", "#dde3a8"];

let orderSubject; // the id of the subject on show
let picked = null; // the card that waits for its box: {line, box}, box -1: a free one

function showOrder() {
  const lines = page.rows.filter(line => line.level_id === chosen);
  const subjects = page.subjects.filter(({ id }) => lines.some(line => line.subject_id === id));
  const orders = page.orders.filter(order => order.level_id === chosen);
  document.querySelector("[data-part=order] .summary").textContent = orders.length
    ? subjects.filter(({ id }) => orders.some(order => order.subject_id === id)).map(({ name }) => name).join("، ")
    : "لا يوجد ترتيب: البرنامج حر";
  if (!subjects.some(({ id }) => id === orderSubject)) {
    picked = null;
    const sessions = subject => lines.filter(line => line.subject_id === subject.id).reduce((sum, line) => sum + line.count, 0);
    // The one that has an order, else the one with the most sessions.
    orderSubject = (subjects.find(({ id }) => orders.some(order => order.subject_id === id))
      ?? subjects.toSorted((a, b) => sessions(b) - sessions(a))[0])?.id;
  }
  place("order-subjects").replaceChildren(...subjects.map(({ id, name }) => {
    const button = element("button", "button", name);
    button.setAttribute("aria-pressed", id === orderSubject);
    button.onclick = () => {
      orderSubject = id;
      picked = null;
      showOrder();
      place("order-subjects").querySelector("[aria-pressed=true]").focus();
    };
    return button;
  }));
  if (!orderSubject) {
    place("order").replaceChildren(element("p", "empty", "أضف الحصص أولا في «1. الحصص»."));
    place("order-says").replaceChildren();
    return place("order-tools").replaceChildren();
  }
  drawOrder(orders.find(order => order.subject_id === orderSubject), lines.filter(line => line.subject_id === orderSubject), subjects);
}

function drawOrder(order, lines, subjects) {
  const boxes = order?.boxes ?? [];
  const mode = order?.mode ?? "strict";
  const nameOf = id => lines.find(line => line.id === id).label || subjects.find(({ id }) => id === orderSubject).name;
  // Cards of one line have no names of their own: they are numbered in the order of the boxes, the free ones last.
  const given = {};
  const card = (line, at) => {
    const n = given[line] = (given[line] ?? 0) + 1;
    const before = boxes.slice(0, at < 0 ? boxes.length : at).flatMap(box => box.lines).filter(id => id === line).length;
    const name = lines.find(one => one.id === line).count > 1 ? `${nameOf(line)} ${n}` : nameOf(line);
    const button = element("button", "card-of", name);
    button.dataset.line = line;
    button.dataset.box = at;
    const isPicked = picked?.line === line && picked.box === at && !picked.isShown; // of equal cards only one
    if (isPicked) picked.isShown = true;
    button.setAttribute("aria-pressed", isPicked);
    button.onclick = event => {
      event.stopPropagation();
      if (picked && picked.box !== at) return move(at);
      picked = isPicked ? null : { line, box: at, name };
      showOrder();
      // The new button of the same card.
      place("order").querySelectorAll(`.card-of[data-line="${line}"][data-box="${at}"]`)[n - 1 - before].focus();
    };
    return button;
  };

  // What he did is saved, and the card that he moved keeps the keyboard.
  async function keep(next, newMode = mode, focus) {
    picked = null;
    const done = await act(() => api("POST", "hours/boxes", { level: chosen, subject: orderSubject, mode: newMode, boxes: next }));
    if (!done) return; // he said no
    place("order").querySelector(focus)?.focus();
    say("تم الحفظ");
  }

  // to: a box, -1 for the free cards, or {before: n} for a new box.
  function move(to) {
    const { line, box: from } = picked;
    if (to === from) return;
    const next = boxes.map(box => ({ arrow: box.arrow, lines: [...box.lines] }));
    const source = next[from];
    let target = next[to];
    if (typeof to === "object") {
      target = { arrow: "any", lines: [] };
      if (to.before > 0) next[to.before - 1].arrow = "any";
      next.splice(to.before, 0, target);
    }
    source?.lines.splice(source.lines.indexOf(line), 1);
    target?.lines.push(line);
    if (source && !source.lines.length) { // an empty box goes; he never said more about its two neighbours
      const at = next.indexOf(source);
      if (at > 0) next[at - 1].arrow = "any";
      next.splice(at, 1);
    }
    keep(next, mode, `.card-of[data-line="${line}"][data-box="${next.indexOf(target)}"]`);
  }

  const slot = at => {
    const made = element("span", "slot", "");
    if (picked) {
      const here = element("button", "here", "خانة جديدة هنا");
      here.setAttribute("aria-label", `خانة جديدة ${at ? `بعد الخانة ${at}` : "قبل الخانة 1"} لحصة ${picked.name}`);
      here.onclick = () => move({ before: at });
      made.append(here);
    } else if (at) {
      const arrow = element("button", "arrow", ARROWS[boxes[at - 1].arrow]);
      arrow.prepend(element("b", "", "←"));
      arrow.dataset.often = ""; // three clicks in a row go round
      arrow.setAttribute("aria-label", `من الخانة ${at} إلى الخانة ${at + 1}: ${ARROWS[boxes[at - 1].arrow]}. اضغط للتغيير`);
      arrow.onclick = () => {
        const keys = Object.keys(ARROWS);
        const next = boxes.map((box, i) => i === at - 1 ? { ...box, arrow: keys[(keys.indexOf(box.arrow) + 1) % keys.length] } : box);
        keep(next, mode, `.boxes li:nth-child(${at + 1}) .arrow`);
      };
      made.append(arrow);
    }
    return made;
  };

  // A box, or the place of the free cards, takes the card that waits.
  const target = (made, at) => {
    if (!picked || picked.box === at) return;
    made.classList.add("target");
    made.onclick = () => move(at);
  };

  if (picked) picked.isShown = false;
  const list = element("ol", "boxes", "");
  list.append(...boxes.map(({ lines: cards }, at) => {
    const number = element("button", "number", at + 1);
    number.setAttribute("aria-label", picked ? `ضع ${picked.name} في الخانة ${at + 1}` : `الخانة ${at + 1}`);
    number.onclick = event => {
      event.stopPropagation();
      if (picked) move(at);
    };
    const made = box("box", number, ...cards.map(line => card(line, at)));
    made.style.setProperty("--tone", TONES[at % TONES.length]);
    target(made, at);
    const item = document.createElement("li");
    item.append(slot(at), made);
    return item;
  }));

  const free = box("free", element("b", "", "حرة (في أي وقت):"));
  for (const line of lines) {
    const boxed = boxes.flatMap(box => box.lines).filter(id => id === line.id).length;
    for (let i = boxed; i < line.count; i++) free.append(card(line.id, -1));
  }
  target(free, -1);
  if (picked && picked.box !== -1) {
    const here = element("button", "button", "اجعلها حرة");
    here.onclick = event => {
      event.stopPropagation();
      move(-1);
    };
    free.append(here);
  }
  const last = element("button", "button new-box", "خانة جديدة");
  last.onclick = event => {
    event.stopPropagation();
    if (!picked) return say("اضغط أولا على الحصة التي تريد وضعها في الخانة الجديدة.", true);
    move({ before: boxes.length });
  };
  free.append(last);
  place("order").replaceChildren(list, free);

  const tools = [];
  if (order) {
    const modes = element("div", "types", "");
    modes.setAttribute("role", "group");
    modes.setAttribute("aria-label", "هذا الترتيب");
    for (const [value, name] of MODES) {
      const button = element("button", "button", name);
      button.setAttribute("aria-pressed", value === mode);
      button.onclick = () => value !== mode && keep(boxes, value, "#order .number");
      modes.append(button);
    }
    const drop = element("button", "button remove", "حذف الترتيب");
    drop.onclick = async () => {
      picked = null;
      if (await act(() => api("POST", "hours/boxes", { level: chosen, subject: orderSubject, mode, boxes: [] }))) say("تم الحذف");
    };
    tools.push(modes, drop);
  }
  place("order-tools").replaceChildren(...tools);
  place("order-says").replaceChildren(...order
    ? [...order.problems.map(text => element("p", "refused", text)), element("p", order.isKept ? "fine" : "warning", order.now)]
    : [element("p", "", "اضغط على حصة، ثم على «خانة جديدة».")]);
}

place("suggest").onclick = async () => {
  picked = null;
  const done = await act(() => api("POST", "hours/suggest", { level: chosen }));
  if (!done) return;
  if (!done.added) return say("لا يوجد ترتيب مقترح لمادة بلا ترتيب في هذا المستوى.");
  say("تمت الإضافة. يحترم البرنامج الترتيب عندما تنشئ التوقيت من جديد.");
};

addEventListener("keydown", event => {
  if (event.key !== "Escape" || !picked || document.querySelector("dialog")) return;
  const { line, box: at } = picked;
  picked = null;
  showOrder();
  place("order").querySelector(`.card-of[data-line="${line}"][data-box="${at}"]`)?.focus();
});
