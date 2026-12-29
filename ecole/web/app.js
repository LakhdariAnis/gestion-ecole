// Shared by every page: load, save, remove, say, ask, and the call that keeps the program open.
"use strict";

const CLOSED = "البرنامج مغلق. افتحه من جديد.";
const BROKEN = "حدث خلل غير متوقع. أعد فتح الصفحة.";

// A sentence for the director. If the page does not catch it, it is shown by itself.
class Refused extends Error {}

async function api(method, path, body) {
  const isFile = body instanceof ArrayBuffer;
  let answer, data;
  try {
    answer = await fetch("/api/" + path, {
      method,
      // Also saved when the page is left at the same moment. The browser refuses this for more than 64 KB.
      keepalive: method !== "GET" && !isFile && !path.startsWith("teachers-file/") && path !== "pdf",
      headers: body && { "Content-Type": isFile ? "application/octet-stream" : "application/json" },
      body: isFile ? body : body && JSON.stringify(body),
    });
    if (/pdf|spreadsheetml/.test(answer.headers.get("Content-Type"))) data = await answer.blob();
    else data = await answer.json();
  } catch {
    showClosed(true);
    throw new Refused(CLOSED);
  }
  showClosed(false);
  // The server asks before a change that takes something away. The answer null means: he said no.
  if (data.question)
    return await ask(data.question, method === "DELETE" ? "حذف" : "نعم") ? api(method, path + "?sure=1", body) : null;
  if (data.broken && !answer.ok) { // the file of the school is damaged or lost: only this page can help
    location.href = "copies.html";
    return new Promise(() => {});
  }
  if (!answer.ok) throw new Refused(data.error);
  return data;
}

const load = table => api("GET", table);
// Without an id a new row is added. Both give back the row as it was saved.
const save = (table, row, id) =>
  id === undefined ? api("POST", table, row) : api("PUT", `${table}/${encodeURIComponent(id)}`, row);
const remove = (table, id) => api("DELETE", `${table}/${encodeURIComponent(id)}`);

function element(tag, className, text) {
  const made = document.createElement(tag);
  made.className = className;
  made.textContent = text;
  return made;
}

function box(className, ...children) {
  const made = element("div", className, "");
  made.append(...children);
  return made;
}

// The top of a printed sheet: the school on the right, the title in the middle, whose sheet it is on the left.
function head(school, title, under, facts) {
  const column = pairs => box("facts", ...pairs.map(([name, value, onScreen]) => {
    const line = element("p", "", `${name}: `);
    line.append(element("b", "", value));
    if (onScreen) line.append(" ", element("span", "on-screen", onScreen));
    return line;
  }));
  return box("head",
    column([[school.word_directorate, school.directorate], [school.word_district, school.district], [school.word_school, school.name]]),
    box("middle", element("p", "", school.header_1), element("p", "", school.header_2),
      element("h2", "", title), element("p", "under", under)),
    column([[school.word_year, school.year], ...facts]));
}

