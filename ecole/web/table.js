// The list of the pages teachers, groups and rooms. A change in a box is saved at once.
// Tab or Enter saves a name, Esc puts the old one back.
"use strict";

const MOST_AT_ONCE = 50;

// Letters that are often written one for the other, so that a search finds both.
const plain = text => text.replace(/[\u064B-\u0652\u0640]/g, "").replace(/[أإآ]/g, "ا").replace(/ى/g, "ي").replace(/ة/g, "ه");

// table, rows: what GET list/<table> gave
// columns: title, and one of
//   field             a text box
//   field, options    a choice of {id, name}. isFixed: only in a new row. when(row): whether the row has it
//   text(row), none   to read only, and what to show when it is empty
// filter: {field, options}: buttons that show one type at a time
// propose(row, rows): a name for a new row
// nextNames(rows, count): new rows are saved at once with these names, several at a time
function showList({ table, rows, addText, columns, filter, hasSearch, propose, nextNames }) {
  let chosen = null; // the id of the type on show, null: all
  let draft = null; // the new row that is not saved yet

  // One call after the other, so that two quick changes are saved in their order.
  let last = Promise.resolve();
  const inTurn = job => {
    const turn = last.then(job);
    last = turn.catch(() => {});
    return turn;
  };

  const tools = element("div", "tools", "");
  const addButton = element("button", "button main", addText);
  const search = element("input", "", "");
  const count = element("input", "", "");
  const types = element("div", "types", "");
  tools.append(addButton);
  if (nextNames) {
    Object.assign(count, { type: "number", min: 1, max: MOST_AT_ONCE, value: 1 });
    tools.append(labelled("العدد", count));
    count.onkeydown = event => { if (event.key === "Enter") addButton.click(); };
  }
  if (hasSearch) {
    search.type = "search";
    search.oninput = showRows;
    tools.append(labelled("بحث", search));
  }
  if (filter) {
    for (const option of [{ id: null, name: "الكل" }, ...filter.options]) {
      const button = element("button", "button", option.name + " ");
      button.append(element("b", "", ""));
      button.onclick = () => { chosen = option.id; showRows(); };
      button.option = option;
      types.append(button);
    }
  }

  const scroll = element("div", "scroll", "");
  const sheet = document.createElement("table");
  const head = sheet.createTHead().insertRow();
  for (const { title } of columns) head.append(element("th", "", title));
  head.append(document.createElement("td"));
  const body = sheet.createTBody();
  const empty = element("p", "empty", "القائمة فارغة.");
  scroll.append(sheet, empty);
  document.querySelector("main").append(tools, types, scroll);

  function labelled(text, box) {
    const label = element("label", "", text);
    label.append(box);
    return label;
  }

  function showRows() {
    const wanted = plain(search.value.trim());
    let shown = 0;
    for (const line of body.rows) {
      const { row } = line;
      line.hidden = row !== draft
        && (chosen !== null && row[filter.field] !== chosen || !plain(row.name).includes(wanted));
      shown += !line.hidden;
    }
    empty.hidden = shown > 0;
    showCounts();
  }

  function showCounts() {
    for (const button of types.children) {
      const { id } = button.option;
      button.setAttribute("aria-pressed", id === chosen);
      button.lastChild.textContent = id === null ? rows.length : rows.filter(row => row[filter.field] === id).length;
    }
  }

  async function reload() {
    rows = (await load("list/" + table)).rows;
  }

  function drawAll() {
    body.replaceChildren(...rows.map(makeLine));
    showRows();
  }

  // Also the other rows: what they show to read only may have changed.
  function updateAll() {
    for (const line of body.rows) {
      const row = rows.find(row => row.id === line.row.id);
      if (row) line.update(row);
    }
    showCounts();
  }

  function makeLine(row) {
    const line = document.createElement("tr");
    const isNew = row === draft;
    const updates = columns.map(column => makeCell(line, column, isNew));
    line.row = row;
    line.update = next => {
      for (const update of updates) update(next, line.row);
      line.row = next;
    };
    line.update(row);
    const buttons = line.insertCell();
    buttons.className = "do";
    if (isNew) {
      line.className = "new";
      const keep = element("button", "button main", "حفظ");
      const cancel = element("button", "button", "إلغاء");
      keep.onclick = () => saveDraft(line);
      cancel.onclick = dropDraft;
      line.onkeydown = event => { if (event.key === "Escape") dropDraft(); };
      buttons.append(keep, cancel);
    } else {
      const button = element("button", "button remove", "حذف");
      button.onclick = () => removeLine(line);
      buttons.append(button);
    }
    return line;
  }

  // Gives back the function that shows a row in the cell.
  function makeCell(line, column, isNew) {
    const cell = line.insertCell();
    const { field, options } = column;
    if (!field || column.isFixed && !isNew) {
      return row => {
        const text = field ? options.find(option => option.id === row[field]).name : column.text(row);
        cell.textContent = text || (isNew ? "" : column.none);
        cell.classList.toggle("none", !text);
      };
    }
    const box = document.createElement(options ? "select" : "input");
    box.setAttribute("aria-label", column.title);
    if (options) box.append(...options.map(option => new Option(option.name, option.id ?? "")));
    box.onchange = () => isNew ? changeDraft(line, column, box) : change(line, column, box);
    if (!options) {
      box.autocomplete = "off";
      box.onkeydown = event => {
        if (event.key === "Enter") {
          event.preventDefault();
          if (isNew) saveDraft(line);
          else change(line, column, box);
        } else if (event.key === "Escape" && !isNew) {
          box.value = line.row[field];
          box.removeAttribute("aria-invalid");
          say("");
        }
      };
    }
    const dash = element("span", "none", "—");
    cell.append(box, dash);
    return (row, old) => {
      const isOn = !column.when || column.when(row);
      box.hidden = !isOn;
      dash.hidden = isOn;
      if (options) box.value = row[field] ?? "";
      else if (row === old || box.value === old[field]) box.value = row[field]; // else he is writing in it
    };
  }

  const valueOf = (box, options) =>
    options ? options[box.selectedIndex].id : box.value = box.value.trim().replace(/\s+/g, " ");

  async function change(line, { field, options }, box) {
    await inTurn(async () => {
      // Read here: Enter and leaving the box both call this, and the second call must find nothing to do.
      const value = valueOf(box, options);
      if (value === line.row[field]) return box.removeAttribute("aria-invalid");
      let saved;
      try {
        saved = await save(table, { [field]: value }, line.row.id);
      } catch (error) {
        if (options) box.value = line.row[field] ?? "";
        else box.setAttribute("aria-invalid", "true");
        throw error;
      }
      box.removeAttribute("aria-invalid");
      if (!saved) {
        box.value = line.row[field] ?? "";
        return;
      }
      await reload();
      updateAll();
      say("تم الحفظ");
    });
  }

  function changeDraft(line, { field, options }, box) {
    if (line.row !== draft) return; // saved or cancelled in the meantime
    draft.name = valueOf(line.querySelector("input")); // the browser may not have told yet that it changed
    const proposed = propose?.(draft, rows);
    draft[field] = valueOf(box, options);
    if (field !== "name" && draft.name === proposed) draft.name = propose?.(draft, rows) ?? draft.name;
    line.update(draft);
  }

  function dropDraft() {
    draft = null;
    say("");
    drawAll();
    addButton.focus();
  }

  async function saveDraft(line) {
    const box = line.querySelector("input");
    draft.name = valueOf(box);
    await inTurn(async () => {
      if (line.row !== draft) return; // a second press on the button
      let saved;
      try {
        saved = await save(table, draft);
      } catch (error) {
        box.setAttribute("aria-invalid", "true");
        box.focus();
        throw error;
      }
      if (saved) await showNew([saved]);
      else box.focus();
    });
  }

  async function showNew(saved) {
    draft = null;
    search.value = "";
    if (chosen !== null && saved[0][filter.field] !== chosen) chosen = null;
    await reload();
    drawAll();
    const ids = saved.map(row => row.id);
    const lines = [...body.rows].filter(line => ids.includes(line.row.id));
    for (const line of lines) line.classList.add("new");
    lines.at(-1)?.scrollIntoView({ block: "nearest" });
    lines[0]?.scrollIntoView({ block: "nearest" });
    say("تم الحفظ");
    addButton.focus();
  }

  addButton.onclick = async () => {
    if (nextNames) {
      const wanted = Number(count.value);
      if (!Number.isInteger(wanted) || wanted < 1 || wanted > MOST_AT_ONCE)
        return say(`اكتب عددا من 1 إلى ${MOST_AT_ONCE}.`, true);
      count.value = 1;
      return inTurnOrShow(async () => {
        const saved = [];
        try {
          for (const name of nextNames(rows, wanted)) saved.push(await save(table, { name }));
        } finally {
          if (saved.length) await showNew(saved);
        }
      });
    }
    if (!draft) {
      draft = { name: "" };
      for (const { field, options } of columns) if (options) draft[field] = options[0].id;
      if (chosen !== null) draft[filter.field] = chosen;
      draft.name = propose?.(draft, rows) ?? "";
      body.prepend(makeLine(draft));
      showRows();
    }
    scroll.scrollTop = 0;
    const box = body.rows[0].querySelector("input");
    box.focus();
    box.select();
  };

  // Awaited here, so that a refusal reaches the page and is shown.
  async function inTurnOrShow(job) { await inTurn(job); }

  async function removeLine(line) {
    await inTurn(async () => {
      if (!await remove(table, line.row.id)) return;
      const lines = [...body.rows].filter(other => !other.hidden);
      const at = lines.indexOf(line);
      const near = lines[at + 1] ?? lines[at - 1];
      line.remove();
      await reload();
      updateAll();
      showRows();
      say("تم الحذف");
      (near?.querySelector("td.do button") ?? addButton).focus();
    });
  }

  drawAll();
}
