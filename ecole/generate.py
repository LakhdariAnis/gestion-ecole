"""The page إنشاء التوقيت: runs the solver as another process, follows it, and saves what it found.

The solver process only searches. The server saves, so that a cancelled run can never change the timetable, and
the best timetable so far can be kept at any moment. ortools is never imported here.
"""
import json
import os
import subprocess
import sys
import threading
import time
import traceback
from contextlib import closing

from ecole import api, copies, db, reasons
from ecole.check import check, empty_time

INPUT = ("days", "kinds", "subjects", "pairs", "levels", "lines", "blocks", "groups", "teachers", "links")

COMMAND = ("-m", "ecole.solve")
REPLACE = "يوجد توقيت من قبل. كل الحصص غير المثبتة ستتغير. هل تريد إنشاء توقيت جديد؟"
MADE = "تم إنشاء توقيت {groups}"
OLD = "يوجد توقيت، لكنه لم يعد يوافق معلومات المدرسة. الحل: أنشئ التوقيت من جديد."

EMPTY = "الوقت الفارغ بين الحصص في الأسبوع: {total}. {teachers}."
NO_EMPTY = "لا يوجد وقت فارغ بين حصص أساتذة عدة أفواج."

LOCKED = "عدد الحصص المثبتة: {n}. تبقى في مكانها."

# The rules of the school that check.py says are not kept.
RULES = {
    "edge": "{group}: {detail} يوم {day} على {time}، وليست في أول الفترة أو آخرها.",
    "max_per_day": "{group}: عدد حصص {detail} يوم {day} أكثر من المسموح.",
    "same_day": "{group}: {detail} في نفس اليوم ({day}).",
    "alternate": "{group}: {detail} يوم {day} وفي اليوم الذي قبله.",
    "free_day": "{teacher}: بدون يوم راحة.",
    "free_afternoon": "{teacher}: بدون مساء فارغ في الأسبوع.",
    "chosen_day": "{teacher}: له حصص يوم {day}، وهو يوم الراحة الذي اخترته.",
}


class Stopped(Exception):
    """No new timetable. The reason is 'nothing', 'links', 'hours', 'quick', 'locked', 'impossible', 'time', 'changed'
    or 'wrong'."""

    def __init__(self, reason, message, group=None, session=None):
        super().__init__(message)
        self.reason = reason
        self.group, self.session = group, session  # id of the group, (day, start) of the locked session


def read(con):
    data = {table: [dict(row) for row in con.execute(f"SELECT * FROM {table} ORDER BY rowid")] for table in INPUT}
    data["locked"] = [dict(row) for row in con.execute("SELECT * FROM sessions WHERE locked ORDER BY id")]
    return data


def save(con, data, sessions):
    """Replace all sessions that are not locked, or change nothing."""
    with con:
        con.execute("BEGIN IMMEDIATE")
        if read(con) != data:
            raise Stopped("changed", "The school was changed while the timetable was made")
        con.execute("DELETE FROM sessions WHERE NOT locked")
        locked = {(s["group_id"], s["line_id"], s["day_id"], s["start"], s["minutes"]) for s in data["locked"]}
        con.executemany("INSERT INTO sessions (group_id, line_id, day_id, start, minutes) VALUES (?, ?, ?, ?, ?)",
                        [s for s in sessions if s not in locked])
        con.execute("DELETE FROM lines WHERE level_id IS NULL AND id NOT IN (SELECT line_id FROM sessions)")
        wrong = [b for b in check(con) if b.mode == "strict"]
        if wrong:
            raise Stopped("wrong", f"The checker refuses the new timetable: {wrong[0]}")
        db.copy("generate")  # reads the disk, where the old timetable still is


