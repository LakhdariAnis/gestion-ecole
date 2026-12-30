// The page معلومات المؤسسة: the texts of the printed sheets. A change in a box is saved at once.
"use strict";

const TIMES = [[2, "دقيقتين"], [5, "5 دقائق"], [10, "10 دقائق"], [20, "20 دقيقة"], [30, "30 دقيقة"], [60, "60 دقيقة"]];
const boxes = [...document.querySelectorAll("[data-key]")];

async function refresh() {
  const values = Object.fromEntries((await load("school")).map(({ key, value }) => [key, value]));
  for (const box of boxes) {
    const value = values[box.dataset.key] ?? "";
    if (box.options) {
      const others = TIMES.some(([minutes]) => String(minutes) === value) ? [] : [[value, `${value} دقيقة`]];
      box.replaceChildren(...[...TIMES, ...others].map(([minutes, name]) => new Option(name, minutes)));
    }
    box.value = box.saved = value;
  }
}

for (const box of boxes) {
  box.onchange = async () => {
    try {
      const { value } = await save("school", { value: box.value }, box.dataset.key);
      box.value = box.saved = value;
      box.removeAttribute("aria-invalid");
      say("تم الحفظ");
    } catch (error) {
      box.setAttribute("aria-invalid", "true");
      throw error;
    }
  };
  box.onkeydown = event => {
    if (event.key !== "Escape") return;
    box.value = box.saved;
    box.removeAttribute("aria-invalid");
    say("");
  };
}

document.getElementById("season").onclick = async () => {
  if (!await api("POST", "settings/season", {})) return;
  await refresh();
  say("بدأ الموسم الجديد. الخطوة التالية: راجع الأفواج، ثم أنشئ التوقيت.");
};

// The two tabs are one page: the address says which one is open.
function openTab() {
  const open = location.hash === "#words" ? "#words" : "#info";
  for (const part of document.querySelectorAll("main")) part.hidden = `#${part.id}` !== open;
  for (const link of document.querySelectorAll(".tabs a")) {
    if (link.hash === open) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
}
addEventListener("hashchange", openTab);
openTab();

refresh();
