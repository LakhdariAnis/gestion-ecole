"""The page إنشاء التوقيت: runs the solver as another process, follows it, and saves what it found.

The solver process only searches. The server saves, so that a cancelled run can never change the timetable, and
the best timetable so far can be kept at any moment. ortools is never imported here.
"""
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
from collections import Counter
from contextlib import closing

from ecole import api, copies, db, reasons, wording
from ecole.check import check, empty_time, kept, kept_by_teachers

INPUT = ("days", "kinds", "subjects", "levels", "lines", "blocks", "groups", "teachers", "links", "busy",
         "sets", "members", "rules", "rule_levels", "rule_days", "orders", "boxes", "cards")

COMMAND = ("-m", "ecole.solve")
MINUTE = 60  # seconds; less in the tests
REPAIR_SECONDS = 60  # the longest repair after an exchange: he waits for it
REPLACE = "يوجد توقيت من قبل. كل الحصص غير المثبتة ستتغير. هل تريد إنشاء توقيت جديد؟"
REPLACE_FEW = "يوجد توقيت من قبل. تبقى الحصص في مكانها قدر الإمكان، ولا يتغير إلا ما يلزم. هل تريد المتابعة؟"
MADE = "تم إنشاء توقيت {groups}"
OLD = "يوجد توقيت، لكنه لم يعد يوافق معلومات المدرسة. الحل: أنشئ التوقيت من جديد."

KEPT = 20  # changes by hand that he can take back
MORE_EMPTY = "{teacher}: يزيد الوقت الفارغ بين حصصه في الأسبوع من {before} إلى {after}."

EMPTY = "الوقت الفارغ بين الحصص في الأسبوع: {total}. {teachers}."
NO_EMPTY = "لا يوجد وقت فارغ بين حصص أساتذة عدة أفواج."

MOVED = "عدد الحصص التي تغير مكانها: {n} من {all}."
NONE_MOVED = "لم يتغير مكان أي حصة."
NEW_SHEETS = " الأفواج التي تغير توقيتها: {groups}."

NO_UNSAVED = "هذا التوقيت لم يعد يوافق معلومات المدرسة. الحل: أنشئ التوقيت من جديد."

KEPT_WISHES = "القواعد المفضلة المحترمة: {n} من {all}."
EMPTY_TOTAL = "الوقت الفارغ بين الحصص في الأسبوع: {total}."

LOCKED = "عدد الحصص المثبتة: {n}. تبقى في مكانها."

# The rules of the school that check.py says are not kept.
RULES = {
    "max_per_day": "{group}: عدد حصص {detail} يوم {day} أكثر من المسموح.",
    "free_day": "{teacher}: بدون يوم راحة.",
    "free_afternoon": "{teacher}: بدون مساء فارغ في الأسبوع.",
    "busy": "{teacher}: له حصة مع {group} يوم {day} على {time}، وهو وقت لا يعمل فيه.",
    "chosen_day": "{teacher}: له حصص يوم {day}، وهو يوم الراحة الذي اخترته.",
    # The rows of the table rules: only the place, their own sentence follows.
    "not_same_day": "{group}: يوم {day}.",
    "not_next_day": "{group}: «{detail}» يوم {day} وفي اليوم الذي قبله.",
    "row": "{group}: {detail} يوم {day} على {time}.",
}
AND_RULE = " القاعدة: {rule}."
KEPT_OF = "محترمة {n} من {all}"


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


def places(con):
    """All sessions, as the solver gives them: (group, line, day, start, minutes)."""
    return [tuple(row) for row in con.execute("SELECT group_id, line_id, day_id, start, minutes FROM sessions ORDER BY id")]


def moved(old, new):
    """The old sessions that are not at their place any more."""
    return list((Counter(old) - Counter(new)).elements())


def remember(con, before):
    """Keep what a change by hand needs to be taken back. before: see the table moves."""
    con.execute("INSERT INTO moves (before) VALUES (?)", [json.dumps(before)])
    con.execute("DELETE FROM moves WHERE id NOT IN (SELECT id FROM moves ORDER BY id DESC LIMIT ?)", [KEPT])


def save(con, data, sessions, change=None):
    """Replace all sessions that are not locked, or change nothing.

    data: the school as it is saved now. change: see Generator.start()."""
    with con:
        con.execute("BEGIN IMMEDIATE")
        if read(con) != data:
            raise Stopped("changed", "The school was changed while the timetable was made")
        before = change(con) if change else None
        _put(con, data, sessions)
        if before:  # after the old sessions are gone: their trigger empties the table
            con.execute("DELETE FROM moves")
            remember(con, before)
        wrong = [b for b in check(con) if b.mode == "strict"]
        if wrong:
            raise Stopped("wrong", f"The checker refuses the new timetable: {wrong[0]}")
        db.copy("generate")  # reads the disk, where the old timetable still is