class Generator:
    """The one run of the solver. It goes on when the page is closed."""

    def __init__(self):
        self.lock = threading.Lock()  # held for every change of what follows
        self.process = self.thread = None
        self.seconds = 0  # longest time of the run
        self.began = 0
        self.phase = ""
        self.best = None  # the sessions of the best full timetable so far
        self.cancelled = False
        self.found = []  # why the last run made no timetable
        self.longer = False  # whether more time could give a better result than the last run
        self.data = None  # the school when the last run ended: what it found is only true for this

    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def answer(self, method, parts, body, sure):
        if (method, parts) == ("POST", []):
            self.start(body == {"longer": True}, sure)
        elif (method, parts) in (("POST", ["enough"]), ("POST", ["cancel"])):
            self.stop(cancel=parts == ["cancel"])
        elif (method, parts) != ("GET", []):
            raise api.Refused(404, api.UNKNOWN)
        return self.status()

    def start(self, longer, sure):
        with self.lock:
            if self.running():
                return
            with closing(db.connect()) as con:
                if not sure and con.execute("SELECT 1 FROM sessions WHERE NOT locked").fetchone():
                    raise api.Question(REPLACE)
                data = read(con)
                usual = int(con.execute("SELECT value FROM school WHERE key = 'solver_seconds'").fetchone()[0])
            self.seconds = 2 * self.seconds if longer and self.longer else usual
            low = {}
            if os.name == "nt":
                low["creationflags"] = subprocess.BELOW_NORMAL_PRIORITY_CLASS | subprocess.CREATE_NO_WINDOW
            self.process = subprocess.Popen(
                [sys.executable, *COMMAND, "--server", "--seconds", str(self.seconds)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=sys.stderr, encoding="utf-8",
                cwd=db.HERE.parent,
                env={**os.environ, "ECOLE_DATA": str(db.path().parent.resolve())}, **low)
            if os.name != "nt":
                os.setpriority(os.PRIO_PROCESS, self.process.pid, 10)
            self.began, self.phase, self.best, self.cancelled = time.monotonic(), "", None, False
            self.found, self.longer = [], False
            self.thread = threading.Thread(target=self._follow, args=(data,), daemon=True)
            self.thread.start()

    def stop(self, cancel):
        """End the run now: keep the best timetable so far, or the old one."""
        with self.lock:
            if not self.running() or not cancel and not self.best:
                return
            self.cancelled = cancel
            self.process.kill()
        self.thread.join()

    def _follow(self, data):
        event = {}
        for line in self.process.stdout:
            try:
                event = json.loads(line)
            except ValueError:  # it was stopped in the middle of a line
                continue
            with self.lock:
                self.phase = event["phase"]
                if "sessions" in event:
                    self.best = [tuple(s) for s in event["sessions"]]
        self.process.wait()
        self.process.stdout.close()
        self.process.stdin.close()
        with self.lock:
            if self.cancelled:
                return
            try:
                with closing(db.connect()) as con:
                    if self.best:  # also when the process broke down after it
                        save(con, data, self.best)
                        self.longer = event["phase"] == "done" and not event["proven"]
                    elif event.get("phase") == "stopped":
                        self.found = [reasons.Reason(**r | {"groups": tuple(r["groups"])}) for r in event["reasons"]]
                        self.longer = event["reason"] == "time"
                    else:
                        self.found = [reasons.reason("crashed")]
                    self.data = read(con)
            except Stopped as stopped:
                self._failed(stopped.reason)
            except Exception as error:
                traceback.print_exc()
                self._failed(db.not_written(error) or "crashed")

    def _failed(self, reason):
        self.found = [reasons.reason(reason)]
        with closing(db.connect()) as con:
            self.data = read(con)

    def status(self):
        """All that the page shows."""
        with self.lock:
            if self.running():
                return {"running": True, "phase": self.phase, "full": bool(self.best),
                        "seconds": api.counted(int(time.monotonic() - self.began), "seconds"),
                        "limit": api.counted(self.seconds, "seconds")}
            with closing(db.connect()) as con:
                checks = reasons.find(con)
                same = self.data == read(con)
                groups = con.execute("""SELECT count(DISTINCT group_id) FROM sessions JOIN groups g ON g.id = group_id
                                        JOIN levels l ON l.id = g.level_id WHERE l.has_timetable""").fetchone()[0]
                broken = check(con) if groups else []
                empty = empty_time(con) if groups else []
                locked = con.execute("SELECT count(*) FROM sessions WHERE locked").fetchone()[0]
                previous = copies.previous(con) is not None
            is_right = groups > 0 and all(b.mode == "preferred" for b in broken)
            found = [r for r in self.found if same and r not in checks]
            return {
                "running": False,
                "cancelled": self.cancelled,
                "made": MADE.format(groups=api.counted(groups, "groups", groups == 2)) if is_right else None,
                "wishes": [sentence(b) for b in broken] if is_right else [],
                "empty": _empty(empty) if is_right and empty else None,
                "old": None if is_right or not groups else
                       api.rules_broken(broken) if api.only_school_rules(broken) else OLD,
                "locked": LOCKED.format(n=locked) if locked else None,
                "found": [_shown(r) for r in found],
                "checks": [_shown(r) for r in checks],
                "longer": api.counted(2 * self.seconds, "seconds") if self.longer and same else None,
                "previous": previous,
            }


def _empty(teachers):
    left = [(name, minutes) for name, minutes in teachers if minutes]
    return EMPTY.format(total=api.hours(sum(minutes for _, minutes in left)), teachers="، ".join(
        f"{name} ({api.hours(minutes)})" for name, minutes in left)) if left else NO_EMPTY


def sentence(broken):
    """What the checker found, for the director."""
    rule = "chosen_day" if broken.rule == "free_day" and broken.day else broken.rule
    return RULES[rule].format(group=broken.group, teacher=broken.teacher, day=broken.day,
                              time="" if broken.start is None else reasons.clock(broken.start),
                              detail=broken.detail.replace(" + ", " و"))


def _shown(reason):
    """page: where he solves it, or None."""
    return {"level": reason.level, "sentence": reason.sentence,
            "page": f"{reason.page}.html" if reason.page != "generate" else None}
