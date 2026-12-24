// The page النسخ الاحتياطية. It also opens by itself when the file of the school is damaged or lost.
"use strict";

const MAX_FILE = 50_000_000; // as in copies.py
const TOO_BIG = "هذا الملف كبير جدا، وليس نسخة من هذا البرنامج. اختر الملف الذي حفظته من هذه الصفحة.";

const part = id => document.getElementById(id);
const dates = new Intl.DateTimeFormat("ar-DZ-u-nu-latn", { weekday: "long", day: "numeric", month: "long", year: "numeric" });
const dateOf = ({ date }) => dates.format(new Date(date + "T12:00"));

async function restore(file) {
  if (!await api("POST", "copies/restore", { file })) return;
  await refresh();
  say("تم الاسترجاع. رجع كل شيء كما كان في تلك النسخة.");
}

async function refresh() {
  const { broken, last, rows } = await load("copies");
  const good = rows.find(row => row.file === last);
  part("broken").hidden = !broken;
  part("save").hidden = part("how").hidden = part("explain").hidden = part("back").hidden = broken;
  part("last").hidden = !good;
  part("new").hidden = Boolean(good);
  part("last").onclick = () => restore(last);
  part("advice").textContent = good
    ? `آخر نسخة سليمة: ${dateOf(good)} على ${good.time} (${good.reason}). استرجعها لتواصل العمل.`
    : "لا توجد نسخة سليمة على هذا الحاسوب. إذا حفظت نسخة في مكان آخر، اضغط على «فتح نسخة». وإلا فابدأ بمدرسة جديدة.";
  part("none").hidden = rows.length > 0;
  part("rows").replaceChildren(...rows.map(row => {
    const line = document.createElement("tr");
    for (const text of [dateOf(row), row.time, row.reason]) line.insertCell().textContent = text;
    const button = element("button", "button", "استرجاع");
    button.setAttribute("aria-label", `استرجاع نسخة ${dateOf(row)} على ${row.time}`);
    button.onclick = () => restore(row.file);
    const cell = line.insertCell();
    cell.className = "do";
    cell.append(button);
    return line;
  }));
}

part("open").onclick = () => part("file").click();
part("file").onchange = async event => {
  const [file] = event.target.files;
  if (!file) return;
  say("");
  let bytes;
  try {
    if (file.size > MAX_FILE) return say(TOO_BIG, true);
    bytes = await file.arrayBuffer();
  } catch {
    return say("لم نستطع قراءة الملف. تأكد أن مفتاح USB في مكانه، ثم اختر الملف من جديد.", true);
  } finally {
    event.target.value = ""; // the same file can be chosen again
  }
  if (!await api("POST", "copies/open", bytes)) return;
  await refresh();
  say("تم فتح النسخة. كل المعلومات الآن منها.");
};

part("new").onclick = async () => {
  if (await api("POST", "copies/new", {})) location.href = "/";
};

refresh();
