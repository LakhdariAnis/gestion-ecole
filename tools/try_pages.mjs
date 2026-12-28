// Try the pages in a real browser without a window, as the director would, on a slow PC. It fails when something is wrong.
//   PLAYWRIGHT=<folder of playwright> node tools/try_pages.mjs [year] [day] [bad] [long] [closed] [disk] [power] [exchange] [saved] [wishes] [absent] [change] [cut] [gone] [full] [rules] [kept] [whole] [old]
// year: the way of a new school year. day: a teacher leaves. bad: a school that cannot work, two clicks.
// exchange: two teachers change their groups.
// saved: timetables saved under names, and opened again.
// wishes: times a teacher cannot work, and hard sessions.
// absent: a teacher is away today: who takes the sessions, and the printed sheet.
// change: Sprint 3 as a whole: save, move, exchange, compare, print what changed, go back; then an absent teacher, a busy time, a hard session.
// cut: closed in the middle of an exchange with repair. gone: a saved table whose teacher and level are gone. full: the disk is full while a table is saved.
// rules: a rule of each type is added, changed, switched and removed, with the mouse and with the keys. kept: a timetable with a new rule.
// whole: Sprint 4 as a whole: a school file of version 0.4.0, the rules of the inspector, a set, a rule, a timetable, a move against a rule, an exchange, print.
// old: a school file of version 0.3.0 with a timetable.
// long: very long names. closed: the program is closed while a page is open. disk: the disk is full. power: the power goes while a timetable is made.
// CHROMIUM=<program>: another browser than the one of playwright.
// GUIDE=<folder>: the pictures of guide.html, made in the way "year".
// SHOTS=<folder>: pictures, a video of the year, and the school as it was at the end. Every way starts from an empty folder; the real data is never touched.
// Linux only: it holds the program to a sixth of 4 processors with systemd, and the solver to 2 threads with taskset.
import { execFileSync, spawn } from "node:child_process";
import { closeSync, copyFileSync, existsSync, mkdirSync, mkdtempSync, openSync, readFileSync, readdirSync, rmSync, writeSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT ?? "playwright");
const ROOT = dirname(dirname(fileURLToPath(import.meta.url)));
const PYTHON = join(ROOT, ".venv/bin/python");
const SHOTS = process.env.SHOTS;
const GUIDE = process.env.GUIDE;
const SLOWER = 6;

let failed = 0;
const python = (code, ...args) => execFileSync(PYTHON, ["-c", code, ...args], { cwd: ROOT, encoding: "utf8" });

// The program, from an empty folder.
class Program {
  constructor(name) {
    this.name = name;
    this.data = mkdtempSync(join(tmpdir(), "ecole-try-"));
    this.memory = { program: 0, solver: 0 };
  }

  async start() {
    const command = ["taskset", "-c", "0-2", PYTHON, "-m", "ecole"];
    // A small disk of its own, that only this program sees: see fill().
    if (this.disk) command.unshift("unshare", "-rm", "sh", "-c", `mount -t tmpfs -o size=${this.disk} disk '${this.data}' && exec "$@"`, "sh");
    this.process = spawn("systemd-run", ["--user", "--scope", "--quiet", "-p", "CPUQuota=67%", ...command], { cwd: ROOT, env: { ...process.env, ECOLE_DATA: this.data, BROWSER: "echo %s" },
      stdio: ["ignore", "pipe", "pipe"] });
    this.process.stderr.on("data", text => { this.errors = (this.errors ?? "") + text; });
    this.url = await new Promise((resolve, reject) => {
      this.process.stdout.on("data", text => { if (String(text).includes("http")) resolve(String(text).trim()); });
      this.process.once("exit", code => reject(new Error(`the program ended: ${code} ${this.errors}`)));
    });
    this.watch = setInterval(() => this.look(), 300);
  }

  children() {
    try {
      return readFileSync(`/proc/${this.process.pid}/task/${this.process.pid}/children`, "utf8").split(" ").filter(Boolean);
    } catch { return []; }
  }

  // The most memory that the program and its solver ever had, in MB.
  look() {
    const most = pid => {
      try { return Math.round(readFileSync(`/proc/${pid}/status`, "utf8").match(/VmHWM:\s+(\d+)/)[1] / 1024); } catch { return 0; }
    };
    const isSolver = pid => { try { return readFileSync(`/proc/${pid}/cmdline`, "utf8").includes("ecole.solve"); } catch { return false; } };
    this.memory.program = Math.max(this.memory.program, most(this.process.pid));
    for (const pid of this.children()) if (isSolver(pid)) this.memory.solver = Math.max(this.memory.solver, most(pid));
  }

  async kill(signal = "SIGKILL") {
    clearInterval(this.watch);
    if (this.process.exitCode !== null || this.process.signalCode) return;
    const ended = new Promise(resolve => this.process.once("exit", resolve));
    this.process.kill(signal);
    await ended;
  }

  // Closed, and opened again with this school file.
  async takeOver(school) {
    await this.kill();
    const file = join(this.data, "ecole.db");
    for (const name of ["", "-wal", "-shm"]) rmSync(file + name, { force: true });
    copyFileSync(school, file);
    await this.start();
  }

  // Until not one byte more goes on the small disk. Gives back a function that makes room again.
  fill() {
    const file = join(`/proc/${this.process.pid}/root`, this.data, "fill");
    const other = openSync(file, "w");
    try { for (;;) writeSync(other, Buffer.alloc(512)); } catch { closeSync(other); }
    return () => rmSync(file);
  }

  // Python that sees the folder of the school, also when it is on a small disk of its own.
  python(code, ...args) {
    const command = [PYTHON, "-c", code, ...args];
    if (this.disk) command.unshift("nsenter", "-t", String(this.process.pid), "-U", "-m", "--preserve-credentials");
    return execFileSync(command[0], command.slice(1), { cwd: ROOT, env: { ...process.env, ECOLE_DATA: this.data }, encoding: "utf8" });
  }

  // Every row that the question gives, straight from the file.
  sql(question) {
    return JSON.parse(this.python("import json,sqlite3,sys; c=sqlite3.connect(f'file:{sys.argv[1]}?mode=ro',uri=True);"
      + "print(json.dumps(c.execute(sys.argv[2]).fetchall()))", join(this.data, "ecole.db"), question));
  }

  // What the checker says, only the strict rules.
  wrong() {
    return JSON.parse(this.python("import json; from ecole import db, check;"
      + "print(json.dumps([str(b) for b in check.check(db.connect()) if b.mode == 'strict']))"));
  }
}

const TIMETABLE = "SELECT group_id, line_id, day_id, start, locked FROM sessions ORDER BY 1, 3, 4";

// Everything that a way needs: the page, and the words for what the director does.
async function open(program, { video = false } = {}) {
  const dir = SHOTS && join(SHOTS, program.name);
  if (dir) mkdirSync(dir, { recursive: true });
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM });
  const context = await browser.newContext({ viewport: { width: 1366, height: 768 }, locale: "ar",
    deviceScaleFactor: GUIDE ? 2 : 1,
    ...(video && dir && { recordVideo: { dir, size: { width: 1366, height: 768 } } }) });
  if (video && !GUIDE) await context.addInitScript(drawMouse);
  const page = await context.newPage();
  page.setDefaultTimeout(15000);
  const slow = await context.newCDPSession(page);
  await slow.send("Emulation.setCPUThrottlingRate", { rate: SLOWER });
  const began = Date.now();
  const log = (...words) => console.log(`${program.name} ${((Date.now() - began) / 1000).toFixed(1).padStart(6)}s`, ...words);
  const check = (what, isRight, more = "") => {
    if (!isRight) failed++;
    log(isRight ? "ok  " : "WRONG", what, more);
  };
  let shots = 0;
  const t = {
    program, browser, context, page, log, check, isClosed: false,
    pause: ms => video ? page.waitForTimeout(ms) : null,
    async shot(label) { if (dir) await page.screenshot({ path: join(dir, `${String(++shots).padStart(2, "0")}-${label}.png`) }); },
    // A part of the page for the guide: from the top right corner of the first element, as wide and high as is given.
    async picture(name, from, width, height) {
      if (!GUIDE) return;
      await page.waitForFunction(() => !document.querySelector(".message").textContent);
      const box = await page.locator(from).first().boundingBox();
      const wide = Math.min(width, box.x + box.width);
      await page.screenshot({ path: join(GUIDE, `guide-${name}.png`),
        clip: { x: box.x + box.width - wide, y: box.y, width: wide, height: Math.min(height, 768 - box.y) } });
    },
    said: text => page.locator(".message", { hasText: text }).waitFor(),
    async yes() {
      const dialog = page.locator("dialog").last();
      await dialog.waitFor();
      log("     asked:", await dialog.locator("p").first().textContent());
      await t.shot("asked");
      await t.pause(900);
      await dialog.locator(".buttons button").first().click();
    },
    // A link, until the next page is complete. Long: nothing of the page may be outside of the window.
    async go(text) {
      const from = page.url(), start = Date.now();
      await page.locator("a", { hasText: text }).first().click();
      await page.waitForURL(url => url.href !== from);
      await page.waitForLoadState("networkidle");
      log(`     ${text}: open in ${Date.now() - start - 500} ms`); // networkidle waits 0.5 s
      await t.fits(text);
    },
    async fits(name) {
      const found = await page.evaluate(() => {
        const root = document.documentElement;
        return [root.scrollWidth - innerWidth, root.scrollHeight - innerHeight];
      });
      if (found.some(more => more > 1)) check(`${name} fits in the window`, false, found.join(" x "));
    },
    async home() {
      await t.go("الصفحة الرئيسية");
      const next = await page.locator("#next").textContent();
      log("     next:", next);
      return next;
    },
    messages: async () => (await page.locator("#messages > li").allTextContents()).map(text => text.trim()),
    shift: async (group, shift) => {
      await page.locator("#groups tr").filter({ has: page.locator("th", { hasText: group }) }).locator("select").first().selectOption({ label: shift });
      await t.said("تم الحفظ");
      await page.waitForTimeout(150);
    },
    async propose() {
      const start = Date.now();
      await page.locator("#propose").click();
      await page.waitForFunction(() => document.querySelector("dialog") || document.querySelector(".message.problem")?.textContent);
      log(`     proposal in ${Date.now() - start} ms`);
      if (await page.locator("dialog").count()) {
        await t.yes();
        await t.said("تم الحفظ");
      } else log("     said:", await page.locator(".message").textContent());
      await page.waitForTimeout(400);
    },
    // Press the button and wait for the end. The time until a first full timetable, and until the end.
    async make() {
      const start = Date.now();
      await page.locator("#start").click();
      if (await page.locator("dialog").waitFor({ timeout: 2000 }).then(() => true, () => false)) await t.yes();
      await page.locator("#running").waitFor();
      await t.shot("running");
      await page.waitForFunction(() => !document.querySelector("#enough").hidden || !document.querySelector("#ready").hidden,
        null, { timeout: 90000 });
      const first = Date.now() - start;
      await page.locator("#ready").waitFor({ timeout: 90000 });
      const made = await page.locator("#made").isVisible();
      log(`     first full timetable ${(first / 1000).toFixed(1)} s, end ${((Date.now() - start) / 1000).toFixed(1)} s`);
      await t.shot(made ? "made" : "not-made");
      for (const text of await t.messages()) log("     -", text);
      return made;
    },
  };
  page.on("pageerror", error => check("no mistake in a page", false, error.message));
  page.on("console", message => {
    if (message.type() === "error" && !/status of (4\d\d|507)|ERR_/.test(message.text())) check("no error", false, message.text());
  });
  page.on("response", answer => { if (answer.status() >= 500 && !t.isBreaking) check("no error of the server", false, answer.url()); });
  await page.goto(program.url, { waitUntil: "networkidle" });
  return t;
}

// Only for the video: where the mouse is.
function drawMouse() {
  addEventListener("DOMContentLoaded", () => {
    const dot = document.createElement("div");
    dot.style.cssText = "position:fixed;z-index:99999;width:26px;height:26px;margin:-13px;border-radius:50%;"
      + "background:#e0800088;border:2px solid #a33;pointer-events:none;left:-50px";
    document.documentElement.append(dot);
    addEventListener("mousemove", event => {
      const top = [...document.querySelectorAll("dialog[open]")].at(-1) ?? document.documentElement;
      if (dot.parentNode !== top) top.append(dot);
      dot.style.left = event.clientX + "px";
      dot.style.top = event.clientY + "px";
    }, true);
  });
}