def _put(con, data, sessions):
    """The sessions that are not locked give way to these."""
    con.execute("DELETE FROM sessions WHERE NOT locked")
    locked = {(s["group_id"], s["line_id"], s["day_id"], s["start"], s["minutes"]) for s in data["locked"]}
    con.executemany("INSERT INTO sessions (group_id, line_id, day_id, start, minutes) VALUES (?, ?, ?, ?, ?)",
                    [s for s in sessions if s not in locked])
    con.execute("DELETE FROM lines WHERE level_id IS NULL AND id NOT IN (SELECT line_id FROM sessions)")


def keep_awake(on):
    """Windows does not go to sleep during a search, but the screen may. It holds for the thread that calls."""
    if os.name == "nt":
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | (1 if on else 0))  # ES_CONTINUOUS, ES_SYSTEM_REQUIRED


def _unsaved_file():
    """The best timetable of the run that goes on, for when the PC goes off or the program is closed before its end."""
    return db.path().with_name("best.json")


def _write_unsaved(found):
    half = _unsaved_file().with_suffix(".part")
    try:
        with open(half, "w", encoding="utf-8") as file:
            json.dump(found, file)
            file.flush()
            os.fsync(file.fileno())
        half.replace(_unsaved_file())
    except OSError:  # the search is worth more than this file
        traceback.print_exc()


def _forget_unsaved():
    try:
        _unsaved_file().unlink(missing_ok=True)
    except OSError:  # Windows, while another program reads it. After a save it is not offered: the timetable is another one
        traceback.print_exc()


def _read_unsaved(con):
    """What _write_unsaved() has kept, or None: nothing, or the school or its timetable is another one since then."""
    try:
        found = json.loads(_unsaved_file().read_text(encoding="utf-8"))
        same = found["school"] == read(con) and found["before"] == [list(s) for s in places(con)]
        return found if same else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


