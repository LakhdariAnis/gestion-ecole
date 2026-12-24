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
    if (answer.headers.get("Content-Type") === "application/pdf") data = await answer.blob();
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
  if (!link || event.defaultPrevented) return;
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