// A list as a school writes it: a title above, the names in two columns, the types in other words, one name twice.
function excel(folder) {
  const file = join(folder, "teachers.xlsx");
  python(`
import sys
from openpyxl import Workbook
last = "بن سالم,حداد,قاسمي,زروقي,بوعلام,مرابط,شريف,لعمري,بوزيد,سعيدي,دحمان,عمراني,رحماني,بلعيد,منصوري,خليفي".split(",")
first = "أمينة,سمير,نادية,كريم,ليلى,يوسف,سعاد,رشيد,هدى,مراد,فاطمة,جمال,زينب,نبيل,سميرة,طارق".split(",")
kinds = ["لغة عربية"] * 24 + ["رياضة"] * 2 + ["فرنسية"] * 3 + ["انجليزية"] * 2
sheet = (book := Workbook()).active
sheet.append(["قائمة أساتذة المدرسة"]); sheet.append([])
sheet.append(["الرقم", "اللقب", "الاسم", "المادة"])
rows = [[i + 1, last[i % 16], first[(i * 5 + i // 16) % 16], kind] for i, kind in enumerate(kinds)]
for row in rows + [rows[3]]: sheet.append(row)
book.save(sys.argv[1])`, file);
  return file;
}

const NAMES = "[data-session]";

async function import_(t) {
  const { page, program } = t;
  await t.go("الأساتذة");
  await t.go("استيراد من Excel");
  await page.locator("#file").setInputFiles(excel(program.data));
  await page.locator("#preview").waitFor();
  t.log("     ", await page.locator("#count").textContent(), "unknown:", await page.locator("#unknown").isVisible());
  await t.pause(1500);
  await t.shot("preview");
  await t.picture("excel", "#preview .scroll", 900, 330);
  await t.fits("preview");
  await page.locator("#save").click();
  await page.locator("#done").waitFor();
  t.log("     ", await page.locator("#result").textContent());
  await t.go("عرض الأساتذة");
  await t.shot("teachers");
  t.check("31 teachers, no invented name left", program.sql("SELECT count(*), sum(name LIKE '%(%') FROM teachers").join() === "31,0");
}

// An invented school for the pictures. seconds: the longest search.
function invent(program, seconds = 60) {
  program.python("import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); c.executemany('UPDATE school SET value = ? WHERE key = ?', "
    + "[('مدرسة التجربة', 'name'), ('التجربة', 'directorate'), ('1', 'district'), ('', 'director'), (sys.argv[2], 'solver_seconds')]); c.commit()",
    join(program.data, "ecole.db"), String(seconds));
}

const WAYS = {
  async year(program) {
    invent(program);
    const t = await open(program, { video: true }), { page } = t;
    await t.shot("home");
    await t.pause(1200);
    await import_(t);
    await t.home();

    await t.go("توزيع الأساتذة والحجرات");
    await t.shot("links");
    await t.shift("السنة الثانية أ", "الدوام الواحد");
    await t.shift("السنة الرابعة أ", "الدوامين: الفوج الأول");
    await t.propose();
    // One room is missing now. The advice stays on the page while he follows it.
    const advice = async () => (await t.messages()).find(text => text.includes("مثلا")) ?? "";
    t.log("     -", await advice());
    await t.shot("advice");
    await t.pause(1500);
    const [, group, shift] = (await advice()).match(/مثلا: (.+) إلى «(.+)»/) ?? [];
    await t.shift(group, shift);
    t.check("the advice stays after the change", (await advice()).includes(group));
    await t.propose();
    t.check("then every group has a room", (await t.messages()).join().includes("لا توجد مشكلة"), await advice());
    await t.shot("links-after");
    await t.picture("links", ".links header", 800, 340);
    await t.home();

    await t.go("الإعدادات");
    await t.go("المستويات والحجم الساعي");
    await page.locator("#levels button", { hasText: "السنة الثانية" }).click();
    const line = name => page.locator("#lines tbody tr:not([hidden])").filter({ has: page.locator("td:first-child", { hasText: name }) }).first();
    const count = async (name, n) => {
      await line(name).locator("input.number").nth(1).fill(String(n));
      await page.keyboard.press("Tab");
      await t.said("تم الحفظ");
      await page.waitForTimeout(300);
    };
    await count("الرياضيات", 4);
    await t.shot("hours-too-many");
    t.check("the page says that the hours are too many", await page.locator("#totals .stop").count() > 0, (await page.locator("#totals").innerText()).replace(/\s+/g, " "));
    await count("اللغة العربية", 3);
    await t.shot("hours");
    t.check("then the hours fit again", !await page.locator("#totals .stop").count(), (await page.locator("#totals").innerText()).replace(/\s+/g, " "));
    await t.pause(900);
    await t.go("الإعدادات");

    await t.go("الأوقات");
    await page.locator("#levels button", { hasText: "السنة الخامسة" }).click();
    await page.locator("#shifts button", { hasText: "الدوام الواحد" }).click();
    const times = page.locator("#days tr").last().locator("td").nth(2).locator("select");
    await times.nth(0).focus();
    await times.nth(0).selectOption({ label: "12:30" });
    await t.said("تم الحفظ");
    await page.waitForTimeout(400);
    await t.shot("thursday-too-long");
    t.check("the page says that Thursday is too long", await page.locator("#totals .stop").count() > 0);
    await times.nth(1).focus();
    await times.nth(1).selectOption({ label: "14:00" });
    await page.waitForFunction(() => !document.querySelector("#totals .stop"));
    await t.shot("thursday");
    await t.pause(900);
    await t.go("الإعدادات");
    await t.home();

    await t.go("إنشاء التوقيت");
    for (const text of await t.messages()) t.log("     -", text);
    t.check("a timetable is made", await t.make());
    t.check("the checker finds nothing", !program.wrong().length, program.wrong()[0]);
    await t.picture("made", "main", 900, 340);
    await t.pause(900);

    await t.go("عرض وطباعة");
    await t.shot("sheet");
    await t.picture("sheet", "#paper .sheet", 1060, 620);
    await t.pause(1200);
    await page.locator("#edit").click();
    const before = JSON.stringify(program.sql(TIMETABLE));
    let moved = 0;
    for (let at = 0; moved < 3 && at < 12; at++) {
      await page.locator(`${NAMES} .pick`).nth(at * 2).click();
      await page.waitForFunction(() => !document.querySelector("#line").textContent.startsWith("انتظر"));
      const good = page.locator(`${NAMES}[data-grade=good] .pick`);
      if (!moved) await t.shot("places");
      if (!moved && await good.count()) await t.picture("move", "#paper .week", 800, 300);
      if (!await good.count()) { await page.keyboard.press("Escape"); continue; }
      await t.pause(700);
      await good.first().click();
      await page.locator("#line", { hasText: "تم نقل" }).waitFor();
      if (!moved) t.log("     ", await page.locator("#line").textContent());
      moved++;
      await t.pause(500);
    }
    await t.shot("moved");
    t.check("3 sessions moved", moved === 3 && JSON.stringify(program.sql(TIMETABLE)) !== before && !program.wrong().length);
    await page.locator(".day .lock").first().click();
    await page.locator("#line", { hasText: "تم التثبيت" }).waitFor();
    await t.shot("locked");
    await t.pause(900);
    const LOCKED = "SELECT group_id, line_id, day_id, start FROM sessions WHERE locked ORDER BY 1, 3, 4";
    const locked = program.sql(LOCKED);
    await t.go("أعد إنشاء الباقي");
    t.check("the rest is made again", await t.make());
    t.check(`the ${locked.length} locked sessions stay`, locked.length > 0 && JSON.stringify(program.sql(LOCKED)) === JSON.stringify(locked) && !program.wrong().length);
    await t.pause(700);
    await t.go("عرض وطباعة");

    for (const [list, sheets] of [["groups", 20], ["teachers", 27]]) {
      await page.locator(`[data-list=${list}]`).click();
      await page.locator("#range").selectOption("all");
      if (list === "groups") await t.pause(700);
      const start = Date.now(), download = page.waitForEvent("download");
      await page.locator("#pdf").click();
      const file = join(program.data, `${list}.pdf`), found = await download;
      await found.saveAs(file);
      const pages = Number(execFileSync("pdfinfo", [file], { encoding: "utf8" }).match(/Pages:\s+(\d+)/)[1]);
      t.check(`${found.suggestedFilename()}: ${sheets} pages`, pages === sheets, `${pages} pages, ${Date.now() - start} ms`);
    }
    await t.shot("pdf");
    await t.pause(1200);
    t.check("ready", (await t.home()).startsWith("التوقيت جاهز"));
    await t.shot("home-end");
    await t.picture("home", ".home main", 1092, 330);
    await t.pause(1200);
    return t;
  },

  // A teacher of French leaves in the middle of the year, then the teacher of a group.
  async day(program) {
    const t = await open(program), { page } = t;
    await import_(t);
    await t.home();
    await t.go("توزيع الأساتذة والحجرات");
    await t.propose();
    await t.home();
    await t.go("إنشاء التوقيت");
    await t.make();
    const before = JSON.stringify(program.sql(TIMETABLE)), links = "SELECT group_id, kind_id, teacher_id FROM links ORDER BY 1, 2";
    for (const kind of ["أستاذ اللغة الفرنسية", "أستاذ اللغة العربية"]) {
      const old = program.sql(links);
      if (!await page.locator("#next").count()) await t.home();
      await t.go("الأساتذة");
      await page.locator(".types button", { hasText: kind.replace("أستاذ ", "") }).click();
      await page.locator("tbody tr:not([hidden]) .remove").first().click();
      await t.yes();
      await t.said("تم الحذف");
      await page.locator("header .main").click();
      await page.keyboard.type(`${kind === "أستاذ اللغة الفرنسية" ? "وردة" : "سليم"} الجديد`);
      await page.locator("tr.new .main").click();
      await t.said("تم الحفظ");
      await t.shot("new-teacher");
      await t.home();
      await t.go("توزيع الأساتذة والحجرات");
      for (const text of await t.messages()) t.log("     -", text);
      await t.shot("without");
      await t.propose();
      for (const text of await t.messages()) t.log("     -", text);
      const now = program.sql(links), id = program.sql("SELECT max(id) FROM teachers")[0][0];
      t.check(`${kind}: the new one has the groups of the old one, nothing else changed`,
        now.length === old.length && now.every(([g, k, teacher], i) => old[i][0] === g && old[i][1] === k && (teacher === old[i][2] || teacher === id)));
      t.check("ready at once", (await t.home()).startsWith("التوقيت جاهز"));
      await t.shot("home");
      t.check("the timetable is as before", JSON.stringify(program.sql(TIMETABLE)) === before && !program.wrong().length);
    }
    return t;
  },
};

// Long, but as a person could write it.
const LONG = "عبد الرحمن بن عبد الله بن محمد الأمين المدعو سي الطاهر بن الحاج أحمد زروقي الهاشمي القسنطيني";

