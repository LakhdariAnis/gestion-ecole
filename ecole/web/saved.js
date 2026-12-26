// The window «الجداول المحفوظة», on عرض وطباعة. See ecole/saved.py.
"use strict";

const OPENED_NOTE = "opened"; // the sentence of the server, for the page that is loaded after an opening

async function savedTables() {
  const dialog = element("dialog", "saved", "");
  const title = element("h2", "", "الجداول المحفوظة");
  title.id = "saved-title";
  dialog.setAttribute("aria-labelledby", title.id);

  const button = (className, text, onclick) => {
    const made = element("button", className, text);
    made.type = onclick ? "button" : "submit";
    if (onclick) made.onclick = onclick;
    return made;
  };
  // A name and its button. Enter in the box presses the button.
  const nameForm = (label, value, text, send) => {
    const input = document.createElement("input");
    input.value = value;
    input.maxLength = 60;
    input.autocomplete = "off";
    const box = element("label", "", label);
    box.append(input);
    const made = element("form", "name", "");
    made.append(box, button("button main", text));
    made.onsubmit = event => {
      event.preventDefault();
      call(() => send(input.value));
    };
    return made;
  };

  const problem = element("p", "stop", "");
  problem.setAttribute("role", "alert");
  const save = element("div", "", "");
  const list = element("div", "tables", "");
  const close = button("button", "إغلاق", () => dialog.close());
  const buttons = element("div", "buttons", "");
  buttons.append(close);
  dialog.append(title, save, problem, list, buttons);
  let data;

  // Every refusal is shown in the window: the message of the page is under it.
  async function call(job) {
    problem.textContent = "";
    try {
      await job();
    } catch (error) {
      if (!(error instanceof Refused)) throw error;
      problem.textContent = error.message;
    }
  }

  async function draw() {
    data = await load("saved");
    const form = nameForm("اسم التوقيت الحالي", "", "حفظ الجدول الحالي", async name => {
      await api("POST", "saved", { name });
      await draw();
    });
    const none = element("p", "none", "لا يوجد توقيت لحفظه. أنشئ التوقيت أولا، أو افتح جدولا محفوظا.");
    save.replaceChildren(data.made ? form : none);
    list.replaceChildren(...(data.rows.length ? data.rows.map(line) : [element("p", "none", "لا يوجد جدول محفوظ بعد.")]));
  }

  function line(row) {
    const made = element("div", "one", "");
    const rename = () => {
      const form = nameForm("الاسم الجديد", row.name, "حفظ", async name => {
        await api("PUT", `saved/${row.id}`, { name });
        await draw();
      });
      form.append(button("button", "إلغاء", () => call(draw)));
      made.replaceChildren(form);
      form.querySelector("input").select();
    };
    made.append(element("b", "", row.name), element("span", "", row.date.split("-").reverse().join("/")),
      button("button main", "فتح", () => call(() => open(row))),
      button("button", "مقارنة", () => call(() => compare(row))),
      button("button", "تغيير الاسم", rename),
      button("button danger", "حذف", () => call(async () => {
        if (await remove("saved", row.id)) await draw();
      })));
    return made;
  }

  // What is different since this table, in the same window. The page behind it gets the thick borders.
  async function compare(row) {
    const found = await api("GET", `saved/${row.id}/compare`);
    compared = row.id;
    await reload();
    title.textContent = `ما تغير منذ «${row.name}»`;
    const part = (head, lines) => [element("h3", "", head), ...lines.map(text => element("p", "", text))];
    list.replaceChildren(...(found.sentence ? [element("p", "none", found.sentence)] : [
      ...found.groups.flatMap(group => part(group.title, group.lines)),
      ...(found.teachers.length ? part("الأساتذة", found.teachers) : []),
    ]));
    list.classList.add("different");
    save.hidden = true;
    const back = button("button", "رجوع", () => call(async () => {
      title.textContent = "الجداول المحفوظة";
      list.classList.remove("different");
      save.hidden = false;
      buttons.replaceChildren(close);
      await draw();
    }));
    const see = button("button main", "عرض الأوراق", () => {
      dialog.close();
      showChanged();
    });
    buttons.replaceChildren(...(found.sheets ? [see] : []), back, close);
  }

  // Before the timetable of now is lost: save it, open without saving, or neither.
  function beforeOpen(row) {
    const asked = element("dialog", "saved-ask", "");
    const input = document.createElement("input");
    input.maxLength = 60;
    input.autocomplete = "off";
    const label = element("label", "", "اسم التوقيت الحالي");
    label.append(input);
    const form = element("form", "", "");
    form.method = "dialog";
    const buttons = element("div", "buttons", "");
    for (const [value, className, text] of [["save", "button main", "حفظ ثم فتح"], ["open", "button danger", "فتح بدون حفظ"],
      ["", "button", "إلغاء"]]) {
      const made = element("button", className, text);
      made.value = value;
      made.formNoValidate = value !== "save";
      buttons.append(made);
    }
    input.required = true;
    input.oninvalid = () => input.setCustomValidity("اكتب اسما للتوقيت الحالي.");
    input.oninput = () => input.setCustomValidity("");
    form.append(element("p", "", `التوقيت الحالي غير محفوظ باسم. هل تحفظه قبل فتح «${row.name}»؟`), label, buttons);
    asked.append(form);
    document.body.append(asked);
    asked.showModal();
    return new Promise(resolve => {
      asked.onclose = () => {
        asked.remove();
        resolve({ choice: asked.returnValue, name: input.value });
      };
    });
  }

  async function open(row) {
    data = await load("saved"); // it may have changed in another window
    if (data.unsaved) {
      const { choice, name } = await beforeOpen(row);
      if (!choice) return;
      if (choice === "save") {
        await api("POST", "saved", { name });
        await draw();
      }
    }
    const { sentence } = await api("POST", `saved/${row.id}/open`, {});
    sessionStorage.setItem(OPENED_NOTE, sentence);
    location.reload();
  }

  await draw();
  dialog.onclose = () => {
    dialog.remove();
    reload(); // the list of what to print has the names of the tables
  };
  document.body.append(dialog);
  dialog.showModal();
  (dialog.querySelector("input") ?? close).focus();
}

document.getElementById("saved").onclick = savedTables;

const opened = sessionStorage.getItem(OPENED_NOTE);
if (opened) {
  sessionStorage.removeItem(OPENED_NOTE);
  say(opened, opened.includes("لم يرجع")); // what is left out stays until he clicks it
}