// The signs of the menu, the titles and the buttons: lines on a field of 24 x 24.
const ICONS = {
  home: "M3 11 12 4l9 7M5 10v10h14V10M10 20v-6h4v6",
  teachers: "M12 4a4 4 0 1 0 0 8 4 4 0 0 0 0-8M4 21c0-4 3.6-6.5 8-6.5s8 2.5 8 6.5",
  groups: "M9 4.5a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7M2.5 20c0-3.6 2.9-5.5 6.5-5.5s6.5 1.9 6.5 5.5M16 4.8a3.5 3.5 0 0 1 0 6.4M18 14.5c2.2.8 3.5 2.8 3.5 5.5",
  rooms: "M6 21V3h12v18M3 21h18M14.5 12v1.5",
  links: "M3 4h7v6H3zM14 14h7v6h-7zM10 7h4a3 3 0 0 1 3 3v4M14.5 11.5 17 14l2.5-2.5",
  generate: "M4 5h16v16H4zM4 10h16M8 3v4M16 3v4M12 12.5v6M9 15.5h6",
  sheets: "M7 8V3h10v5M7 17H3V8h18v9h-4M7 14h10v7H7z",
  settings: "M4 7h9M17 7h3M4 17h3M11 17h9M15 5a2 2 0 1 0 0 4 2 2 0 0 0 0-4M9 15a2 2 0 1 0 0 4 2 2 0 0 0 0-4",
  guide: "M12 6C10 4.4 7 4 3 4v14c4 0 7 .4 9 2 2-1.6 5-2 9-2V4c-4 0-7 .4-9 2zM12 6v14",
  add: "M12 5v14M5 12h14",
  remove: "M4 7h16M9 7V4h6v3M6 7l1 14h10l1-14M10 11v6M14 11v6",
  edit: "M4 20l1-5L16 4l4 4L9 19zM13.5 6.5l4 4",
  before: "M9 5l7 7-7 7",
  after: "M15 5l-7 7 7 7",
  file: "M6 3h8l5 5v13H6zM14 3v5h5M12.5 11v6M10 14.5l2.5 2.5 2.5-2.5",
  hours: "M4 4h16v16H4zM4 9h16M4 14.5h16M10 4v16",
  times: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18M12 7v5l3.5 2",
  rules: "M4 6l1.5 1.5L8 5M4 13l1.5 1.5L8 12M4 20l1.5 1.5L8 19M12 6.5h8M12 13.5h8M12 20h8",
  school: "M3 21h18M5 21V10l7-5 7 5v11M10 21v-5h4v5",
  copies: "M8 8h12v12H8zM16 8V4H4v12h4",
  absent: "M10 4a4 4 0 1 0 0 8 4 4 0 0 0 0-8M2.5 21c0-4 3.4-6.5 7.5-6.5 1.4 0 2.700 .3 3.800 .8M15.500 15.500l5 5M20.500 15.500l-5 5",
  alert: "M12 3 2 20h20zM12 10v4M12 17v.1",
  afternoon: "M3 18h18M6 18a6 6 0 0 1 12 0M12 4v4M4.5 9.5l2 2M19.5 9.5l-2 2M8 21.5h8",
};

// Puts a sign in front of what is in the element. A new text then goes in its lastChild.
function sign(item, name) {
  item.insertAdjacentHTML("afterbegin",
    `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="${ICONS[name]}"/></svg>`);
  return item;
}

// The menu of every page. The pages of a line that are not in the menu are named after it.
const MENU = [
  ["home", "الصفحة الرئيسية"],
  "معلومات المدرسة",
  ["teachers", "الأساتذة", "import"], ["groups", "الأفواج"], ["rooms", "الحجرات"],
  "التوقيت",
  ["links", "توزيع الأساتذة والحجرات"], ["generate", "إنشاء التوقيت"], ["sheets", "عرض وطباعة"], ["absent", "أستاذ غائب"],
  "",
  ["settings", "الإعدادات", "hours", "subjects", "times", "days", "rules", "kinds", "sets", "school", "copies"],
  ["guide", "دليل الاستعمال"],
];
const LOGO = `<svg viewBox="0 0 48 48" aria-hidden="true"><rect x="1" y="4" width="46" height="42" rx="10" fill="#fff"/>
<path d="M14 1v7M34 1v7" stroke="#e9a13b" stroke-width="4" stroke-linecap="round"/>
<path fill="#2f7fc4" d="M28 14h13v7H28zM7 24h9v7H7z"/><path fill="#e9a13b" d="M7 14h18v7H7z"/>
<path fill="#3d9b5c" d="M34 24h7v7h-7zM7 34h13v7H7z"/><path fill="#c9507f" d="M19 24h12v7H19z"/>
<path fill="#8a63c7" d="M23 34h18v7H23z"/></svg>`;