Object.assign(WAYS, {
  async bad(program) {
    const t = await open(program), { page } = t;
    const drop = async (list, name) => {
      await t.go(list);
      const names = await page.locator("tbody tr input").evaluateAll(all => all.map(box => box.value));
      await page.locator("tbody tr").nth(names.indexOf(name)).locator(".remove").click();
      await t.yes();
      await t.said("تم الحذف");
      await t.home();
    };
    const windows = () => page.locator("dialog").count();
    const isStopped = async what => {
      if (!await page.locator("#next").count()) await t.home();
      await t.go("إنشاء التوقيت");
      const said = await t.messages();
      for (const text of said) t.log("     -", text);
      t.check(`${what}: it says why and what to do, the button is off`,
        await page.locator("#start").isDisabled() && said.length > 0 && said.every(text => text.includes("الحل") || !text.includes("بدون")));
      await t.shot("stopped");
      await t.home();
      await t.go("عرض وطباعة");
      t.check("no timetable: the page leads to the right one", await page.locator("#problem").isVisible());
      await t.home();
    };

    // two starts
    const again = new Promise(resolve => {
      const second = spawn(PYTHON, ["-m", "ecole"], { cwd: ROOT, env: { ...process.env, ECOLE_DATA: program.data, BROWSER: "echo %s" } });
      let said = "";
      second.stdout.on("data", text => { said += text; });
      second.on("exit", code => resolve([code, said.trim()]));
    });
    t.check("a second start opens the page of the first", JSON.stringify(await again) === JSON.stringify([0, program.url]));

    // one sport teacher, 14 rooms, a group without a teacher
    await t.go("توزيع الأساتذة والحجرات");
    await t.propose();
    await t.home();
    await drop("الأساتذة", "أستاذ(ة) العربية 9");
    await isStopped("a group without a teacher");
    await drop("الأساتذة", "أستاذ(ة) التربية البدنية 2");
    await t.go("توزيع الأساتذة والحجرات");
    await t.propose();
    await isStopped("one sport teacher");
    await drop("الحجرات", "الحجرة 16");
    await drop("الحجرات", "الحجرة 15");
    await t.go("توزيع الأساتذة والحجرات");
    await t.propose();
    await t.shot("14-rooms");
    await isStopped("14 rooms");

    // everything twice
    await page.locator("a.card").first().dblclick();
    await page.waitForURL("**/teachers.html");
    await page.waitForLoadState("networkidle");
    t.check("a card twice opens one page", await page.title() === "الأساتذة");
    const rows = () => page.locator("tbody tr").count();
    let n = await rows();
    await page.locator("header .main").dblclick();
    await page.keyboard.type("نادية قاسمي");
    await page.locator("tr.new .main").dblclick();
    await page.waitForTimeout(700);
    t.check("one teacher added", await rows() === n + 1);
    await page.locator("tbody tr:not([hidden]) .remove").last().dblclick();
    await page.locator("dialog").waitFor();
    t.check("one question", await windows() === 1);
    await page.locator("dialog .buttons button").first().dblclick();
    await page.waitForTimeout(700);
    t.check("one teacher removed", await rows() === n && await windows() === 0);
    await t.home();
    await t.go("الحجرات");
    n = await rows();
    await page.locator(".tools .main").dblclick();
    await page.waitForTimeout(700);
    t.check("one room added", await rows() === n + 1);
    await t.home();
    return t;
  },

  // Very long names, everywhere, on the pages and on paper.
  async long(program) {
    const t = await open(program), { page } = t;
    const write = async (name, extra = "") => {
      const box = page.locator("tbody tr:not([hidden]) input:not(.number):not(.color):not(.check)").first();
      await box.fill(name + extra);
      await box.press("Enter");
      await page.waitForFunction(() => document.querySelector(".message").textContent);
      t.log("     said:", await page.locator(".message").textContent(), "| saved:", (await box.inputValue()).length);
      await page.waitForTimeout(500);
    };
    await t.go("الأساتذة");
    await write(LONG);
    await t.shot("teachers");
    await page.locator(".types button", { hasText: "اللغة العربية" }).click();
    await write(LONG, " 2");
    await page.locator(".types button").first().click();
    await t.fits("teachers");
    await t.home();
    await t.go("الأفواج");
    await page.locator(".types button", { hasText: "السنة الأولى" }).click();
    await write("فوج الأستاذ عبد الحميد بن باديس");
    await t.shot("groups");
    await t.fits("groups");
    await t.home();
    await t.go("الحجرات");
    await write("القاعة الكبرى المتعددة النشاطات في الطابق الثاني");
    await t.home();
    await t.go("توزيع الأساتذة والحجرات");
    await t.propose();
    await t.shot("links");
    await t.fits("links");
    await t.home();
    await t.go("الإعدادات");
    await t.go("معلومات المؤسسة");
    const school = page.locator("[data-key=name]");
    await school.fill(`مدرسة ${LONG}`);
    await school.press("Tab");
    await t.said("تم الحفظ");
    await t.fits("school");
    await t.go("الإعدادات");
    await t.home();
    await t.shot("home");
    await t.go("إنشاء التوقيت");
    t.check("a timetable is made", await t.make());
    await t.go("عرض وطباعة");
    const cut = () => page.evaluate(() => [...document.querySelectorAll("#paper :is(.session, .day, .facts, .middle, .period, th, td)")]
      .filter(item => item.scrollHeight > item.clientHeight + 2 || item.scrollWidth > item.clientWidth + 2).map(item => item.textContent.slice(0, 60)));
    for (const [list, at] of [["groups", 0], ["groups", 1], ["teachers", 0], ["teachers", 7], ["rooms", 0], ["office", 0], ["office", 1]]) {
      await page.locator(`[data-list=${list}]`).click();
      await page.locator("#choices").selectOption({ index: at });
      await page.waitForTimeout(300);
      await t.shot(`sheet-${list}-${at}`);
      const found = await cut();
      t.check(`${list} ${at}: nothing cut`, !found.length, found.join(" | "));
      await t.fits(`${list} ${at}`);
    }
    return t;
  },

  // The program ends while a page is open.
  async closed(program) {
    const t = await open(program), { page } = t;
    const hasBar = async what => {
      await page.locator(".closed").waitFor();
      t.check(`${what}: the red bar`, (await page.locator(".closed").textContent()).includes("البرنامج مغلق"));
      await t.shot("closed");
    };
    await t.go("الأساتذة");
    const box = page.locator("tbody tr").nth(3).locator("input");
    await program.kill("SIGTERM");
    await box.fill("اسم جديد");
    await box.press("Tab");
    await hasBar("a name");
    await program.start();
    await page.waitForFunction(() => !document.querySelector(".closed"), null, { timeout: 20000 });
    await box.press("Enter");
    await t.said("تم الحفظ");
    t.check("then the name is saved", program.sql("SELECT count(*) FROM teachers WHERE name = 'اسم جديد'")[0][0] === 1);
    for (const name of ["links", "generate", "copies", "rules", "hours", "times"]) {
      await page.goto(`${program.url}${name}.html`, { waitUntil: "networkidle" });
      await program.kill("SIGTERM");
      const from = page.url();
      await page.locator(".menu a").first().click();
      await hasBar(name);
      t.check("the page stays", page.url() === from);
      await program.start();
    }
    return t;
  },

  // Every type of rule, with the mouse. Then one with the keys only, and 25 rules in the list.
  async rules(program) {
    invent(program, 30);
    program.python(`
from ecole import db
c = db.connect()
c.execute("DELETE FROM rules WHERE id > 6")  # as in a file from before the rules of the inspector
c.execute("DELETE FROM sets WHERE id > 1")
for name, sql in (("درس الرياضيات", "subject_id = 2 AND minutes = 60"), ("تطبيقات الرياضيات", "subject_id = 2 AND minutes = 30 AND label = ''")):
    id = c.execute("INSERT INTO sets (name) VALUES (?) RETURNING id", [name]).fetchone()[0]
    c.execute(f"INSERT INTO members (set_id, line_id) SELECT ?, id FROM lines WHERE level_id AND {sql}", [id])
c.commit()`);
    const t = await open(program, { video: true }), { page } = t;
    const { window_, fill, result, rows, line, said, write, yes, add } = ruleWindow(t);
    await t.go("الإعدادات");
    await t.go("القواعد");
    await t.shot("list");
    const before = rows();
    await page.locator("#inspector").click();
    await window_.waitFor();
    await t.pause(1500);
    await t.shot("inspector");
    await t.fits("the rules of the inspector");
    t.check("all its lines are on show", await window_.evaluate(d => d.scrollHeight <= d.clientHeight + 1));
    await t.yes();
    await said("تمت الإضافة");
    t.check("the rules of the inspector are added", rows().length === before.length + 8);
    await t.pause(1500);
    await t.shot("inspector-added");
    await page.locator("#inspector").click();
    await said("كل قواعد السيد المفتش موجودة");
    t.check("nothing twice", rows().length === before.length + 8);
    program.python(`
from ecole import db
c = db.connect()
c.execute("DELETE FROM rules WHERE id > 6")
c.execute("DELETE FROM sets WHERE id > 3")
c.commit()`);
    await page.reload({ waitUntil: "networkidle" });
    await page.locator("#add").click();
    await t.shot("types");
    await t.fits("the types");
    t.check("all types are on show without scrolling", await window_.evaluate(d => d.scrollHeight <= d.clientHeight + 1));
    await page.keyboard.press("Escape");
    const lesson = "درس الرياضيات", exercise = "تطبيقات الرياضيات", history = "التاريخ", geography = "الجغرافيا", art = "التربية الفنية";
    const subjects = program.sql("SELECT name FROM subjects").flat();
    const some = subjects.find(name => name.includes("العلمية")), other = subjects.find(name => /فنية|تشكيلية|موسيق/.test(name)) ?? art;
    for (const [at, first, more, sentence, second, evenMore, after] of [
      [0, [exercise, lesson], [], `«${exercise}»: قبل كل حصة حصة خاصة بها من «${lesson}»`, [history], [], `«${history}»: قبل كل حصة`],
      [1, [exercise, lesson], [], `«${exercise}»: كل حصة مباشرة بعد`, [history], [], `«${history}»: كل حصة مباشرة بعد`],
      [2, [history, geography], [], `«${history}» و«${geography}»: لا تجتمع`, [some], [], `«${some}» و«${geography}»: لا تجتمع`],
      [3, [history], [], `«${history}»: لا تأتي الحصص في يومين`, ["", geography], [], `التناوب بين «${history}» و«${geography}»`],
      [4, [exercise, "بعد الفترة الأولى من اليوم"], [], `«${exercise}»: كل حصة بعد الفترة الأولى`, ["", "في الفترة الأولى من اليوم"], [], `«${exercise}»: كل حصة في الفترة الأولى`],
      [5, [some, "في آخر الفترة"], [], `«${some}»: كل حصة في آخر الفترة`, ["", "في أول الفترة أو آخرها"], [], `«${some}»: كل حصة في أول الفترة أو آخرها`],
      [6, [lesson, other], [], `«${lesson}»: لا تأتي أي حصة بعد «${other}»`, [exercise], [], `«${exercise}»: لا تأتي أي حصة بعد`],
      [7, [history], ["الخميس"], `«${history}»: كل حصة يوم الخميس`, [], ["الأربعاء", "السنة الخامسة"], `«${history}»: كل حصة في أحد هذه الأيام: الأربعاء، الخميس (`],
    ]) {
      await add(at);
      await write(first, more, sentence);
      t.check("the sentence as it will be", (await result.innerText()).includes(sentence), (await result.innerText()).replace(/\n+/g, " / "));
      await t.pause(400);
      if (at === 0) await t.shot("window");
      await yes();
      await said("تمت الإضافة");
      const row = line(sentence);
      t.check("added, strict", await row.locator("[aria-pressed=true]").textContent() === "إجبارية");
      await row.getByRole("button", { name: "تعديل" }).click();
      await write(second, evenMore, after);
      await yes();
      await said("تم الحفظ");
      for (const [mode, name] of [["preferred", "مفضلة"], ["off", "ملغاة"], ["strict", "إجبارية"]]) {
        await line(after).getByRole("button", { name, exact: true }).click();
        await said("تم الحفظ");
        t.check(`changed, ${mode}`, rows().at(-1)[2] === mode && rows().length === before.length + 1);
      }
      await line(after).getByRole("button", { name: "حذف" }).click();
      await t.yes();
      await said("تم الحذف");
      t.check("removed", JSON.stringify(rows()) === JSON.stringify(before));
    }

    // Refused, with a sentence: a rule that is there, a rule about itself. Then the opposite of a strict one.
    await add(2);
    for (const [at, label] of ["اللغة الإنجليزية", "اللغة الفرنسية"].entries()) await fill.nth(at).selectOption({ label });
    await result.locator(".refused").waitFor();
    t.check("the same twice", (await result.innerText()).includes("توجد هذه القاعدة من قبل"));
    await fill.nth(1).selectOption({ label: "اللغة الإنجليزية" });
    await page.waitForFunction(() => document.querySelector(".result").textContent.includes("الحصص نفسها"));
    await yes();
    await result.locator(".refused").waitFor();
    t.check("about itself: not saved, the window stays", (await result.innerText()).includes("الحصص نفسها") && rows().length === before.length);
    await window_.locator(".other").click();
    await window_.locator(".rule-types button").nth(7).click();
    await write([history], ["الأحد"], "يوم الأحد");
    await yes();
    await said("تمت الإضافة");
    await add(7);
    await fill.first().selectOption({ label: history });
    await window_.locator(".ticks label").filter({ hasText: "الخميس" }).click();
    await result.locator(".refused").waitFor();
    await t.shot("opposite");
    await yes();
    await page.waitForFunction(() => document.querySelectorAll("dialog").length === 2 || document.querySelector("dialog:not(:has(.rule))"));
    await t.yes();
    await said("تمت الإضافة");
    t.check("the opposite of a strict rule is only preferred", rows().at(-1)[2] === "preferred");

    // The keys only.
    const focused = () => page.evaluate(() => {
      const item = document.activeElement;
      return item.getAttribute("aria-label") ?? (item.closest("label") ?? item.querySelector("b") ?? item).textContent.trim();
    });
    const tab = async (what, key = "Tab") => {
      for (let at = 0; at < 150; at++) {
        if ((await focused()).startsWith(what)) return;
        await page.keyboard.press(key);
      }
      throw new Error(`no way with the keys to ${what}`);
    };
    const letters = async (name, label) => {
      const at = await page.evaluate(label => [...document.activeElement.options].findIndex(o => o.text === label), label);
      for (let n = 0; n < at; n++) await page.keyboard.press("ArrowDown");
      t.check(`with the keys: ${name}`, await page.evaluate(() => document.activeElement.selectedOptions[0].text) === label);
    };
    await page.reload({ waitUntil: "networkidle" });
    await tab("إضافة قاعدة");
    await page.keyboard.press("Enter");
    await window_.waitFor();
    await tab("حصة مباشرة بعد");
    await page.keyboard.press("Enter");
    await fill.first().waitFor();
    await letters("the first box", exercise);
    await page.keyboard.press("Tab");
    await letters("the second box", lesson);
    await tab("حفظ");
    await page.keyboard.press("Enter");
    await said("تمت الإضافة");
    t.check("the new rule has the focus", (await focused()).startsWith(`تعديل: «${exercise}»`), await focused());
    await page.keyboard.press("Enter");
    await window_.waitFor();
    await tab("السنة الأولى");
    await page.keyboard.press("Space");
    await result.locator(".sentence", { hasText: "(" }).waitFor();
    await tab("حفظ");
    await page.keyboard.press("Enter");
    await said("تم الحفظ");
    t.check("changed with the keys", rows().at(-1)[4] === 0);
    await tab("مفضلة", "Shift+Tab");
    await page.keyboard.press("Enter");
    await said("تم الحفظ");
    t.check("its mode with the keys", rows().at(-1)[2] === "preferred");
    await tab(`حذف: «${exercise}»`);
    await page.keyboard.press("Enter");
    await window_.waitFor();
    await tab("حذف", "Shift+Tab");
    await page.keyboard.press("Enter");
    await said("تم الحذف");
    t.check("removed with the keys", !rows().some(([, type]) => type === "next"));

    // 25 rules, then back to the beginning.
    program.python(`
from ecole import db
c = db.connect()
free = [id for id, in c.execute("SELECT id FROM subjects WHERE id NOT IN (SELECT subject_a FROM rules WHERE subject_a AND type = 'place')")]
for n in range(25 - c.execute("SELECT count(*) FROM rules").fetchone()[0]):
    type, choice = (("part", "first"), ("place", "last"), ("not_next_day", ""))[n % 3]
    c.execute("INSERT INTO rules (type, mode, subject_a, choice) VALUES (?, ?, ?, ?)",
              [type, ("preferred", "off", "strict")[n // 3 % 3], free[n // 3 % len(free)], choice])
c.commit()`);
    await page.reload({ waitUntil: "networkidle" });
    t.check("25 rules, nothing outside of the window", await page.locator("#rules ul").first().locator("li").count() === 25);
    await t.fits("25 rules");
    await t.shot("25-rules");
    await page.locator("#rules ul").first().locator("li").last().scrollIntoViewIfNeeded();
    t.check("no row over another one", await page.locator("#rules li").evaluateAll(all =>
      all.every(row => row.scrollHeight <= row.clientHeight + 1 && row.clientWidth === all[0].clientWidth)));
    await t.shot("25-rules-end");
    await page.locator("[data-reset]").click();
    await t.yes();
    await page.waitForFunction(() => document.querySelector("#rules ul")?.children.length === 14);
    t.check("back to the beginning", JSON.stringify(rows().slice(0, 6).map(row => row.slice(1))) === JSON.stringify(before.map(row => row.slice(1)))
      && program.sql("SELECT count(*) FROM sets")[0][0] === 6);

    return t;
  },

  // The window says how the timetable of now is with a new rule. The next timetable keeps it, also on the sheet.
  async kept(program) {
    invent(program, 30);
    const t = await open(program, { video: true }), { page } = t, history = "التاريخ";
    const { window_, result, write, yes, add } = ruleWindow(t);
    await t.go("توزيع الأساتذة والحجرات");
    await t.propose();
    await t.home();
    await t.go("إنشاء التوقيت");
    t.check("a timetable is made", await t.make());
    await t.home();
    await t.go("الإعدادات");
    await t.go("القواعد");
    t.log("VIDEO from");
    await add(7);
    await t.pause(700);
    await write([history], ["الخميس"], "يوم الخميس");
    await t.pause(700);
    await write([], ["الأربعاء"], "الأربعاء، الخميس");
    t.check("it says how the timetable of now is", /التوقيت الحالي (يخالفها في|يحترمها)/.test(await result.innerText()), (await result.innerText()).replace(/\n+/g, " / "));
    await t.pause(1500);
    await t.shot("window-now");
    await yes();
    await t.said("تمت الإضافة");
    await t.pause(1200);
    await t.shot("added");
    t.log("VIDEO to");
    await t.home();
    await t.go("إنشاء التوقيت");
    t.check("a timetable with the new rule", await t.make());
    t.check("the checker finds nothing", !program.wrong().length, program.wrong()[0]);
    const days = program.sql(`SELECT d.name, count(*) FROM sessions s JOIN days d ON d.id = s.day_id JOIN lines n ON n.id = s.line_id
      JOIN subjects j ON j.id = n.subject_id WHERE j.name = '${history}' GROUP BY d.id`);
    t.check("its sessions are on these days", days.length > 0 && days.every(([day]) => /الأربعاء|الخميس/.test(day)), days.join(" "));
    await t.go("عرض وطباعة");
    const at = program.sql(`SELECT g.id FROM groups g JOIN levels l ON l.id = g.level_id WHERE l.has_timetable ORDER BY l.pos, g.id`)
      .findIndex(([id]) => program.sql(`SELECT count(*) FROM sessions s JOIN lines n ON n.id = s.line_id JOIN subjects j ON j.id = n.subject_id
        WHERE s.group_id = ${id} AND j.name = '${history}'`)[0][0]);
    await page.goto(new URL(`sheets.html#groups-${at}`, program.url).href);
    await page.reload({ waitUntil: "networkidle" }); // only the end of the address changed
    await t.shot("sheet");
    const on = await page.evaluate(name => [...document.querySelectorAll("#paper .week .line:not(.titles)")]
      .filter(row => row.textContent.includes(name)).map(row => row.querySelector(".day").textContent), history);
    t.check("the sheet keeps it", on.length > 0 && on.every(day => /الأربعاء|الخميس/.test(day)), on.join(" "));
    return t;
  },

  // The disk is full: nothing is lost, he reads why, and it goes on when there is room.
  async disk(program) {
    const t = await open(program), { page } = t;
    t.isBreaking = true;
    await t.go("توزيع الأساتذة والحجرات");
    await t.propose();
    await t.home();
    await t.go("الأساتذة");
    const box = page.locator("tbody tr").first().locator("input");
    let makeRoom = program.fill();
    await box.fill("كريم الجديد");
    await box.press("Enter");
    await t.said("القرص ممتلئ");
    t.check("a name: he reads that the disk is full", true);
    await t.shot("full");
    await t.home();
    await t.go("إنشاء التوقيت");
    t.check("a timetable is not saved, he reads why", !await t.make() && (await t.messages()).some(text => text.includes("القرص ممتلئ")));
    await t.shot("full-timetable");
    makeRoom();
    t.check("with room again it is made", await t.make());
    makeRoom = program.fill();
    await t.go("عرض وطباعة");
    t.check("with a full disk the sheets can be read", await page.locator("#paper .session").count() > 20);
    makeRoom();
    return t;
  },

  // The power goes: the program is killed with its solver, at different moments. The timetable of before is never lost.
  async power(program) {
    const t = await open(program), { page } = t;
    await t.go("توزيع الأساتذة والحجرات");
    await t.propose();
    await t.home();
    await t.go("إنشاء التوقيت");
    await page.locator("#start").click();
    await page.locator("#enough").click({ timeout: 60000 });
    await page.locator("#made").waitFor();
    let before = JSON.stringify(program.sql(TIMETABLE));
    for (const [what, wait] of [["at the start", 300], ["with a full timetable", null], ["just before the save", 0],
      ["in the save", 30], ["after the save", 200]]) {
      await page.locator("#start").click();
      await page.locator("dialog .buttons button").first().click();
      if (what === "at the start") await page.waitForTimeout(wait);
      else await page.locator("#enough").waitFor({ timeout: 60000 });
      if (typeof wait === "number" && what !== "at the start") {
        page.locator("#enough").click().catch(() => {});
        await page.waitForTimeout(wait);
      }
      const children = program.children();
      await program.kill();
      // It sees the end of the program only when ortools is loaded: seconds, when the PC is busy.
      const isAlive = () => children.some(pid => existsSync(`/proc/${pid}`));
      for (let i = 0; i < 50 && isAlive(); i++) await page.waitForTimeout(200);
      t.check(`${what}: the solver ends too`, !isAlive());
      await program.start();
      const now = JSON.stringify(program.sql(TIMETABLE));
      t.check(`${what}: a whole timetable, ${now === before ? "the old one" : "the new one"}`,
        !program.wrong().length && program.sql("SELECT count(*) FROM sessions")[0][0] === 600
        && program.sql("PRAGMA integrity_check")[0][0] === "ok");
      before = now;
      await page.goto(`${program.url}generate.html`, { waitUntil: "networkidle" });
      t.check("the program opens as usual", await page.locator("#made").isVisible());
    }
    t.log("     copies:", readdirSync(join(program.data, "copies")).length);
    return t;
  },
});