class Generator:
    """The one run of the solver. It goes on when the page is closed."""

    def __init__(self):
        self.lock = threading.Lock()  # held for every change of what follows
        self.process = self.thread = None
        self.seconds = 0  # so long without a better timetable end the run. Of a repair: its longest time
        self.began = 0
        self.newest = 0  # when the best timetable came
        self.event = {}  # the last thing that the solver said
        self.phase = ""
        self.best = None  # the sessions of the best full timetable so far
        self.cancelled = False
        self.found = []  # why the last run made no timetable
        self.longer = False  # whether more time could give a better result than the last run
        self.change = None  # see start()
        self.hold = False  # the last run is a repair: its result waits for accept()
        self.held = None  # the school that this result was made for, while it waits
        self.base = []  # the timetable that the last run changed as little as possible, or empty: a new one
        self.saved = None  # the timetable that the last run saved
        self.data = None  # the school when the last run ended: what it found is only true for this
        self.school = None  # the school when the last run began
        self.number = 0  # goes up with each better timetable, also over several runs
        self.quality = (0, [])  # the number of a timetable, and how good it is

    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def answer(self, method, parts, body, sure):
        if (method, parts) == ("POST", []):
            if body == {"longer": True}:
                self.start(sure, longer=True)
            else:
                self.start(sure, fresh=body == {"new": True})
        elif (method, parts) in (("POST", ["enough"]), ("POST", ["cancel"])):
            self.stop(cancel=parts == ["cancel"])
        elif (method, parts) == ("GET", ["unsaved"]):
            return self.unsaved()
        elif (method, parts) == ("POST", ["unsaved"]):
            self.save_unsaved()
        elif (method, parts) == ("POST", ["forget"]):
            with self.lock:
                if not self.running():
                    _forget_unsaved()
        elif (method, parts) != ("GET", []):
            raise api.Refused(404, api.UNKNOWN)
        return self.status()

    def start(self, sure, fresh=False, longer=False, change=None, hold=False):
        """fresh: do not look at the old timetable. longer: the last run again, with more time, and from
        its timetable when it made one.

        change: a function that changes the school through the connection it gets, without a transaction of its own.
        It is tried before the run and taken back, and saved together with the new timetable. What it returns is kept
        for the undo. hold: save nothing at the end, but wait for accept()."""
        with self.lock:
            if self.running():
                return
            if hold and longer and not (self.hold and self.longer):
                raise api.Refused(409, api.STALE)
            with closing(db.connect()) as con:
                if not sure and con.execute("SELECT 1 FROM sessions WHERE NOT locked").fetchone():
                    raise api.Question(REPLACE if fresh else REPLACE_FEW)
                data, now = read(con), places(con)
                if longer and self.longer:
                    change = self.change
                    # Else the sessions that the last run moved would count as the old ones.
                    base = self.base if self.saved == now else now if self.base else []
                else:
                    base = [] if fresh else now
                # The same school and the same timetable as at the end of the last run.
                goes_on = longer and self.longer and self.best and self.data == data and (hold or self.saved == now)
                con.execute("BEGIN IMMEDIATE" if change else "BEGIN")
                try:
                    if change:
                        change(con)
                    school = {"data": read(con), "old": base, "begin": self.best if goes_on else [],
                              "stops": [r._asdict() for r in reasons.find(con) if r.level == "stop"]}
                finally:
                    con.execute("ROLLBACK")
                usual = REPAIR_SECONDS if hold else MINUTE * int(
                    con.execute("SELECT value FROM school WHERE key = 'search_minutes'").fetchone()[0])
            self.seconds = 2 * self.seconds if longer and self.longer else usual
            low = {}
            if os.name == "nt":
                low["creationflags"] = subprocess.BELOW_NORMAL_PRIORITY_CLASS | subprocess.CREATE_NO_WINDOW
            self.process = subprocess.Popen(
                [sys.executable, *COMMAND, "--server", "--seconds" if hold else "--quiet", str(self.seconds)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=sys.stderr, encoding="utf-8",
                cwd=db.HERE.parent,
                env={**os.environ, "ECOLE_DATA": str(db.path().parent.resolve())}, **low)
            if os.name != "nt":
                os.setpriority(os.PRIO_PROCESS, self.process.pid, max(10, os.getpriority(os.PRIO_PROCESS, 0)))  # it cannot go up
            self.began = self.newest = time.monotonic()
            self.phase, self.best, self.cancelled = "", None, False
            self.found, self.longer, self.hold, self.held = [], False, hold, None
            self.change, self.base, self.saved, self.school = change, base, None, data
            unsaved = None if hold or change else {"school": data, "before": now, "base": base}
            self.thread = threading.Thread(target=self._follow, args=(data, school, unsaved), daemon=True)
            self.thread.start()

    def stop(self, cancel):
        """End the run now: keep the best timetable so far, or the old one."""
        with self.lock:
            if not self.running() or not cancel and not self.best:
                return
            self.cancelled = cancel
            self.process.kill()
        self.thread.join()

    def _follow(self, data, school, unsaved):
        keep_awake(True)
        try:
            self._listen(school, unsaved)
        finally:
            keep_awake(False)
        self._end(data, unsaved)

    def _listen(self, school, unsaved):
        self.event = event = {}
        try:
            self.process.stdin.write(json.dumps(school) + "\n")
            self.process.stdin.flush()
        except OSError:  # it has ended already: the reason comes below
            pass
        for line in self.process.stdout:
            try:
                event = json.loads(line)
            except ValueError:  # it was stopped in the middle of a line
                continue
            with self.lock:
                self.phase = event["phase"]
                if "sessions" in event:
                    found = [tuple(s) for s in event["sessions"]]
                    if found != self.best:
                        self.number += 1
                    self.best, self.newest = found, time.monotonic()
            self.event = event
            if unsaved and "sessions" in event:
                _write_unsaved(unsaved | {"sessions": event["sessions"]})
        self.process.wait()
        self.process.stdout.close()
        try:
            self.process.stdin.close()
        except OSError:  # what it did not read
            pass

    def _end(self, data, unsaved):
        event = self.event
        with self.lock:
            if self.cancelled:
                if unsaved:
                    _forget_unsaved()
                return
            try:
                with closing(db.connect()) as con:
                    if self.best:  # also when the process broke down after it
                        if self.hold:
                            self.held = data
                        else:
                            save(con, data, self.best, self.change)
                            self.change, self.saved = None, places(con)
                            _forget_unsaved()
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

    def unsaved(self):
        """found: whether the last run was broken off with a timetable that can still be saved.
        exists: whether it would take the place of another one."""
        with self.lock, closing(db.connect()) as con:
            found = not self.running() and _read_unsaved(con)
            return {"found": bool(found), "exists": bool(found and found["before"])}

    def save_unsaved(self):
        """He wants it. After that, the search can go on from it."""
        with self.lock:
            if self.running():
                raise api.Refused(409, api.STALE)
            with closing(db.connect()) as con:
                found = _read_unsaved(con)
                if not found:
                    raise api.Refused(409, NO_UNSAVED)
                sessions = [tuple(s) for s in found["sessions"]]
                try:
                    save(con, found["school"], sessions)
                except (Stopped, sqlite3.IntegrityError) as error:  # the file was changed by someone
                    _forget_unsaved()
                    raise api.Refused(409, NO_UNSAVED) from error
                self._drop()
                self.best, self.saved, self.data = sessions, places(con), read(con)
                self.base, self.longer, self.cancelled = [tuple(s) for s in found["base"]], True, False
                # Half of it: to go on takes twice as long.
                self.seconds = MINUTE * int(con.execute("SELECT value FROM school WHERE key = 'search_minutes'").fetchone()[0]) / 2
            _forget_unsaved()

    def accept(self):
        """Save the result of a repair, together with its change of the school. Stopped: something else changed since."""
        with self.lock:
            if self.running() or not self.held:
                raise api.Refused(409, api.STALE)
            with closing(db.connect()) as con:
                try:
                    if places(con) != self.base:  # moved by hand: save() only looks at the school and the locks
                        raise Stopped("changed", "The timetable was changed while the repair waited")
                    save(con, self.held, self.best, self.change)
                except Stopped:
                    self._drop()
                    raise
                self.change, self.saved, self.data = None, places(con), read(con)
                self.hold, self.held = False, None

    def forget(self):
        """Stop a repair, or forget its result. Another run goes on."""
        if self.hold:
            self.stop(cancel=True)
            with self.lock:
                if not self.running() and self.hold:
                    self._drop()

    def _drop(self):
        self.hold, self.held, self.change, self.best = False, None, None, None
        self.found, self.longer = [], False

    def repair(self):
        """What the window of an exchange shows: running and what status() says then, or
        ready: a result waits for accept(). moved: how many sessions it moves. found, longer: as in status()."""
        with self.lock:
            if not self.hold:
                return {"running": False, "ready": False, "moved": None, "found": [], "longer": None}
            if self.running():
                return self._progress()
            with closing(db.connect()) as con:
                same = self.data is None or self.data == read(con)
                return {"running": False, "ready": self.held is not None,
                        "moved": _changes(con, self.base, self.best) if self.held else None,
                        "found": [_shown(r) for r in self.found if same],
                        "longer": api.lasting(2 * self.seconds, True) if self.longer and same else None}

    def best_copy(self):
        """(the school in memory with the best timetable of the run that goes on, its number), or None.
        Nothing is written: he only looks at it."""
        with self.lock:
            return self._copy()

    def _copy(self):
        if not self.running() or self.hold or not self.best:
            return None
        con = sqlite3.connect(":memory:", check_same_thread=False)
        con.row_factory = sqlite3.Row
        try:
            with closing(db.connect()) as disk:
                if read(disk) != self.school:  # the end will not save it either
                    raise Stopped("changed", "The school was changed while the timetable was made")
                disk.backup(con)
            con.execute("PRAGMA foreign_keys = ON")
            with con:
                if self.change:
                    self.change(con)
                _put(con, self.school, self.best)
        except (Stopped, sqlite3.IntegrityError):
            con.close()
            return None
        return con, self.number

    def _quality(self):
        """How good the best one is, in sentences. Worked out once for each, the page asks every second."""
        if self.quality[0] != self.number:
            copy, said = self._copy(), []
            if copy:
                with closing(copy[0]) as con:
                    total = [0, 0]
                    _wishes(con, check(con), total)
                    empty = empty_time(con)
                if total[1]:
                    said.append(KEPT_WISHES.format(n=total[0], all=total[1]))
                if empty:
                    minutes = sum(minutes for _, minutes in empty)
                    said.append(EMPTY_TOTAL.format(total=api.hours(minutes)) if minutes else NO_EMPTY)
            self.quality = (self.number, said if copy else None)
        return self.quality[1]

    def _progress(self):
        return {"running": True, "phase": self.phase, "full": bool(self.best),
                "seconds": api.lasting(int(time.monotonic() - self.began)),
                "since": api.lasting(int(time.monotonic() - self.newest), True),
                "limit": api.lasting(self.seconds, True)}

    def _failed(self, reason):
        self.found = [reasons.reason(reason)]
        with closing(db.connect()) as con:
            self.data = read(con)

    def status(self):
        """All that the page shows."""
        with self.lock:
            if self.running():
                quality = self._quality() if self.best and not self.hold else None
                return self._progress() | {"number": self.number, "quality": quality}
            with closing(db.connect()) as con:
                checks = reasons.find(con)
                same = not self.hold and self.data == read(con)  # what a repair found is for repair()
                groups = con.execute("""SELECT count(DISTINCT group_id) FROM sessions JOIN groups g ON g.id = group_id
                                        JOIN levels l ON l.id = g.level_id WHERE l.has_timetable""").fetchone()[0]
                broken = check(con) if groups else []
                empty = empty_time(con) if groups else []
                locked = con.execute("SELECT count(*) FROM sessions WHERE locked").fetchone()[0]
                previous = copies.previous(con) is not None
                now = places(con)
                free = con.execute("SELECT 1 FROM sessions WHERE NOT locked").fetchone() is not None
                changes = _changes(con, self.base, now) if self.base and self.saved == now else None
                is_right = groups > 0 and all(b.mode == "preferred" for b in broken)
                wishes = _wishes(con, broken) if is_right else []
            found = [r for r in self.found if same and r not in checks]
            return {
                "running": False,
                "cancelled": self.cancelled,
                "made": MADE.format(groups=api.counted(groups, "groups", groups == 2)) if is_right else None,
                "exists": free,  # there is a timetable to change or to replace
                "moved": changes if is_right else None,
                "wishes": wishes,
                "empty": _empty(empty) if is_right and empty else None,
                "old": None if is_right or not groups else
                       api.rules_broken(broken) if api.only_school_rules(broken) else OLD,
                "locked": LOCKED.format(n=locked) if locked else None,
                "found": [_shown(r) for r in found],
                "checks": [_shown(r) for r in checks],
                "longer": api.lasting(2 * self.seconds, True) if self.longer and same else None,
                "previous": previous,
            }


def _changes(con, old, new):
    gone = moved(old, new)
    groups = {s[0] for s in gone + moved(new, old)}
    titles = [row["title"] for row in con.execute("""
        SELECT g.id, l.name || ' ' || g.name AS title FROM groups g JOIN levels l ON l.id = g.level_id
        WHERE l.has_timetable ORDER BY l.pos, g.id""") if row["id"] in groups]
    return ((MOVED.format(n=len(gone), all=len(old)) if gone else NONE_MOVED)
            + (NEW_SHEETS.format(groups="، ".join(titles)) if titles else ""))


def _empty(teachers):
    left = [(name, minutes) for name, minutes in teachers if minutes]
    return EMPTY.format(total=api.hours(sum(minutes for _, minutes in left)), teachers="، ".join(
        f"{name} ({api.hours(minutes)})" for name, minutes in left)) if left else NO_EMPTY


def _wishes(con, broken, total=None):
    """One line for each preferred rule, those that are not always kept first: its sentence, how often it is kept, and
    where it is not. total: [kept, all], counted up over all these rules."""
    of_rows, by_teachers, found = kept(con, broken), kept_by_teachers(con, broken), []

    def add(rule, counts, some):
        if counts[1]:
            if total is not None:
                total[0], total[1] = total[0] + counts[0], total[1] + counts[1]
            found.append({"sentence": rule, "kept": KEPT_OF.format(n=counts[0], all=counts[1]), "places": [place(b) for b in some]})

    for r in api.rules(con):
        if r["mode"] == "preferred":
            add(r["sentence"], of_rows.get(r["id"], (0, 0)), [b for b in broken if b.row == r["id"]])
    for o in wording.of_orders(con):
        if o["mode"] == "preferred":
            row = "order", o["id"]
            add(o["sentence"], of_rows.get(row, (0, 0)), [b for b in broken if b.row == row])
    kinds = {k["id"]: k["name"] for k in con.execute("SELECT id, name FROM kinds")}
    for (rule, kind), counts in by_teachers.items():
        add(wording.of_kind(rule, kinds[kind]) if kind else wording.BUSY, counts,
            [b for b in broken if (b.rule, b.kind, b.mode) == (rule, kind, "preferred")])
    return sorted(found, key=lambda wish: not wish["places"])


def sentence(broken):
    """What the checker found, for the director."""
    return place(broken) + (AND_RULE.format(rule=broken.text) if broken.text else "")


def place(broken):
    """The same, for who knows the rule."""
    rule = "chosen_day" if broken.rule == "free_day" and broken.day else broken.rule
    if broken.row and rule not in RULES:
        rule = "row"
    return RULES[rule].format(group=broken.group, teacher=broken.teacher, day=broken.day,
                              time="" if broken.start is None else reasons.clock(broken.start),
                              detail=broken.detail.replace(" + ", " و"))


def _shown(reason):
    """page: where he solves it, or None."""
    return {"level": reason.level, "sentence": reason.sentence,
            "page": {"generate": None, "rules": "hours.html#rules"}.get(reason.page, f"{reason.page}.html")}