function drawMenu() {
  const here = location.pathname.slice(1).replace(".html", "") || "home";
  const menu = element("nav", "menu", "");
  menu.setAttribute("aria-label", "القائمة");
  const top = element("div", "logo", "");
  top.innerHTML = LOGO;
  const school = element("p", "", "");
  top.append(school);
  menu.append(top);
  for (const line of MENU) {
    if (typeof line === "string") {
      menu.append(element("p", line ? "" : "space", line));
      continue;
    }
    const [page, name, ...inside] = line;
    const link = sign(element("a", "", name), page);
    link.href = page === "home" ? "/" : page + ".html";
    if (page === here) link.setAttribute("aria-current", "page");
    if (inside.includes(here)) link.setAttribute("aria-current", "true");
    menu.append(link);
  }
  document.body.prepend(menu);
  const title = document.querySelector("header h1");
  if (title) sign(title, { import: "teachers", subjects: "hours", days: "times", kinds: "rules", sets: "rules" }[here] ?? here);
  // Not load(): when the file of the school is broken, copies.html would open itself for ever.
  fetch("/api/school").then(answer => answer.ok ? answer.json() : []).then(rows => {
    const { name = "", year = "" } = Object.fromEntries(rows.map(({ key, value }) => [key, value]));
    school.append(element("b", "", name), element("span", "", year));
  }).catch(() => {});
}
drawMenu();
for (const item of document.querySelectorAll("[data-icon]")) sign(item, item.dataset.icon);

// The message at the bottom. A problem stays until the next message or a click on it.
const message = element("p", "message", "");
message.setAttribute("role", "status");
message.onclick = () => { message.textContent = ""; };
document.body.append(message);
let messageTimer;

function say(text, isProblem = false) {
  clearTimeout(messageTimer);
  message.classList.toggle("problem", isProblem);
  message.textContent = text;
  if (!isProblem) messageTimer = setTimeout(() => { message.textContent = ""; }, 4000);
}

// Ask before anything that deletes. For teachers, groups and rooms the server gives the question itself.
// Else: if (await ask("حذف المستوى؟")) await remove("levels", 3);
// details: an element to show under the question, when nothing is lost.
function ask(question, yes = "حذف", no = "إلغاء", details) {
  const dialog = element("dialog", "", "");
  const buttons = element("form", "buttons", "");
  buttons.method = "dialog";
  const cancel = element("button", "button", no);
  const confirm = element("button", details ? "button main" : "button danger", yes);
  confirm.value = "yes";
  cancel.autofocus = true;
  buttons.append(confirm, cancel);
  dialog.append(element("p", "", question), ...(details ? [details] : []), buttons);
  document.body.append(dialog);
  dialog.showModal();
  return new Promise(resolve => {
    dialog.onclose = () => {
      dialog.remove();
      resolve(dialog.returnValue === "yes");
    };
  });
}

// On the desktop he clicks twice. The second click must not press again, nor press what came under the mouse.
// data-often: a button to press many times in a row.
addEventListener("click", event => {
  if (event.detail < 2 || event.target.closest("[data-often]")) return;
  event.preventDefault();
  event.stopPropagation();
}, true);

// When the program is closed, a link would lead to a page of the browser that does not say what to do.
addEventListener("click", async event => {
  const link = event.target.closest("a[href]");
  if (!link || link.target || event.defaultPrevented) return; // target: a page of the internet, in its own window
  event.preventDefault();
  await load("ping");
  location.href = link.href;
});

// العودة إلى القيم الأصلية: data-reset says for which settings. The server asks first.
for (const button of document.querySelectorAll("[data-reset]"))
  button.onclick = async () => {
    if (await api("POST", "settings/reset", { page: button.dataset.reset })) location.reload();
  };

const closedBar = element("p", "closed", CLOSED);
closedBar.setAttribute("role", "alert");

function showClosed(isClosed) {
  if (!isClosed) return closedBar.remove();
  document.body.prepend(closedBar);
  say(""); // what it says may never end: "searching..."
}

addEventListener("unhandledrejection", event => {
  const refused = event.reason instanceof Refused;
  if (refused) event.preventDefault();
  if (event.reason?.message !== CLOSED) say(refused ? event.reason.message : BROKEN, true);
});

// The program ends by itself 3 minutes after the last call.
setInterval(() => load("ping").catch(() => {}), 15000);

// Back to a page that the browser kept: its numbers may be old.
addEventListener("pageshow", event => { if (event.persisted) location.reload(); });