// Exchange two teachers: the window on the page of the links, and on the sheet of a teacher.
Object.assign(WAYS, {
  async exchange(program) {
    const t = await open(program, { video: true }), { page } = t;
    await import_(t);
    await t.home();
    await t.go("توزيع الأساتذة والحجرات");
    await t.propose();
    await t.home();
    await t.go("إنشاء التوقيت");
    t.check("a timetable is made", await t.make());
    const links = () => JSON.stringify(program.sql("SELECT group_id, kind_id, teacher_id FROM links ORDER BY 1, 2"));
    const all = () => links() + JSON.stringify(program.sql(TIMETABLE));
    const teachers = like => program.sql(`SELECT t.id FROM teachers t JOIN kinds k ON k.id = t.kind_id
      JOIN links l ON l.teacher_id = t.id JOIN sessions s ON s.group_id = l.group_id WHERE k.name LIKE '%${like}%' GROUP BY t.id ORDER BY t.id`).map(([id]) => String(id));
    const window_ = page.locator("dialog.exchange"), first = window_.locator("select").nth(0), second = window_.locator("select").nth(1);
    const result = window_.locator(".result p"), main = window_.locator(".buttons .main:visible");
    const fits = async what => t.check(`${what}: the window is complete`, await window_.evaluate(dialog => {
      const { top, bottom } = dialog.getBoundingClientRect();
      return top >= 0 && bottom <= innerHeight && [dialog, ...dialog.querySelectorAll("fieldset")]
        .every(box => box.scrollHeight <= box.clientHeight + 1 && box.scrollWidth <= box.clientWidth + 1);
    }));
    const choose = async (a, b) => {
      await first.selectOption(a);
      await second.selectOption(b);
      await result.first().waitFor();
    };

    await t.go("الصفحة الرئيسية");
    await t.go("توزيع الأساتذة والحجرات");
    const open_ = async () => {
      await page.locator("#exchange").click();
      await window_.waitFor();
    };

    // two Arabic teachers
    const [a, b] = teachers("العربية"), before = all();
    await open_();
    await choose(a, b);
    await fits("Arabic");
    t.log("     ", await result.first().textContent(), "/", await main.textContent());
    await page.mouse.move(0, 0);
    await t.shot("works");
    await t.pause(900);
    await main.click();
    if (await main.textContent().catch(() => "") === "حفظ") await main.click();
    await window_.waitFor({ state: "detached", timeout: 90000 });
    t.check("two Arabic teachers are exchanged", all() !== before);
    await t.pause(900);
    await page.locator("#undo").click();
    await t.said("تم التراجع");
    t.check("undo on the page of the links", all() === before && await page.locator("#undo").isHidden());

    // two sport teachers: one group less until something clashes
    const sport = teachers("البدنية");
    await open_();
    await choose(sport[0], sport[1]);
    await fits("10 groups each");
    t.check("10 groups for each", await window_.locator("input").count() === 20);
    const boxes = window_.locator("input");
    let clash = false;
    for (let at = 0; !clash && at < 20; at++) {
      await boxes.nth(at).uncheck();
      await page.waitForTimeout(400);
      clash = await window_.locator(".result .stop").count() > 0;
      if (!clash) await boxes.nth(at).check();
    }
    t.check("a clash is found", clash);
    await fits("clash");
    for (const text of await result.allTextContents()) t.log("     -", text);
    await page.mouse.move(0, 0);
    await t.shot("clash");
    await t.pause(1500);
    const same = all();
    await page.keyboard.press("Escape");
    await window_.waitFor({ state: "detached" });
    t.check("Esc changes nothing", all() === same);

    // cancel while it runs, and at the end
    const toClash = async () => {
      const off = [];
      await open_();
      await choose(sport[0], sport[1]);
      for (let at = 0; at < 20; at++) {
        await boxes.nth(at).uncheck();
        await page.waitForTimeout(400);
        if (await window_.locator(".result .stop").count()) return;
        await boxes.nth(at).check();
      }
    };
    const repair = async () => {
      await main.click();
      await page.locator("dialog.exchange .buttons .main", { hasText: /^حفظ$/ }).waitFor({ timeout: 90000 });
    };
    await toClash();
    await main.click();
    await page.waitForTimeout(500);
    await window_.locator(".buttons button", { hasText: "إلغاء" }).click();
    await page.waitForTimeout(2000);
    t.check("cancel while it runs: nothing is saved, the solver ends", all() === same && !program.children().length);
    await toClash();
    await repair();
    t.log("     ", await result.first().textContent());
    await fits("repaired");
    await t.shot("repaired");
    await window_.locator(".buttons button", { hasText: "إلغاء" }).click();
    await page.waitForTimeout(500);
    t.check("cancel at the end: nothing is saved", all() === same);
    await toClash();
    await repair();
    await t.pause(900);
    await main.click();
    await window_.waitFor({ state: "detached" });
    t.check("the repair is saved, the checker finds nothing", all() !== same && !program.wrong().length, program.wrong()[0]);

    // from the sheet of a teacher, with the keyboard only; then undo
    await t.go("الصفحة الرئيسية");
    await t.go("عرض وطباعة");
    await page.locator("[data-list=teachers]").click();
    await page.locator("#edit").click();
    await page.locator("#undo").click();
    await page.locator("#line", { hasText: "تبديل" }).waitFor();
    t.check("undo of the repair", all() === same);
    await page.locator("[data-list=teachers]").click();
    const index = await page.locator("#choices option").evaluateAll((all, id) =>
      all.findIndex((_, i) => String(itemsOf("teachers")[i].id) === id), a);
    await page.locator("#choices").selectOption(String(index));
    await t.fits("the sheet of a teacher in تعديل");
    await t.shot("sheet");
    await page.locator("#exchange").focus();
    await page.keyboard.press("Enter");
    await window_.waitFor();
    t.check("the teacher of the sheet is the first", await first.inputValue() === a);
    t.check("the second box has the focus", await second.evaluate(box => box === document.activeElement));
    await page.keyboard.press("ArrowDown");
    await result.first().waitFor();
    for (let i = 0; i < 8 && !await main.evaluate(button => button === document.activeElement); i++) await page.keyboard.press("Tab");
    await page.keyboard.press("Enter");
    await window_.waitFor({ state: "detached", timeout: 90000 });
    t.check("exchanged with the keyboard", all() !== same);
    await page.locator("#undo").click();
    await page.locator("#line", { hasText: "تبديل" }).waitFor();
    t.check("and taken back", all() === same);
    return t;
  },
});

Object.assign(WAYS, {
  async saved(program) {
    const t = await open(program, { video: true }), { page } = t;
    await import_(t);
    await t.home();
    await t.go("توزيع الأساتذة والحجرات");
    await t.propose();
    await t.home();
    await t.go("إنشاء التوقيت");
    t.check("a timetable is made", await t.make());
    const all = () => JSON.stringify([program.sql(TIMETABLE), program.sql("SELECT group_id, kind_id, teacher_id FROM links ORDER BY 1, 2")]);
    // Another timetable: one more session is locked.
    const change = () => python("import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); c.execute('UPDATE sessions SET locked = 1 WHERE id = "
      + "(SELECT id FROM sessions WHERE NOT locked LIMIT 1)'); c.commit()", join(program.data, "ecole.db"));
    // An invented school for the pictures.
    python("import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); c.executemany('UPDATE school SET value = ? WHERE key = ?', "
      + "[('مدرسة التجربة', 'name'), ('التجربة', 'directorate'), ('1', 'district'), ('', 'director')]); c.commit()",
      join(program.data, "ecole.db"));
    await t.home();
    await t.go("عرض وطباعة");
    const window_ = page.locator("dialog.saved"), lines = window_.locator(".one"), ask_ = page.locator("dialog.saved-ask");
    const line = name => lines.filter({ has: page.locator("b", { hasText: new RegExp(`^${name}$`) }) });
    const save = async name => {
      await window_.locator(".name input").first().fill(name);
      await page.keyboard.press("Enter");
      await line(name).waitFor();
      await t.pause(900);
    };
    const openWindow = async () => {
      await page.locator("#saved").click();
      await window_.waitFor();
    };
    const opened = async () => {
      await page.locator(".message", { hasText: "تم فتح" }).waitFor();
      await page.waitForLoadState("networkidle");
      await t.pause(900);
    };

    await openWindow();
    await save("توقيت أول السنة");
    const a = all();
    await window_.locator("button", { hasText: "إغلاق" }).click();
    change();
    await openWindow();
    await save("بعد تغيير الأساتذة");
    const b = all();
    change();
    const c = all();

    // the question before the timetable of now is lost
    await line("توقيت أول السنة").locator("button", { hasText: "فتح" }).click();
    await ask_.waitFor();
    await t.shot("saved-ask");
    await t.pause(1200);
    await ask_.locator("button", { hasText: "إلغاء" }).click();
    t.check("cancel: nothing changes", all() === c);
    await line("توقيت أول السنة").locator("button", { hasText: "فتح" }).click();
    await ask_.locator("button", { hasText: "حفظ ثم فتح" }).click();
    t.check("no name: the question stays", await ask_.count() === 1 && all() === c);
    await ask_.locator("input").fill("تجربة ثالثة");
    await ask_.locator("button", { hasText: "حفظ ثم فتح" }).click();
    await opened();
    t.check("saved first, then A is open", all() === a);
    await openWindow();
    t.check("three tables", await lines.count() === 3);
    await t.fits("the window of the saved tables");
    await page.mouse.move(0, 0);
    await t.shot("saved");

    // saved already: no question
    await line("تجربة ثالثة").locator("button", { hasText: "فتح" }).click();
    await opened();
    t.check("no question for a saved one, C is open", all() === c);
    change();
    await openWindow();
    await line("بعد تغيير الأساتذة").locator("button", { hasText: "فتح" }).click();
    await ask_.locator("button", { hasText: "فتح بدون حفظ" }).click();
    await opened();
    t.check("opened without saving: B", all() === b);

    // rename and delete
    await openWindow();
    await line("تجربة ثالثة").locator("button", { hasText: "تغيير الاسم" }).click();
    await window_.locator(".one input").fill("توقيت أول السنة");
    await page.keyboard.press("Enter");
    await window_.locator(".stop", { hasText: "موجود" }).waitFor();
    await window_.locator(".one input").fill("توقيت الربيع");
    await page.keyboard.press("Enter");
    await line("توقيت الربيع").waitFor();
    await line("توقيت الربيع").locator("button", { hasText: "حذف" }).click();
    await t.yes();
    await line("توقيت الربيع").waitFor({ state: "detached" });
    t.check("renamed and deleted", await lines.count() === 2);

    // «مقارنة»: two sessions of one group change places, and a teacher gets a new name
    await window_.locator("button", { hasText: "إغلاق" }).click();
    await openWindow();
    await save("قبل التغيير");
    const compare = async () => {
      await line("قبل التغيير").locator("button", { hasText: "مقارنة" }).click();
      await window_.locator(".different").waitFor();
    };
    await compare();
    t.check("nothing changed: one sentence", (await window_.locator(".different").textContent()).startsWith("لم يتغير شيء"));
    await window_.locator("button", { hasText: "رجوع" }).click();
    await window_.locator("button", { hasText: "إغلاق" }).click();
    python("import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); "
      + "a,sa,b,sb = c.execute('SELECT a.id, a.start, b.id, b.start FROM sessions a JOIN sessions b ON a.group_id = b.group_id "
      + "AND a.day_id = b.day_id AND a.minutes = b.minutes AND a.line_id <> b.line_id AND a.start < b.start ORDER BY a.group_id, a.day_id, a.start').fetchone(); "
      + "c.execute('UPDATE sessions SET start = ? WHERE id = ?', [sb, a]); c.execute('UPDATE sessions SET start = ? WHERE id = ?', [sa, b]); "
      + "c.execute(\"UPDATE teachers SET name = 'أستاذ جديد' WHERE id = (SELECT teacher_id FROM links WHERE kind_id = 1 AND group_id = (SELECT max(group_id) FROM sessions))\"); c.commit()",
      join(program.data, "ecole.db"));
    await page.reload();
    await page.waitForLoadState("networkidle");
    await openWindow();
    await compare();
    await t.fits("the comparison");
    await t.shot("compare");
    await window_.locator("button", { hasText: "عرض الأوراق" }).click();
    await page.locator("#paper .session.changed").first().waitFor();
    await t.shot("borders");
    await page.emulateMedia({ media: "print" });
    await page.waitForFunction(() => matchMedia("print").matches);
    t.check("no thick border on paper", await page.locator("#paper .session.changed").first().evaluate(item => getComputedStyle(item).outlineStyle === "none"));
    await page.emulateMedia({ media: null });
    const [since] = await page.evaluate(() => fetch("/api/sheets").then(answer => answer.json()).then(answer => answer.since.filter(table => table.name === "قبل التغيير")));
    for (const list of ["groups", "teachers"]) {
      await page.locator(`[data-list=${list}]`).click();
      const option = page.locator("#range option", { hasText: "الأوراق التي تغيرت منذ «قبل التغيير»" });
      await page.locator("#range").selectOption(await option.getAttribute("value"));
      await t.shot(`range-${list}`);
      const download = page.waitForEvent("download");
      await page.locator("#pdf").click();
      const file = join(program.data, `since-${list}.pdf`);
      await (await download).saveAs(file);
      const pages = Number(execFileSync("pdfinfo", [file], { encoding: "utf8" }).match(/Pages:\s+(\d+)/)[1]);
      const sheets = Object.keys(since[list]).length;
      t.check(`changed ${list}: ${sheets} pages of ${await option.textContent()}`, sheets > 0 && pages === sheets, `${pages} pages`);
      if (SHOTS) copyFileSync(file, join(SHOTS, `since-${list}.pdf`));
    }
    await page.locator("#compared").click();
    t.check("the comparison ends", await page.locator("#paper .session.changed").count() === 0);
    return t;
  },
});

Object.assign(WAYS, {
  // Times a teacher cannot work, and the box of a hard session. With the mouse, then with the keyboard only.
  async wishes(program) {
    const t = await open(program, { video: true }), { page } = t;
    await import_(t);
    await t.home();
    await t.go("توزيع الأساتذة والحجرات");
    await t.propose();
    // An invented school for the pictures.
    python("import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); c.executemany('UPDATE school SET value = ? WHERE key = ?', "
      + "[('مدرسة التجربة', 'name'), ('التجربة', 'directorate'), ('1', 'district'), ('', 'director')]); c.commit()",
      join(program.data, "ecole.db"));
    const [[sport, name]] = program.sql("SELECT t.id, t.name FROM teachers t JOIN subjects s ON s.kind_id = t.kind_id WHERE s.name LIKE '%بدنية%' ORDER BY t.id");
    const [[monday]] = program.sql("SELECT id FROM days WHERE name LIKE '%ثنين'");
    const window_ = page.locator("dialog");
    // The row of a teacher by the name in its box.
    const row = async who => page.locator("tbody tr").nth(
      (await page.locator("tbody tr td:first-child input").evaluateAll(all => all.map(box => box.value))).indexOf(who));
    const button = async who => (await row(who)).getByRole("button", { name: "أوقات لا يعمل فيها" });
    const half = (day, when) => window_.getByRole("button", { name: new RegExp(`${day} ${when}:`) });
    const close = async () => {
      await page.evaluate(() => say("")); // else the message of before is read
      await window_.locator(".buttons button", { hasText: "حفظ" }).click();
      await window_.waitFor({ state: "detached" });
      await page.waitForFunction(() => document.querySelector(".message").textContent);
      return page.locator(".message").textContent();
    };

    await t.home();
    await t.go("الأساتذة");
    t.log("VIDEO from");
    await (await button(name)).scrollIntoViewIfNeeded();
    await t.pause(900);
    await (await button(name)).click();
    await half("ثنين", "صباحا").click();
    await t.pause(1200);
    await t.shot("window");
    t.check("saved, nothing to say", await close() === "تم الحفظ");
    await t.pause(1200);
    t.check("the row shows it", await (await row(name)).locator(".has-times").count() === 1);
    await t.shot("marked");
    t.log("VIDEO to");
    await t.home();
    await t.go("إنشاء التوقيت");
    t.check("a timetable is made", await t.make());
    t.check("the checker finds nothing", !program.wrong().length, program.wrong()[0]);
    const before = `SELECT count(*) FROM sessions s JOIN groups g ON g.id = s.group_id JOIN lines n ON n.id = s.line_id
      JOIN subjects j ON j.id = n.subject_id JOIN links k ON k.group_id = g.id AND k.kind_id = j.kind_id
      WHERE k.teacher_id = ${sport} AND s.day_id = ${monday} AND s.start < (SELECT end FROM busy WHERE teacher_id = ${sport})`;
    t.check("Monday morning of the sport teacher is empty", program.sql(before)[0][0] === 0);
    const at = program.sql("SELECT id FROM teachers ORDER BY (SELECT homeroom FROM kinds WHERE id = kind_id), kind_id, id").findIndex(([id]) => id === sport);
    await page.goto(new URL(`sheets.html#teachers-${at}`, program.url).href, { waitUntil: "networkidle" });
    t.check("his sheet is on show", (await page.locator("#paper").innerText()).includes(name));
    await t.shot("sheet");

    await t.home();
    await t.go("الأساتذة");
    t.log("VIDEO from");
    await (await button(name)).click();
    for (const day of ["أحد", "ثلاثاء"]) {
      await half(day, "صباحا").click();
      await half(day, "مساء").click().catch(() => {});
    }
    await t.pause(900);
    const said = await close();
    t.check("a used time: how many sessions, and what to do", /حص/.test(said) && said.includes("الحل"), said);
    await t.pause(2500);
    await t.shot("used");
    t.log("VIDEO to");
    await page.locator(".message").click();

    // The teacher of one group: every morning and afternoon.
    const [[home, other]] = program.sql("SELECT t.id, t.name FROM teachers t JOIN kinds k ON k.id = t.kind_id JOIN links l ON l.teacher_id = t.id JOIN groups g ON g.id = l.group_id JOIN levels v ON v.id = g.level_id WHERE k.homeroom AND v.has_timetable ORDER BY t.id LIMIT 1");
    const box = (await row(other)).locator("input").first();
    await box.fill(LONG);
    await box.press("Enter");
    await t.said("تم الحفظ");
    await page.waitForTimeout(400);
    const long = await box.inputValue(); // cut at the longest name that is kept
    await (await button(long)).click();
    for (const one of await window_.locator("td button").all()) await one.click();
    await t.fits("the window with a long name");
    await t.shot("long-window");
    const nobody = await close();
    t.check("nobody else can fill the time", nobody.includes("لا يوجد من يملأ"), nobody);
    await t.shot("nobody");
    await t.fits("teachers");
    const isWide = () => page.locator(".scroll").first().evaluate(one => one.scrollWidth - one.clientWidth);
    t.check("the table of the teachers is not wider than the page", await isWide() <= 1, String(await isWide()));
    await page.locator(".message").click();

    // Keyboard only: Enter opens, Tab goes to the first half, the space bar marks it, Escape gives up.
    await (await button(long)).focus();
    await page.keyboard.press("Enter");
    await window_.waitFor();
    await page.keyboard.press("Shift+Tab");
    await page.keyboard.press("Shift+Tab");
    for (let i = 0; i < 40 && !await page.evaluate(() => document.activeElement.matches("dialog td button")); i++)
      await page.keyboard.press("Tab");
    const state = () => page.evaluate(() => document.activeElement.getAttribute("aria-pressed"));
    const was = await state();
    await page.keyboard.press("Space");
    t.check("the space bar marks and unmarks", was !== null && await state() !== was);
    await page.keyboard.press("Escape");
    await window_.waitFor({ state: "detached" });
    t.check("Escape closes, the focus is back", await page.evaluate(() => document.activeElement.textContent.includes("أوقاته")));

    await t.home();
    await t.go("الإعدادات");
    await t.go("المستويات والحجم الساعي");
    await page.locator("#levels button", { hasText: "السنة الأولى" }).click();
    const line = page.locator("#lines tbody tr:not([hidden])").first();
    const label = line.locator("input:not(.number):not(.check)").first();
    await label.fill("قراءة وظاهرة صرفية وإملائية مع تعبير كتابي مطول");
    await label.press("Enter");
    await t.said("تم الحفظ");
    await page.waitForTimeout(400);
    const tick = line.locator("input.check");
    const ticked = await tick.isChecked();
    const count = () => program.sql("SELECT count(*) FROM members WHERE line_id")[0][0];
    const had = count();
    await tick.focus();
    await page.keyboard.press("Space");
    await t.said("تم الحفظ");
    await page.waitForTimeout(400);
    t.check("the box is saved", await tick.isChecked() !== ticked && count() === had + (ticked ? -1 : 1));
    await t.fits("hours");
    const wide = await page.locator("#lines .scroll").evaluate(one => one.scrollWidth - one.clientWidth);
    t.check("the table of the sessions is not wider than the page", wide <= 1, String(wide));
    await t.shot("hours");
    return t;
  },
});

Object.assign(WAYS, {
  // An Arabic teacher and a sport teacher are away: a name for each session, and one printed page.
  async absent(program) {
    const t = await open(program, { video: true }), { page } = t;
    await import_(t);
    await t.home();
    await t.go("توزيع الأساتذة والحجرات");
    await t.propose();
    await t.home();
    await t.go("إنشاء التوقيت");
    t.check("a timetable is made", await t.make());
    // An invented school for the pictures.
    python("import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); c.executemany('UPDATE school SET value = ? WHERE key = ?', "
      + "[('مدرسة التجربة', 'name'), ('التجربة', 'directorate'), ('1', 'district'), ('', 'director')]); c.commit()",
      join(program.data, "ecole.db"));
    await t.home();
    t.log("VIDEO from");
    await t.go("أستاذ غائب");
    const rows = page.locator("#sessions tr"), days = page.locator("#days button");
    const today = new Date().toLocaleDateString("ar-DZ", { weekday: "long" });
    const chosen = await page.locator("#days [aria-pressed=true]").textContent();
    const study = (await days.allTextContents()).map(name => name.replace(/[أإآ]/g, "ا"));
    t.check("today is chosen if it is a study day", !study.includes(today.replace(/[أإآ]/g, "ا"))
      || chosen.replace(/[أإآ]/g, "ا") === today.replace(/[أإآ]/g, "ا"), `${today} / ${chosen}`);
    for (const [what, like] of [["Arabic", "العربية"], ["sport", "البدنية"]]) {
      const ids = program.sql(`SELECT t.id FROM teachers t JOIN kinds k ON k.id = t.kind_id JOIN links l ON l.teacher_id = t.id
        JOIN sessions s ON s.group_id = l.group_id WHERE k.name LIKE '%${like}%' GROUP BY t.id ORDER BY t.id`);
      await page.locator("#teacher").selectOption(String(ids[0][0]));
      for (let at = 0; at < await days.count(); at++) {
        await days.nth(at).click();
        await page.waitForLoadState("networkidle");
        if (await rows.count()) break;
      }
      const n = await rows.count();
      t.check(`${what}: sessions on the page`, n > 0, `${n}`);
      await t.pause(900);
      for (let at = 0; at < n; at++) await rows.nth(at).locator("select").selectOption({ index: 1 });
      await t.fits(`${what} absent`);
      await t.pause(900);
      await page.mouse.move(0, 0);
      await t.shot(`${what}-page`);
      // The mouse of the video is not for the paper.
      await page.evaluate(() => document.querySelector("html > div:last-child")?.remove());
      const file = join(program.data, `${what}.pdf`);
      await page.pdf({ path: file, preferCSSPageSize: true, printBackground: true });
      const pages = Number(execFileSync("pdfinfo", [file], { encoding: "utf8" }).match(/Pages:\s+(\d+)/)[1]);
      const text = execFileSync("pdftotext", [file, "-"], { encoding: "utf8" });
      t.check(`${what}: the sheet is one page`, pages === 1 && await page.locator("#paper .absence tbody tr").count() === n
        && await page.locator("#paper .absence td:last-child:empty").count() === 0 && text.length > 100, `${pages} pages`);
      if (SHOTS) copyFileSync(file, join(SHOTS, `${what}.pdf`));
    }
    t.log("VIDEO to");
    // A day without a session: the free day of the sport teacher.
    let empty = false;
    for (let at = 0; at < await days.count() && !empty; at++) {
      await days.nth(at).click();
      await page.waitForLoadState("networkidle");
      empty = !await rows.count();
    }
    t.check("a day without a session: one sentence, no button",
      empty && await page.locator("#none").isVisible() && await page.locator("#print").isHidden());
    await t.shot("no-session");
    return t;
  },
});

// Sprint 3 as a whole: what the director does with a timetable that he likes, and what can go wrong with it.
const V030 = "c90ba84", V040 = "d669b8e"; // the program of version 0.3.0 and 0.4.0
const EVERYTHING = "[...document.querySelectorAll('#paper .session')].map(item => item.textContent + item.closest('.line').dataset.day).join()";

// A school with a finished timetable, as the others make it, and an invented name for the pictures.
async function finished(t, seconds = 60) {
  const { program, page } = t;
  await import_(t);
  invent(program, seconds);
  await t.home();
  await t.go("توزيع الأساتذة والحجرات");
  await t.propose();
  await t.home();
  await t.go("إنشاء التوقيت");
  t.check("a timetable is made", await t.make());
  return windows(t);
}

// The windows of the saved tables and of an exchange, and what they change.
function windows(t) {
  const { program, page } = t;
  const all = () => JSON.stringify([program.sql(TIMETABLE), program.sql("SELECT group_id, kind_id, teacher_id FROM links ORDER BY 1, 2")]);
  const of = like => program.sql(`SELECT t.id FROM teachers t JOIN kinds k ON k.id = t.kind_id
    JOIN links l ON l.teacher_id = t.id JOIN sessions s ON s.group_id = l.group_id WHERE k.name LIKE '%${like}%' GROUP BY t.id ORDER BY t.id`).map(([id]) => String(id));

  // The window of the saved tables, on عرض وطباعة.
  const tables = page.locator("dialog.saved");
  const line = name => tables.locator(".one").filter({ has: page.locator("b", { hasText: new RegExp(`^${name}$`) }) });
  const press = (name, what) => line(name).locator("button", { hasText: what }).click();
  const saved = {
    tables, line, press,
    async open() {
      await page.locator("#saved").click();
      await tables.waitFor();
    },
    async save(name) {
      await tables.locator(".name input").first().fill(name);
      await t.pause(500);
      await page.keyboard.press("Enter");
    },
    async close() {
      await tables.locator("button", { hasText: "إغلاق" }).click();
      await tables.waitFor({ state: "detached" });
    },
  };

  // The window of an exchange: two sport teachers, one group less until something clashes.
  const window_ = page.locator("dialog.exchange"), boxes = window_.locator("input"), stop = window_.locator(".result .stop");
  const main = window_.locator(".buttons .main:visible");
  const exchange = {
    window_, main, result: window_.locator(".result p"),
    async clash() {
      const [a, b] = of("البدنية"), [first, second] = [0, 1].map(at => window_.locator("select").nth(at));
      await page.locator("#exchange").click();
      await window_.waitFor();
      await first.selectOption(a);
      await second.selectOption(b);
      for (let at = 0; at < await boxes.count(); at++) {
        await boxes.nth(at).uncheck();
        await page.waitForTimeout(400);
        if (await stop.count()) return;
        await boxes.nth(at).check();
      }
      throw new Error("no exchange with a clash");
    },
    ready: () => window_.locator(".buttons .main", { hasText: /^حفظ$/ }).waitFor({ timeout: 90000 }),
  };
  return { all, of, saved, exchange };
}

// The window of a rule, on القواعد.
function ruleWindow(t) {
  const { program, page } = t;
  const window_ = page.locator("dialog"), fill = window_.locator(".fill select"), result = window_.locator(".result");
  return {
    window_, fill, result,
    rows: () => program.sql("SELECT id, type, mode, choice, all_levels FROM rules ORDER BY id"),
    line: text => page.locator("#rules li").filter({ hasText: text }),
    said: async text => { await t.said(text); await page.evaluate(() => say("")); },
    // The boxes of the sentence, then days and levels to click, until it says this.
    async write(values, ticks, sentence) {
      for (const [at, label] of values.entries()) if (label) await fill.nth(at).selectOption({ label });
      for (const name of ticks) await window_.locator(".ticks label").filter({ hasText: name }).click();
      await result.filter({ hasText: sentence }).waitFor();
    },
    yes: () => window_.locator(".buttons button").first().click(),
    async add(at) {
      await page.locator("#add").click();
      await window_.locator(".rule-types button").nth(at).click();
      await result.waitFor();
    },
  };
}

// A folder with the program of an older version and its school file, with a timetable.
function schoolOf(version) {
  const before = mkdtempSync(join(tmpdir(), "ecole-before-"));
  execFileSync("sh", ["-c", 'git archive "$1" ecole | tar -x -C "$2"', "sh", version, before], { cwd: ROOT });
  // Everything he can have in it: his own names, a free day, a locked session, a move that he can take back.
  const make = `if True:
    from ecole import assign, db, moves, solve
    con = db.connect()
    with con:
        con.execute("UPDATE school SET value = 'مدرسة التجربة' WHERE key = 'name'")
        con.execute("UPDATE school SET value = '25' WHERE key = 'solver_seconds'")
        con.execute("UPDATE teachers SET name = 'اسم خاص ' || id")
        con.execute("UPDATE kinds SET free_afternoon = 'off'")
    assign.assign(con, save=True)
    data = solve.read(con)
    sessions, _ = solve.Run(data, 25, 2).timetable()
    solve.save(con, data, sessions)
    with con: con.execute("UPDATE sessions SET locked = 1 WHERE id % 20 = 0")`;
  execFileSync(PYTHON, ["-c", make], { cwd: before, env: { ...process.env, ECOLE_DATA: before } });
  return before;
}

// حفظ PDF of what is chosen in the list, and how many pages it has.
async function pages(t, name) {
  const download = t.page.waitForEvent("download");
  await t.page.locator("#pdf").click();
  const file = join(t.program.data, `${name}.pdf`);
  await (await download).saveAs(file);
  if (SHOTS) copyFileSync(file, join(SHOTS, `${t.program.name}-${name}.pdf`));
  return Number(execFileSync("pdfinfo", [file], { encoding: "utf8" }).match(/Pages:\s+(\d+)/)[1]);
}

Object.assign(WAYS, {
  // He likes his timetable, saves it, tries another one, prints what changed, and goes back. Then a week in the year.
  async change(program) {
    const t = await open(program, { video: true }), { page } = t;
    const { all, of, saved, exchange } = await finished(t);
    const liked = all();
    await t.home();
    t.log("VIDEO from");
    await t.go("عرض وطباعة");
    await saved.open();
    await saved.save("الجدول 1");
    await saved.line("الجدول 1").waitFor();
    await t.pause(900);
    await saved.close();

    await page.locator("#edit").click();
    let moved = 0;
    for (let at = 0; moved < 2 && at < await page.locator(`${NAMES} .pick`).count(); at++) {
      await page.locator(`${NAMES} .pick`).nth(at).click();
      await page.waitForFunction(() => !document.querySelector("#line").textContent.startsWith("انتظر"));
      const good = page.locator(`${NAMES}[data-grade=good] .pick`);
      if (!await good.count()) { await page.keyboard.press("Escape"); continue; }
      await t.pause(600);
      await good.first().click();
      await page.locator("#line", { hasText: "تم نقل" }).waitFor();
      moved++;
      at += 8; // another day: else it can move the first one back
      await t.pause(600);
    }
    t.check("two sessions moved", moved === 2 && all() !== liked && !program.wrong().length, `${moved}`);

    await page.locator("[data-list=teachers]").click();
    await exchange.clash();
    await t.shot("clash");
    await t.pause(1200);
    const start = Date.now();
    await exchange.main.click();
    await exchange.ready();
    t.log("     ", await exchange.result.first().textContent(), `${((Date.now() - start) / 1000).toFixed(1)} s`);
    await t.shot("repaired");
    await t.pause(1200);
    await exchange.main.click();
    await exchange.window_.waitFor({ state: "detached" });
    t.check("the exchange with its repair is saved", !program.wrong().length, program.wrong()[0]);
    const changed = all();

    await page.locator("#edit").click();
    await saved.open();
    await saved.press("الجدول 1", "مقارنة");
    await saved.tables.locator(".different").waitFor();
    t.log("     ", (await saved.tables.locator(".different").innerText()).split("\n").join(" | ").slice(0, 500));
    await t.fits("the comparison");
    await t.shot("compare");
    await t.pause(1500);
    await saved.tables.locator("button", { hasText: "عرض الأوراق" }).click();
    await page.locator("#paper .session.changed").first().waitFor();
    await t.fits("the changed sheet");
    await t.shot("changed");
    await t.pause(900);
    const [since] = await page.evaluate(() => data.since);
    for (const list of ["groups", "teachers"]) {
      await page.locator(`[data-list=${list}]`).click();
      await page.locator("#range").selectOption(`since${since.id}`);
      if (list === "groups") await t.shot("print-changed");
      await t.pause(700);
      const wanted = Object.keys(since[list]).length;
      const made = await pages(t, `changed-${list}`);
      t.check(`only the changed ${list} are printed`, wanted > 0 && made === wanted && made < await page.locator("#choices option").count(), `${made} pages`);
    }
    await t.pause(900);
    t.log("VIDEO to");

    await saved.open();
    await saved.press("الجدول 1", "فتح");
    const asked = page.locator("dialog.saved-ask");
    await asked.locator("input").fill("الجدول 2");
    await t.shot("save-first");
    await asked.locator("button", { hasText: "حفظ ثم فتح" }).click();
    await t.said("تم فتح");
    await page.waitForLoadState("networkidle");
    t.check("«الجدول 1» is back, sessions and teachers", all() === liked && !program.wrong().length);
    await saved.open();
    await saved.press("الجدول 2", "فتح");
    await t.said("تم فتح");
    await page.waitForLoadState("networkidle");
    t.check("«الجدول 2» too, without a question", all() === changed);
    await saved.open();
    await saved.press("الجدول 1", "فتح");
    await t.said("تم فتح");
    await page.waitForLoadState("networkidle");

    // a teacher is absent
    const [sport] = of("البدنية");
    await t.home();
    await t.go("أستاذ غائب");
    await page.locator("#teacher").selectOption(sport);
    const days = page.locator("#days button"), rows = page.locator("#sessions tr");
    for (let at = 0; at < await days.count(); at++) {
      await days.nth(at).click();
      await page.waitForLoadState("networkidle");
      if (await rows.count()) break;
    }
    // The last of the list: not the best one, and the paper must not say why.
    for (const list of await rows.locator("select").all()) await list.selectOption({ index: await list.locator("option").count() - 1 });
    await t.shot("absent");
    const paper = join(program.data, "absent.pdf");
    await page.pdf({ path: paper, preferCSSPageSize: true });
    t.check("the sheet of the absent teacher has names, and no reason",
      await page.locator("#paper .absence tbody td:last-child").evaluateAll(all => all.length > 0 && all.every(({ textContent }) => textContent && !/يوم راحة|لا يعمل/.test(textContent))),
      (await page.locator("#paper .absence tbody td:last-child").allTextContents()).join(" | "));
    t.check("nothing is saved", all() === liked);

    // a time when he cannot work: the morning of his first day
    const [[day, dayName]] = program.sql(`SELECT s.day_id, d.name FROM sessions s JOIN days d ON d.id = s.day_id JOIN lines n ON n.id = s.line_id
      JOIN subjects j ON j.id = n.subject_id JOIN links k ON k.group_id = s.group_id AND k.kind_id = j.kind_id
      WHERE k.teacher_id = ${sport} AND s.start < 660 ORDER BY 1`);
    const [[name]] = program.sql(`SELECT name FROM teachers WHERE id = ${sport}`);
    await t.home();
    await t.go("الأساتذة");
    const names = await page.locator("tbody tr td:first-child input").evaluateAll(all => all.map(box => box.value));
    await page.locator("tbody tr").nth(names.indexOf(name)).getByRole("button", { name: "أوقات لا يعمل فيها" }).click();
    await page.locator("dialog").getByRole("button", { name: new RegExp(`${dayName} صباحا:`) }).click();
    await page.locator("dialog .buttons button", { hasText: "حفظ" }).click();
    await t.said("الحل");
    t.log("     said:", await page.locator(".message").textContent());
    await t.shot("busy");
    await t.home();

    // a hard session: a line that is not one yet
    await t.go("الإعدادات");
    await t.go("المستويات والحجم الساعي");
    await page.locator("#levels button", { hasText: "السنة الثالثة" }).click();
    const tick = page.locator("#lines tbody tr:not([hidden]) input.check:not(:checked)").first();
    await tick.check();
    await t.said("تم الحفظ");
    await t.shot("hard");
    await t.go("الإعدادات");
    await t.home();
    await t.go("إنشاء التوقيت");
    for (const text of await t.messages()) t.log("     -", text);
    await t.shot("before-repair");
    t.check("the timetable is repaired", await t.make());
    t.check("the checker finds nothing", !program.wrong().length, program.wrong()[0]);
    t.check("his morning is empty now", program.sql(`SELECT count(*) FROM sessions s JOIN lines n ON n.id = s.line_id
      JOIN subjects j ON j.id = n.subject_id JOIN links k ON k.group_id = s.group_id AND k.kind_id = j.kind_id
      JOIN busy b ON b.teacher_id = k.teacher_id AND b.day_id = s.day_id AND s.start < b.end AND s.start + s.minutes > b.start
      WHERE k.teacher_id = ${sport}`)[0][0] === 0 && day > 0);
    t.check("ready", (await t.home()).startsWith("التوقيت جاهز"));
    return t;
  },

  // The program is closed, or the power goes, in the middle of an exchange with repair.
  async cut(program) {
    const t = await open(program), { page } = t;
    const { all, exchange } = await finished(t, 30);
    const before = all();
    await t.home();
    await t.go("توزيع الأساتذة والحجرات");
    for (const [what, signal, isReady] of [["closed while it repairs", "SIGTERM", false], ["killed while it repairs", "SIGKILL", false],
      ["closed while the result waits", "SIGTERM", true]]) {
      await exchange.clash();
      await exchange.main.click();
      if (isReady) await exchange.ready();
      else await page.waitForTimeout(2500);
      const children = program.children();
      await program.kill(signal);
      if (isReady) await exchange.main.click();
      await page.locator(".closed").waitFor({ timeout: 20000 });
      const isAlive = () => children.some(pid => existsSync(`/proc/${pid}`));
      for (let i = 0; i < 50 && isAlive(); i++) await page.waitForTimeout(200);
      t.check(`${what}: the solver ends too`, !isAlive());
      await t.shot("cut");
      await program.start();
      await page.waitForFunction(() => !document.querySelector(".closed"), null, { timeout: 20000 });
      const isBack = await page.locator("dialog.exchange .buttons .main:enabled", { hasText: "تبديل وتصحيح التوقيت" }).waitFor({ timeout: 10000 }).then(() => true, () => false);
      await t.shot("again");
      t.check(`${what}: the window begins again`, isBack, (await exchange.result.allTextContents()).join(" | "));
      t.check(`${what}: nothing is saved`, all() === before && program.sql("PRAGMA integrity_check")[0][0] === "ok");
      await page.keyboard.press("Escape");
      await exchange.window_.waitFor({ state: "detached" });
    }
    await exchange.clash();
    await exchange.main.click();
    await exchange.ready();
    await exchange.main.click();
    await exchange.window_.waitFor({ state: "detached" });
    t.check("then the exchange works", all() !== before && !program.wrong().length, program.wrong()[0]);
    return t;
  },

  // A saved table whose teacher and level are gone.
  async gone(program) {
    const t = await open(program), { page } = t;
    const { all, saved } = await finished(t, 20);
    await t.home();
    await t.go("عرض وطباعة");
    await saved.open();
    await saved.save("الجدول 1");
    await saved.line("الجدول 1").waitFor();
    await saved.close();
    const [[teacher]] = program.sql("SELECT t.name FROM teachers t JOIN kinds k ON k.id = t.kind_id JOIN links l ON l.teacher_id = t.id WHERE k.name LIKE '%الفرنسية%'");
    const [[level, id]] = program.sql("SELECT l.name, l.id FROM levels l WHERE has_timetable ORDER BY pos DESC");
    const drop = async (at, what) => {
      await page.locator("tbody tr").nth(at).locator(".remove").click();
      await t.yes();
      await t.said("تم الحذف");
      t.log("     removed:", what);
    };
    await t.home();
    await t.go("الأساتذة");
    const names = await page.locator("tbody tr td:first-child input").evaluateAll(all => all.map(box => box.value));
    await drop(names.indexOf(teacher), teacher);
    await t.home();
    await t.go("الأفواج");
    await page.locator(".types button", { hasText: level }).click();
    while (await page.locator("tbody tr:not([hidden]) .remove").count()) {
      await page.locator("tbody tr:not([hidden]) .remove").first().click();
      await t.yes();
      await page.waitForTimeout(600);
    }
    await t.home();
    await t.go("الإعدادات");
    await t.go("المستويات والحجم الساعي");
    await page.locator("#levels button", { hasText: level }).click();
    await page.locator("#remove").click();
    await t.yes();
    await t.said("تم الحذف");
    t.check("the level is gone", program.sql(`SELECT count(*) FROM levels WHERE id = ${id}`)[0][0] === 0);
    await t.go("الإعدادات");
    await t.home();
    await t.go("عرض وطباعة");
    await saved.open();
    await saved.press("الجدول 1", "مقارنة");
    await saved.tables.locator(".different").waitFor();
    t.log("     ", (await saved.tables.locator(".different").innerText()).split("\n").join(" | ").slice(0, 700));
    await t.shot("compare");
    await saved.tables.locator("button", { hasText: "رجوع" }).click();
    await saved.press("الجدول 1", "فتح");
    const asked = page.locator("dialog.saved-ask");
    if (await asked.waitFor({ timeout: 1500 }).then(() => true, () => false)) await asked.locator("button", { hasText: "فتح بدون حفظ" }).click();
    await t.said("تم فتح");
    const said = await page.locator(".message").textContent();
    t.check("he reads what did not come back", said.includes(teacher) && said.includes(level), said);
    await t.fits("the opened table");
    await t.shot("opened");
    t.check("the other groups have all their sessions", program.sql(`SELECT count(*) FROM groups g JOIN levels l ON l.id = g.level_id WHERE l.has_timetable
      AND NOT EXISTS (SELECT 1 FROM sessions s WHERE s.group_id = g.id)`)[0][0] === 0);
    await page.locator(".message").click();
    t.log("     next:", await t.home());
    await t.go("توزيع الأساتذة والحجرات");
    await t.propose();
    await t.home();
    await t.go("إنشاء التوقيت");
    for (const text of await t.messages()) t.log("     -", text);
    if (await page.locator("#start").isEnabled()) t.check("and it goes on with a new run", await t.make() && !program.wrong().length);
    else t.check("and it goes on with a new run", false);
    t.check("the table is still there", program.sql("SELECT count(*) FROM saved")[0][0] === 1 && all().length > 0);
    return t;
  },

  // The disk is full while a table is saved, and while one is opened.
  async full(program) {
    const t = await open(program), { page } = t;
    t.isBreaking = true;
    const { all, saved } = await finished(t, 20);
    const inTables = () => JSON.stringify(["saved", "saved_sessions", "saved_links"].map(name => program.sql(`SELECT * FROM ${name}`)));
    await t.home();
    await t.go("عرض وطباعة");
    await saved.open();
    await saved.save("الجدول 1");
    await saved.line("الجدول 1").waitFor();
    const before = all(), kept = inTables();
    let makeRoom = program.fill();
    await saved.save("الجدول 2");
    await saved.tables.locator(".stop", { hasText: "القرص ممتلئ" }).waitFor();
    await t.shot("full");
    t.check("full: he reads it, nothing is half saved", inTables() === kept && all() === before);
    await saved.press("الجدول 1", "مقارنة");
    await saved.tables.locator(".different").waitFor();
    t.check("full: it can still be compared", (await saved.tables.locator(".different").textContent()).startsWith("لم يتغير"));
    await saved.tables.locator("button", { hasText: "رجوع" }).click();
    makeRoom();
    await saved.save("الجدول 2");
    await saved.line("الجدول 2").waitFor();
    t.check("with room again it is saved", program.sql("SELECT count(*) FROM saved_sessions WHERE saved_id = 2")[0][0] === JSON.parse(before)[0].length);
    makeRoom = program.fill();
    await saved.press("الجدول 1", "فتح");
    await saved.tables.locator(".stop", { hasText: "القرص ممتلئ" }).waitFor();
    t.check("full: a table is not opened, the timetable of now stays", all() === before);
    makeRoom();
    await saved.press("الجدول 1", "فتح");
    await t.said("تم فتح");
    t.check("with room again it opens", all() === before && program.sql("PRAGMA integrity_check")[0][0] === "ok");
    return t;
  },

  // He opens his school of version 0.4.0 with the new program, and gives it rules.
  async whole(program) {
    const before = schoolOf(V040);
    await program.takeOver(join(before, "ecole.db"));
    rmSync(before, { recursive: true });
    invent(program);
    program.python("from ecole import db; c = db.connect(); c.execute('UPDATE sessions SET locked = 0'); c.commit()"); // the way "old" has them
    const t = await open(program, { video: true }), { page } = t;
    const { all, exchange } = windows(t), { window_, result, rows, write, yes, add } = ruleWindow(t);
    t.check("ready at once", (await page.locator("#next").textContent()).startsWith("التوقيت جاهز"));
    const first = all();

    await t.go("الإعدادات");
    await t.go("القواعد");
    const n = rows().length;
    await page.locator("#inspector").click();
    await t.yes();
    await t.said("تمت الإضافة");
    t.check("the rules of the inspector are there, the timetable is as before", rows().length === n + 8 && all() === first);

    await t.go("مجموعات الحصص");
    await page.getByRole("button", { name: "إضافة مجموعة" }).click();
    await window_.locator("input").first().fill("مواد الحفظ");
    for (const name of ["التاريخ", "الجغرافيا"]) await window_.locator("li label", { hasText: name }).first().click();
    await t.shot("set");
    await yes();
    await page.locator("tbody tr", { hasText: "التاريخ، الجغرافيا" }).first().waitFor();
    await t.fits("the sets");
    await t.shot("sets");

    await t.go("القواعد");
    t.log("VIDEO from");
    await t.pause(900);
    await add(7);
    await t.pause(700);
    await write(["مواد الحفظ"], ["الأربعاء", "الخميس"], "الأربعاء، الخميس");
    t.log("     ", (await result.innerText()).replace(/\n+/g, " / "));
    await t.pause(1500);
    await t.shot("rule");
    await yes();
    await t.said("تمت الإضافة");
    await t.pause(900);
    await t.shot("rules");
    await t.home();
    await t.go("إنشاء التوقيت");
    await page.locator("#new").check();
    await t.pause(700);
    t.log("VIDEO wait");
    t.check("a timetable with all these rules", await t.make());
    t.log("VIDEO on");
    await t.pause(1500);
    t.check("the checker finds nothing", !program.wrong().length, program.wrong()[0]);
    t.check("the set is on its two days", program.sql(`SELECT DISTINCT d.name FROM sessions s JOIN days d ON d.id = s.day_id JOIN lines n ON n.id = s.line_id
      JOIN subjects j ON j.id = n.subject_id WHERE j.name IN ('التاريخ', 'الجغرافيا')`).every(([day]) => /الأربعاء|الخميس/.test(day)));

    await t.go("عرض وطباعة");
    const [[group]] = program.sql(`SELECT count(*) FROM groups g JOIN levels l ON l.id = g.level_id WHERE l.has_timetable
      AND l.pos < (SELECT min(l.pos) FROM lines n JOIN levels l ON l.id = n.level_id JOIN subjects j ON j.id = n.subject_id WHERE j.name = 'التاريخ')`);
    await page.locator("#choices").selectOption({ index: group });
    await t.shot("sheet");
    await t.pause(2500);
    t.log("VIDEO to");

    // against a strict rule: he reads which one, and may do it after a question. Then back.
    const made = all();
    await page.locator("#edit").click();
    const picks = page.locator(`${NAMES} .pick`), told = page.locator("#line");
    let against = "";
    for (let at = 0; !against && at < await picks.count(); at++) {
      await picks.nth(at).click();
      await page.waitForFunction(() => !document.querySelector("#line").textContent.startsWith("انتظر"));
      const key = await page.evaluate(() => [...placeOf].find(([, place]) => place.force && place.reasons.join().includes("القاعدة:"))?.[0].dataset.key);
      if (!key) { await page.keyboard.press("Escape"); continue; }
      const place = page.locator(`#paper [data-key="${key}"]`);
      await place.hover();
      against = await told.textContent();
      await t.shot("against");
      await place.click();
    }
    t.log("     ", against);
    await t.yes();
    await page.locator("#line", { hasText: "تم نقل" }).waitFor();
    t.check("the move names the rule, and is done after a question", against.includes("القاعدة:") && program.wrong().length > 0 && all() !== made);
    t.log("     ", (await page.locator("#state").innerText()).replace(/\n+/g, " / "));
    await t.shot("broken");
    await page.locator("#undo").click();
    await page.locator("#line", { hasText: "تم التراجع" }).waitFor();
    t.check("back again, nothing is broken", all() === made && !program.wrong().length);

    await page.locator("[data-list=teachers]").click();
    await exchange.clash();
    await t.shot("clash");
    const start = Date.now();
    await exchange.main.click();
    await exchange.ready();
    t.log("     ", await exchange.result.first().textContent(), `${((Date.now() - start) / 1000).toFixed(1)} s`);
    await exchange.main.click();
    await exchange.window_.waitFor({ state: "detached" });
    t.check("the exchange with its repair is saved, the checker finds nothing", all() !== made && !program.wrong().length, program.wrong()[0]);

    await page.locator("#edit").click();
    for (const list of ["groups", "teachers"]) {
      await page.locator(`[data-list=${list}]`).click();
      await page.locator("#range").selectOption("all");
      const from = Date.now(), made = await pages(t, `all-${list}`);
      t.check(`a page for each of the ${list}`, made === await page.locator("#choices option").count(), `${made} pages in ${((Date.now() - from) / 1000).toFixed(1)} s`);
    }
    return t;
  },

  // A school file of version 0.3.0 with a timetable: from the folder data, and with «فتح نسخة».
  async old(program) {
    const before = schoolOf(V030), file = join(program.data, "ecole.db");
    const rows = path => JSON.parse(python(`if True:
    import json, sqlite3, sys
    c = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    names = [n for n, in c.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite%'")]
    print(json.dumps({n: [dict(r) for r in c.execute(f"SELECT * FROM {n}")] for n in names}))`, path));
    const old = rows(join(before, "ecole.db"));
    // The old columns of the rules: version 16 has them as rows of the table rules.
    for (const row of old.subjects) for (const key of ["edge", "edge_rule"]) delete row[key];
    for (const row of old.lines) delete row.morning;
    old.school = old.school.filter(row => row.key !== "morning");
    const [pairs] = [old.pairs, delete old.pairs];
    const isKept = () => {
      const now = rows(file), lost = [];
      for (const [table, all] of Object.entries(old)) for (const row of all)
        if (!now[table]?.some(other => Object.entries(row).every(([key, value]) => other[key] === value))) lost.push([table, row]);
      for (const pair of pairs) if (!now.rules.some(r => r.type === "not_same_day" && r.subject_a === pair.subject_a
        && r.subject_b === pair.subject_b && r.mode === pair.same_day)) lost.push(["pairs", pair]);
      return [lost.length === 0 && old.sessions.length === 600 && now.sessions.length === 600, JSON.stringify(lost.slice(0, 3))];
    };
    await program.takeOver(join(before, "ecole.db"));
    const t = await open(program), { page } = t;
    t.check("the old file: every row and value is there", ...isKept());
    t.check("ready at once", (await page.locator("#next").textContent()).startsWith("التوقيت جاهز"), await page.locator("#next").textContent());
    t.check("a copy of before", readdirSync(join(program.data, "copies")).some(name => name.includes("v8")));
    await t.go("عرض وطباعة");
    t.check("its sheets are on show", await page.locator("#paper .session").count() > 20);
    const paper = await page.evaluate(EVERYTHING);
    await t.shot("sheet");
    await t.go("إنشاء التوقيت");
    for (const text of await t.messages()) t.log("     -", text);
    t.check("a repair of the old one", await t.make());
    const locked = old.sessions.filter(s => s.locked);
    const now = new Set(rows(file).sessions.map(s => [s.group_id, s.line_id, s.day_id, s.start].join()));
    t.check(`${locked.length} locked sessions stay`, locked.length > 0 && locked.every(s => now.has([s.group_id, s.line_id, s.day_id, s.start].join())) && !program.wrong().length);

    // the same file from a USB stick
    await t.home();
    await t.go("الإعدادات");
    await t.go("النسخ الاحتياطية");
    await page.locator("#file").setInputFiles(join(before, "ecole.db"));
    await t.yes();
    await t.said("تم فتح النسخة");
    t.check("opened with «فتح نسخة»: every row and value is there", ...isKept());
    await t.go("عرض وطباعة");
    t.check("the same sheet", await page.evaluate(EVERYTHING) === paper);
    rmSync(before, { recursive: true });
    return t;
  },
});

for (const name of process.argv.slice(2).length ? process.argv.slice(2) : Object.keys(WAYS)) {
  const program = new Program(name);
  let t;
  if (name === "disk" || name === "full") program.disk = "3m";
  try {
    await program.start();
    t = await WAYS[name](program);
  } catch (error) {
    failed++;
    console.log(name, "FAILED", error.stack);
  } finally {
    program.look();
    if (SHOTS && existsSync(join(program.data, "ecole.db"))) copyFileSync(join(program.data, "ecole.db"), join(SHOTS, `${name}.db`));
    console.log(name, "most memory in MB:", JSON.stringify(program.memory));
    if (program.errors) console.log(name, "log:", program.errors.slice(-3000));
    await t?.context.close();
    await t?.browser.close();
    await program.kill();
    rmSync(program.data, { recursive: true });
  }
}
console.log(failed ? `${failed} WRONG` : "all right");
process.exit(failed ? 1 : 0);
