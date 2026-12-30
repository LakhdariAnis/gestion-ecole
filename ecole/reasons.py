"""Says in Arabic why no timetable is possible, and what to change. Run: uv run python -m ecole.reasons

find() does the quick checks, before the solver starts. When the solver itself finds nothing, it looks for the
reason (why() in ecole/solve.py) and takes the sentence from here: all of them are in SENTENCES.
The web server uses this too, so nothing heavy is imported here.
"""
import itertools
import math
import sys
from collections import Counter, defaultdict
from contextlib import closing
from functools import lru_cache
from typing import NamedTuple

from ecole import api, db, wording
from ecole.api import hours
from ecole.check import School


class Reason(NamedTuple):
    level: str  # 'stop' or 'warning'
    sentence: str
    page: str  # that fixes it: teachers, groups, links, hours, times, days, rules, kinds, generate or timetable
    groups: tuple = ()  # the ids of the groups to change, for the page links


FREE = "الحل: اجعل هذا الترتيب «مفضلا»، أو اجعل إحدى حصصه «حرة»."

# key: (level, page, sentence)
SENTENCES = {
    # Quick checks
    "nothing": ("stop", "groups", "لا يوجد أي فوج يحتاج إلى توقيت. الحل: أضف الأفواج."),
    "teacher": ("stop", "links", "{n} بدون «{kind}»: {groups}. الحل: اختر أستاذا لكل فوج، أو أضف أستاذا."),
    "room": ("stop", "links", "{n} بدون حجرة: {groups}. الحل: اختر حجرة لكل فوج، أو أضف حجرات."),
    "shift": ("stop", "times", "{level}: لا توجد أوقات دراسة في {shift}. الحل: اكتب أوقاته، أو غيّر دوام الأفواج: {groups}."),
    "hours": ("stop", "hours", "{level}: مجموع الحصص {hours}، لكن وقت {shift} {time}. "
                               "الحل: صحّح عدد الحصص أو مدتها، أو صحّح الأوقات."),
    "times": ("stop", "times", "{level}: مجموع الحصص {hours}، لكن وقت {shift} {time}. الحل: صحّح أوقات هذا الدوام."),
    "day_off": ("stop", "days", "{days} ليس يوم دراسة الآن، فالوقت لا يكفي لحصص: {levels}. "
                                "الحل: أرجعه يوم دراسة، أو أضف وقتا في الأيام الأخرى، أو أنقص الحصص."),
    "days_off": ("stop", "days", "{days} ليست أيام دراسة الآن، فالوقت لا يكفي لحصص: {levels}. "
                                 "الحل: أرجعها أيام دراسة، أو أضف وقتا في الأيام الأخرى، أو أنقص الحصص."),
    "same_room": ("stop", "links", "{room}: فيها {a} و{b} معا يوم {day} من {start} إلى {end}. "
                                   "الحل: غيّر حجرة أحد الفوجين أو دوامه."),
    "same_room_often": ("stop", "links", "{room}: فيها {a} و{b} معا يوم {day} من {start} إلى {end}، وفي أوقات أخرى. "
                                         "الحل: غيّر حجرة أحد الفوجين أو دوامه."),
    "too_much": ("stop", "links", "{teacher}: مجموع الحصص {hours}{shifts}، لكن أوقات هذه الأفواج لا تسمح بأكثر من {time}. "
                                  "الحل: أعط بعض الأفواج لأستاذ آخر، أو أضف أستاذا."),
    "too_much_free_day": ("stop", "links", "{teacher}: مجموع الحصص {hours}{shifts}، لكن أوقات هذه الأفواج لا تسمح بأكثر من "
                                           "{time} مع يوم راحة. الحل: أعط بعض الأفواج لأستاذ آخر، أو أضف أستاذا."),
    "many_sessions": ("stop", "hours", "{level}، {subject}: {n} في الأسبوع، لكن {shift} فيه {days}، "
                                       "وفي اليوم {most} على الأكثر. الحل: أنقص عدد الحصص، أو ارفع العدد المسموح في اليوم."),
    # Strict rules, for what can be counted
    "two_subjects": ("stop", "rules", "{level}: لا يوجد حل مع القاعدة: {rule}. يلزم لها {needed}، لكن {shift} فيه {days}. "
                                      "الحل: أنقص عدد الحصص، أو اجعل هذه القاعدة «مفضلة»."),
    "alternate_days": ("stop", "rules", "{level}: لا يوجد حل مع القاعدة: {rule}. أكثر ما يمكن في {shift} هو {most}، "
                                        "لكن حصص «{subject}» تحتاج إلى {needed}. "
                                        "الحل: أنقص عدد الحصص، أو اجعل هذه القاعدة «مفضلة»."),
    "few_places": ("stop", "rules", "{level}: لا يوجد حل مع القاعدة: {rule}. عدد حصصها {n}، لكن المكان في {shift} لا يكفي إلا لعدد {most}. "
                                    "الحل: أنقص عدد الحصص، أو اجعل هذه القاعدة «مفضلة»."),
    "no_place": ("stop", "rules", "{level}: لا يوجد حل مع القاعدة: {rule}. لا يوجد في {shift} أي مكان لهذه الحصص. "
                                  "الحل: غيّر هذه القاعدة، أو اجعلها «مفضلة»."),
    "few_before": ("stop", "rules", "{level}: لا يوجد حل مع القاعدة: {rule}. عدد حصص «{b}» {n}، لكن عدد حصص «{a}» {most} فقط. "
                                    "الحل: صحّح عدد الحصص، أو اجعل هذه القاعدة «مفضلة»."),
    # Quick when they say the opposite, else after the search. who: levels or a group, or nothing
    "rules_together": ("stop", "rules", "{who}لا يوجد حل مع هذه القواعد معا:{rules}\nالحل: اجعل واحدة منها «مفضلة»."),
    # The order in the week. order: with its boxes
    "relax_order": ("stop", "hours", "{who}لا يوجد حل مع هذا الترتيب: {order}. " + FREE),
    "order_many": ("stop", "hours", "لا يوجد حل مع هذا الترتيب: {order}. تحتاج هذه الخانات إلى {n} في نفس اليوم، "
                                    "لكن أكثر ما يمكن في اليوم هو {most}. " + FREE),
    "order_long": ("stop", "hours", "لا يوجد حل مع هذا الترتيب: {order}. تحتاج هذه الخانات إلى {time} في نفس اليوم، "
                                    "لكن أطول يوم في {shift} هو {most}. " + FREE),
    "order_period": ("stop", "hours", "لا يوجد حل مع هذا الترتيب: {order}. حصص هذه الخانات متتالية مباشرة وتحتاج إلى {time}، "
                                      "لكن أطول فترة في {shift} هي {most}. " + FREE),
    "order_days": ("stop", "hours", "لا يوجد حل مع هذا الترتيب: {order}. لا تكفي أيام {shift} لهذه الخانات: عدد الأيام {days}، "
                                    "وأكثر ما يمكن في اليوم هو {most}. " + FREE),
    "orders_together": ("stop", "hours", "{who}لا يوجد حل مع هذه القواعد معا:{rules}\n"
                                         "الحل: اجعل واحدة منها «مفضلة»، أو اجعل إحدى حصص الترتيب «حرة»."),
    "locked_order": ("stop", "sheets", "لا يوجد حل إذا بقي هذا التثبيت: {sessions}، مع الترتيب: {order}. "
                                       "الحل: ألغ التثبيت، أو اجعل هذا الترتيب «مفضلا»."),
    "locked_rules": ("stop", "sheets", "لا يوجد حل إذا بقي هذا التثبيت: {sessions}، مع هذه القواعد:{rules}\n"
                                       "الحل: ألغ التثبيت، أو اجعل واحدة من هذه القواعد «مفضلة»."),
    "long": ("stop", "hours", "{level}، {subject}: مدة الحصة {minutes}، لكن أطول وقت بدون استراحة في {shift} {time}. "
                              "الحل: أنقص مدة الحصة، أو غيّر الأوقات."),
    "uneven": ("warning", "links", "«{kind}»: الساعات مختلفة كثيرا. {a}: {most}، {b}: {least}. "
                                   "يمكنك إعطاء بعض الأفواج لأستاذ آخر."),
    "homeroom_twice": ("warning", "links", "{teacher}: عنده {n}: {groups}. عادة لكل «{kind}» فوج واحد. "
                                           "الحل: اختر أستاذا آخر لأحد الأفواج."),
    # The solver proved that nothing fits, and found something with this one rule relaxed
    "relax_locked": ("stop", "sheets", "لا يوجد حل مع الحصص المثبتة. الحل: ألغ تثبيت بعض الحصص."),
    "locked_one": ("stop", "sheets", "لا يوجد حل مع هذه الحصة المثبتة: {sessions}. الحل: ألغ تثبيتها."),
    "locked_together": ("stop", "sheets", "لا يوجد حل إذا بقيت هذه الحصص المثبتة معا: {sessions}. "
                                             "الحل: ألغ تثبيت واحدة منها."),
    "relax_chosen_day": ("stop", "teachers", "لا يوجد حل مع يوم الراحة المختار: {teacher}، يوم {day}. "
                                             "الحل: اختر يوما آخر، أو اجعله «تلقائي»."),
    "relax_busy": ("stop", "teachers", "لا يوجد حل لأن {teacher} لا يعمل في بعض أوقات يوم {day}. "
                                       "الحل: غيّر هذه الأوقات، أو اجعلها «مفضلة»."),
    "relax_free_day": ("stop", "kinds", "لا يوجد حل مع يوم راحة لكل «{kind}». "
                                        "الحل: أضف أستاذا، أو اجعل القاعدة «مفضلة»."),
    "relax_free_afternoon": ("stop", "kinds", "لا يوجد حل مع مساء فارغ لكل «{kind}». الحل: اجعل القاعدة «مفضلة»."),
    "relax_teacher": ("stop", "links", "لا يوجد حل مع كل أفواج {teacher} ({n}). "
                                       "الحل: أعط بعض الأفواج لأستاذ آخر، أو أضف أستاذا."),
    "relax_rule": ("stop", "rules", "{who}لا يوجد حل مع القاعدة: {rule}. الحل: اجعل هذه القاعدة «مفضلة»."),
    "relax_max_per_day": ("stop", "hours", "لا يوجد حل مع العدد المسموح لحصص كل مادة في اليوم. "
                                           "الحل: ارفع هذا العدد لبعض المواد."),
    # The solver stopped for another reason
    "impossible": ("stop", "rules", "لا يوجد حل مع كل القواعد الحالية، ولم نجد قاعدة واحدة يكفي تغييرها. "
                                    "الحل: أضف أساتذة، أو اجعل أكثر من قاعدة «مفضلة»."),
    "impossible_group": ("stop", "hours", "{group}: لا يوجد حل لهذا الفوج، حتى بدون الأفواج الأخرى. "
                                          "الحل: راجع عدد حصصه ومدتها وأوقاته، أو اجعل بعض القواعد «مفضلة»."),
    "locked": ("stop", "sheets", "{group}: الحصة المثبتة يوم {day} على {start} لا يمكن أن تبقى في مكانها. "
                                    "الحل: ألغ تثبيتها."),
    "time": ("stop", "generate", "انتهى الوقت ({seconds}) ولم نجد توقيتا كاملا. هذا لا يعني أن الحل غير موجود. "
                                 "الحل: حاول من جديد لمدة أطول ({longer})."),
    "changed": ("stop", "generate", "تغيرت معلومات المدرسة أثناء العمل، ولم يتغير التوقيت القديم. "
                                    "الحل: أنشئ التوقيت من جديد."),
    "wrong": ("stop", "generate", "التوقيت الجديد فيه أخطاء، فلم نحفظه، ولم يتغير التوقيت القديم. "
                                  "الحل: أنشئ التوقيت من جديد."),
    "crashed": ("stop", "generate", "توقف العمل قبل النهاية، ولم يتغير التوقيت القديم. "
                                    "الحل: أغلق البرامج الأخرى ثم أنشئ التوقيت من جديد."),
    "full": ("stop", "generate", api.DISK_FULL),
    "read_only": ("stop", "generate", api.READ_ONLY),
}
AND_OTHERS = "{names}، وغيرها"
IN_SHIFTS = " مع أفواج ({shifts})"
SHOWN = 4  # names in one sentence


def reason(key, ids=(), **words):
    level, page, sentence = SENTENCES[key]
    return Reason(level, sentence.format(**words), page, tuple(ids))


def _of(groups):
    """The words and the ids of a sentence about some groups."""
    return {"n": api.counted(len(groups), "groups"), "groups": _names(g["title"] for g in groups),
            "ids": [g["id"] for g in groups]}


def clock(minutes):
    return f"{minutes // 60}:{minutes % 60:02}"


def locked_together(sessions, rules=(), orders=()):
    """sessions: the group, day and start of each. rules, orders: the sentences of what they are against, with an order."""
    said = _names(f"{group} يوم {day} على {clock(start)}" for group, day, start in sessions)
    if orders:
        return (reason("locked_rules", sessions=said, rules=_numbered([*rules, *orders])) if len(rules) + len(orders) > 1
                else reason("locked_order", sessions=said, order=orders[0]))
    return reason("locked_one" if len(sessions) == 1 else "locked_together", sessions=said)


def rules_together(rules, who="", orders=()):
    """The sentence for strict rules that are too much, one or more. rules, orders: their sentences. who: a group, or levels."""
    who = f"{who}: " if who else ""
    if len(rules) + len(orders) > 1:
        return reason("orders_together" if orders else "rules_together", who=who, rules=_numbered([*rules, *orders]))
    return reason("relax_order", who=who, order=orders[0]) if orders else reason("relax_rule", who=who, rule=rules[0])


def _numbered(sentences):
    return "".join(f"\n({n}) {one}" for n, one in enumerate(sentences, 1))


def _names(names):
    names = list(names)
    shown = "، ".join(names[:SHOWN])
    return AND_OTHERS.format(names=shown) if len(names) > SHOWN else shown


def find(con):
    """What is wrong with the school, as a list of Reason: first all that stops the solver, then the warnings."""
    def rows(sql):
        return [dict(row) for row in con.execute(sql)]

    def by_id(table):
        return {row["id"]: row for row in rows(f"SELECT * FROM {table} ORDER BY id")}

    levels, shifts, subjects, kinds = map(by_id, ("levels", "shifts", "subjects", "kinds"))
    days, groups, blocks = _times(con)
    links = {(k["group_id"], k["kind_id"]): k["teacher_id"] for k in rows("SELECT * FROM links")}
    lines = defaultdict(list)
    for n in rows("SELECT * FROM lines ORDER BY id"):
        lines[n["level_id"]].append(n)
    timed = [g for g in groups if g["has_timetable"]]

    found = [] if timed else [reason("nothing")]
    off = _days_off(con, groups, lines, blocks)
    if off:
        names, short = off
        found.append(reason("day_off" if len(names) == 1 else "days_off", days=_names(names),
                            levels=_names(dict.fromkeys(levels[g["level_id"]]["name"] for g in groups
                                                          if (g["level_id"], g["shift_id"]) in short))))
        groups_left = [g for g in groups if (g["level_id"], g["shift_id"]) not in short]
    else:
        groups_left = groups
    found += _missing(groups, timed, subjects, kinds, links, lines)
    found += _no_times(groups_left, levels, shifts, blocks)
    found += _hours([g for g in groups_left if g["has_timetable"]], levels, shifts, lines, blocks)
    found += _rooms(groups, by_id("rooms"), days, blocks)
    strict = {level: [r for r in some if r.mode == "strict"] for level, some in School(con).rules.items()}
    found += _sessions(timed, levels, shifts, subjects, strict, lines, blocks)
    found += _few_places(timed, levels, shifts, subjects, strict, lines, blocks)
    found += _opposite_rules(timed, levels, subjects, strict, lines, blocks)
    found += _orders(timed, days, levels, shifts, subjects, strict, lines, blocks)
    found += _homeroom(groups, by_id("teachers"), kinds, links)
    found += _teachers(timed, by_id("teachers"), shifts, subjects, kinds, links, strict, lines, blocks)
    return sorted(found, key=lambda r: r.level != "stop")


def shared_rooms(con):
    """Only the groups that are in one room at the same time."""
    days, groups, blocks = _times(con)
    rooms = {row["id"]: row for row in con.execute("SELECT * FROM rooms ORDER BY id")}
    return list(_rooms(groups, rooms, days, blocks))


def _times(con):
    """The study days {id: name}, the groups, and the times {(level, shift): [block]} of the study days."""
    days = {d["id"]: d["name"] for d in con.execute("SELECT * FROM days WHERE active ORDER BY pos, id")}
    groups = [dict(g) for g in con.execute("""
        SELECT g.*, l.name || ' ' || g.name AS title, l.has_timetable FROM groups g
        JOIN levels l ON l.id = g.level_id ORDER BY l.pos, g.id""")]
    blocks = defaultdict(list)
    for b in con.execute("SELECT * FROM blocks ORDER BY start"):
        if b["day_id"] in days:
            blocks[b["level_id"], b["shift_id"]].append(dict(b))
    return days, groups, blocks


def _days_off(con, groups, lines, blocks):
    """The days that are switched off, if their times are just what is missing: (names, {(level, shift)}), or None."""
    names, minutes = defaultdict(list), Counter()
    used = {(g["level_id"], g["shift_id"]): g["has_timetable"] for g in groups}
    for b in con.execute("SELECT b.*, d.name FROM blocks b JOIN days d ON d.id = b.day_id WHERE NOT d.active ORDER BY d.pos, d.id"):
        key = b["level_id"], b["shift_id"]
        if key in used:
            names[key].append(b["name"])
            minutes[key] += b["end"] - b["start"]
    short = set()
    for key, off in minutes.items():
        time = sum(b["end"] - b["start"] for b in blocks.get(key, ()))
        if not time or used[key] and time + off == sum(n["minutes"] * n["count"] for n in lines[key[0]]):
            short.add(key)
    return (list(dict.fromkeys(name for key in names if key in short for name in names[key])), short) if short else None


def _missing(groups, timed, subjects, kinds, links, lines):
    for k, kind in kinds.items():
        without = [g for g in timed if (g["id"], k) not in links
                   and any(subjects[n["subject_id"]]["kind_id"] == k for n in lines[g["level_id"]])]
        if without:
            yield reason("teacher", kind=kind["name"], **_of(without))
    without = [g for g in groups if g["room_id"] is None]
    if without:
        yield reason("room", **_of(without))


def _no_times(groups, levels, shifts, blocks):
    without = defaultdict(list)
    for g in groups:
        if not blocks[g["level_id"], g["shift_id"]]:
            without[g["level_id"], g["shift_id"]].append(g)
    for (level, shift), some in without.items():
        yield reason("shift", level=levels[level]["name"], shift=shifts[shift]["name"], **_of(some))


def _homeroom(groups, teachers, kinds, links):
    for t, row in teachers.items():
        mine = [g for g in groups if links.get((g["id"], row["kind_id"])) == t]
        if kinds[row["kind_id"]]["homeroom"] and len(mine) > 1:
            yield reason("homeroom_twice", teacher=row["name"], kind=kinds[row["kind_id"]]["name"], **_of(mine))


def _used(timed, blocks):
    """The shifts that the groups of each level have: {level: [shift]}. Without the shifts that have no times."""
    used = defaultdict(list)
    for level, shift in dict.fromkeys((g["level_id"], g["shift_id"]) for g in timed):
        if blocks[level, shift]:
            used[level].append(shift)
    return used


def _hours(timed, levels, shifts, lines, blocks):
    for level, used in _used(timed, blocks).items():
        wanted = sum(n["minutes"] * n["count"] for n in lines[level])
        time = {shift: sum(b["end"] - b["start"] for b in blocks[level, shift]) for shift in used}
        # If the hours fit one shift, the times of the other are wrong.
        key = "times" if wanted in time.values() else "hours"
        for shift in used:
            if time[shift] != wanted:
                yield reason(key, level=levels[level]["name"], hours=hours(wanted),
                             shift=shifts[shift]["name"], time=hours(time[shift]))


def _few_places(timed, levels, shifts, subjects, strict, lines, blocks):
    """More sessions than a strict rule leaves places for. Not for the ends of the periods: sessions stand side by side
    there, so their number proves nothing (sprint/rules.md). Then the search finds the rule."""
    for level, used in _used(timed, blocks).items():
        for r in strict[level]:
            some, others = ([n for n in lines[level] if n["id"] in side] for side in (r.a, r.b))
            count, before = sum(n["count"] for n in some), sum(n["count"] for n in others)
            if r.type in ("together", "next") and before > count:
                yield reason("few_before", level=levels[level]["name"], rule=r.text, a=r.name_a, b=r.name_b, n=before, most=count)
            if r.type in ("part", "days"):
                most = {shift: _fit(some, subjects, _allowed(r, blocks[level, shift])) for shift in used}
                shift = min(used, key=most.get)  # what fits the worst shift fits the others
                if most[shift] < count:
                    yield reason("few_places" if most[shift] else "no_place", level=levels[level]["name"], rule=r.text,
                                 shift=shifts[shift]["name"], n=count, most=most[shift])


def _allowed(rule, blocks):
    """The blocks in which a rule of the type part or days lets its sessions be."""
    if rule.type == "days":
        return [b for b in blocks if b["day_id"] in rule.days]
    first = {}
    for b in blocks:
        first[b["day_id"]] = min(b["period"], first.get(b["day_id"], b["period"]))
    return [b for b in blocks if (b["period"] == first[b["day_id"]]) == (rule.choice == "first")]


def _fit(lines, subjects, blocks):
    """Never more sessions of these lines than this fit into these blocks."""
    lengths = sorted(n["minutes"] for n in lines for _ in range(n["count"]))
    time = 0
    for b in blocks:
        sums = {0}  # what sessions side by side can fill
        for t in range(1, b["end"] - b["start"] + 1):
            if any(t - minutes in sums for minutes in set(lengths)):
                sums.add(t)
        time += max(sums)
    count, days = Counter(), len({b["day_id"] for b in blocks})
    for n in lines:
        count[n["subject_id"]] += n["count"]
    return min(sum(t <= time for t in itertools.accumulate(lengths)),
               sum(min(n, days * subjects[s]["max_per_day"]) for s, n in count.items()))


def _opposite_rules(timed, levels, subjects, strict, lines, blocks):
    """Two strict rules that can never be kept together. One sentence for all levels where it is so."""
    found = defaultdict(list)
    for level, used in _used(timed, blocks).items():
        shortest = min(sum(b["end"] - b["start"] for b in some) for shift in used for some in _periods(blocks[level, shift]))
        for r, s in itertools.combinations(strict[level], 2):
            ends = r.first | r.last | s.first | s.last
            longest = {}
            for n in lines[level]:
                if n["id"] in ends:
                    longest[n["subject_id"]] = max(n["minutes"], longest.get(n["subject_id"], 0))
            # Sessions that may stand at the ends can fill a whole period: then one is at both ends.
            whole = sum(minutes * subjects[subject]["max_per_day"] for subject, minutes in longest.items()) >= shortest
            if _opposite(r, s, whole) or _opposite(s, r, whole):
                found[r.text, s.text].append(levels[level]["name"])
    for rules, some in found.items():
        yield rules_together(rules, _names(some))


def _orders(timed, days, levels, shifts, subjects, strict, lines, blocks):
    """Strict orders in the week that counting proves impossible: alone, or with one strict rule."""
    for level, used in _used(timed, blocks).items():
        line = {n["id"]: n for n in lines[level]}
        for o in (r for r in strict[level] if r.type == "order"):
            most = subjects[line[min(o.a)]["subject_id"]]["max_per_day"]
            weeks = {shift: [(day, sum(b["end"] - b["start"] for b in blocks[level, shift] if b["day_id"] == day))
                             for day in days if any(b["day_id"] == day for b in blocks[level, shift])] for shift in used}

            def said(first, last):
                return wording.order(o.name_a, levels[level]["name"], first + 1, last + 1)

            alone = _order_alone(o, line, most, {shift: (weeks[shift], max(
                sum(b["end"] - b["start"] for b in some) for some in _periods(blocks[level, shift]))) for shift in used})
            if alone:
                key, shift, first, last, words = alone
                yield reason(key, order=said(first, last), shift=shifts[shift]["name"], **words)
                continue
            for r in strict[level]:
                both = (_against_place(o, r) if r.type == "place" else _against_together(o, r, line) if r.type == "together" else
                        next(filter(None, (_too_few_days(o, line, most, weeks[shift], r) for shift in used)), None)
                        if r.type == "days" and r.a & o.a else None)
                if both:
                    yield rules_together([r.text], levels[level]["name"], [said(*both)])


def _order_alone(order, line, most, weeks):
    """Why an order fits into no week: (key of the sentence, shift, first and last box, words), or None.
    weeks: {shift: (what _too_few_days() needs, minutes of the longest period)}."""
    def least(first, last):
        """The minutes of one session of each of these boxes."""
        return sum(min(line[n]["minutes"] for n in box) for box in order.boxes[first:last + 1])

    for shift, (week, period) in weeks.items():
        for first, last in _chains(order, ("next",)):
            if least(first, last) > period:
                return "order_period", shift, first, last, {"time": hours(least(first, last)), "most": hours(period)}
        found = _too_few_days(order, line, most, week)
        if found:
            first, last = found
            n, longest = last - first + 1, max(minutes for _, minutes in week)
            if found in _chains(order, ("day", "next")) and n > most:
                return "order_many", shift, *found, {"n": api.counted(n, "sessions", True), "most": api.counted(most, "sessions")}
            if found in _chains(order, ("day", "next")) and least(*found) > longest:
                return "order_long", shift, *found, {"time": hours(least(*found)), "most": hours(longest)}
            return "order_days", shift, *found, {"days": len(week), "most": api.counted(most, "sessions")}
    return None


def _chains(order, arrows):
    """The boxes (first, last) that these arrows tie together, the short ones first. A box between them has only one
    session: of two, one can end a day and the other begin the next."""
    n = len(order.boxes)
    return [(first, last) for size in range(1, n) for first, last in zip(range(n), range(size, n))
            if all(arrow in arrows for arrow in order.arrows[first:last])
            and all(sum(box.values()) == 1 for box in order.boxes[first + 1:last])]


def _too_few_days(order, line, most, week, rule=None):
    """The boxes (first, last) that do not fit into the days one after the other, without one too many. None: all fit,
    or they do not even without their order. week: [(day, minutes)]. rule: a rule of the type days."""
    boxes = [tuple(sorted((line[n]["minutes"], bool(rule) and n in rule.a) for n, count in box.items() for _ in range(count)))
             for box in order.boxes]

    def fit(boxes, arrows):
        @lru_cache(None)
        def go(day, box, left, count, minutes):
            """left: the sessions of this box that have no place yet. count, minutes: what is on this day already."""
            if not left:
                return box == len(boxes) - 1 or go(day, box + 1, boxes[box + 1], count, minutes)
            id, time = week[day]
            if count < most and any(minutes + one[0] <= time and not (one[1] and id not in rule.days)
                                    and go(day, box, left[:i] + left[i + 1:], count + 1, minutes + one[0])
                                    for i, one in enumerate(left) if one not in left[:i]):
                return True
            tied = box > 0 and left == boxes[box] and arrows[box - 1] != "any"  # to the last session, which is on this day
            return not tied and day < len(week) - 1 and go(day + 1, box, left, 0, 0)

        return go(0, 0, boxes[0], 0, 0)

    if fit(boxes, order.arrows) or not fit([tuple(sorted(itertools.chain(*boxes)))], ()):
        return None
    first, last = 0, len(boxes) - 1
    while not fit(boxes[first + 1:last + 1], order.arrows[first + 1:last]):
        first += 1
    while not fit(boxes[first:last], order.arrows[first:last - 1]):
        last -= 1
    return first, last


def _against_place(order, rule):
    """The boxes (first, last) whose sessions stand directly after each other, but cannot all be at an end of the period."""
    def right(some):
        return all(n not in rule.a or rule.choice != "last" and rule.first.issuperset(some[:i])
                   or rule.choice != "first" and rule.last.issuperset(some[i + 1:]) for i, n in enumerate(some))

    return next(((first, last) for first, last in _chains(order, ("next",))
                 if not any(map(right, itertools.product(*order.boxes[first:last + 1])))), None)


def _against_together(order, rule, line):
    """The boxes (first, last): more sessions of B up to the first than sessions of A that can come before them, and the
    next A in the last. None also when the level has too few sessions of A: that is another sentence."""
    def count(lines, box):
        return sum(n for one, n in box.items() if one in lines)

    a, b = ([count(side, box) for box in order.boxes] for side in (rule.a, rule.b))
    if sum(line[n]["count"] for n in rule.b) > sum(line[n]["count"] for n in rule.a):
        return None
    free = sum(line[n]["count"] for n in rule.a) - sum(a)
    first = next((k for k in range(len(a)) if sum(b[:k + 1]) > sum(a[:k + 1]) + free), None)
    return None if first is None else (first, next(k for k in range(first + 1, len(a)) if a[k]))


def _periods(blocks):
    """The blocks of each period of each day."""
    found = defaultdict(list)
    for b in blocks:
        found[b["day_id"], b["period"]].append(b)
    return found.values()


def _opposite(r, s, whole):
    """Whether no timetable of a level that has all these sessions can keep r and s. whole: a period can be filled with
    sessions that may stand at its ends."""
    if r.type == s.type == "part":
        return bool(r.a & s.a) and r.choice != s.choice
    if r.type == s.type == "days":
        return bool(r.a & s.a) and not r.days & s.days
    if r.type == s.type == "place":
        return bool(r.a & s.a) and {r.choice, s.choice} == {"first", "last"} and not whole
    if r.type not in ("together", "next"):
        return False
    if s.type in ("together", "next") and r.a <= s.b and s.a <= r.b:  # each before the other
        return True
    if s.type == "not_same_day":
        return bool(r.a <= s.a and r.b & s.b or r.a <= s.b and r.b & s.a)
    if r.type == "next":  # what is directly before a session of r.b
        return bool(r.b & s.b) and (s.type == "next" and not r.a & s.a or s.type == "not_after" and r.a <= s.a)
    return False


def _rooms(groups, rooms, days, blocks):
    inside = defaultdict(list)
    for g in groups:
        inside[g["room_id"]].append(g)
    order = list(days)
    for room, row in rooms.items():
        for a, b in itertools.combinations(inside[room], 2):
            both = sorted((order.index(x["day_id"]), max(x["start"], y["start"]), min(x["end"], y["end"]))
                          for x in blocks[a["level_id"], a["shift_id"]] for y in blocks[b["level_id"], b["shift_id"]]
                          if x["day_id"] == y["day_id"] and x["start"] < y["end"] and y["start"] < x["end"])
            if both:
                day, start, end = both[0]
                yield reason("same_room_often" if len(both) > 1 else "same_room", [a["id"], b["id"]], room=row["name"], a=a["title"],
                             b=b["title"], day=days[order[day]], start=clock(start), end=clock(end))


def _sessions(timed, levels, shifts, subjects, strict, lines, blocks):
    for level, used in _used(timed, blocks).items():
        count = Counter()
        for n in lines[level]:
            count[n["subject_id"]] += n["count"]
        needed = {s: math.ceil(n / subjects[s]["max_per_day"]) for s, n in count.items()}  # days
        # Only the shift that fits worst: what is enough for it is enough for the others.
        days = {shift: len({b["day_id"] for b in blocks[level, shift]}) for shift in used}
        shift = min(used, key=days.get)
        names, days = {"level": levels[level]["name"], "shift": shifts[shift]["name"]}, days[shift]
        for s in count:
            if needed[s] > days:
                yield reason("many_sessions", **names, subject=subjects[s]["name"], n=api.counted(count[s], "sessions"),
                             days=api.counted(days, "days"), most=api.counted(subjects[s]["max_per_day"], "sessions"))

        def least(some):
            """The days that these lines need at least."""
            each = Counter()
            for n in lines[level]:
                each[n["subject_id"]] += n["count"] * (n["id"] in some)
            return max(math.ceil(n / subjects[s]["max_per_day"]) for s, n in each.items())

        for r in strict[level]:
            if r.type == "not_same_day" and least(r.a) + least(r.b) > days:
                yield reason("two_subjects", **names, rule=r.text,
                             needed=api.counted(least(r.a) + least(r.b), "days"), days=api.counted(days, "days"))
        for name, some, rule in [(*side, r.text) for r in strict[level] if r.type == "not_next_day"
                                 for side in ((r.name_a, r.a), (r.name_b, r.b)) if side[1]]:
            if least(some) > (days + 1) // 2:
                yield reason("alternate_days", **names, subject=name, rule=rule,
                             most=api.counted((days + 1) // 2, "days"), needed=api.counted(least(some), "days", True))
        longest = {shift: max(b["end"] - b["start"] for b in blocks[level, shift]) for shift in used}
        shift = min(used, key=longest.get)
        for s, minutes in dict.fromkeys((n["subject_id"], n["minutes"]) for n in lines[level]):
            if minutes > longest[shift]:
                yield reason("long", level=names["level"], shift=shifts[shift]["name"], subject=subjects[s]["name"],
                             minutes=hours(minutes), time=hours(longest[shift]))


def _teachers(timed, teachers, shifts, subjects, kinds, links, strict, lines, blocks):
    step = math.gcd(*(t for some in blocks.values() for b in some for t in (b["start"], b["end"])),
                    *(n["minutes"] for some in lines.values() for n in some)) or 1
    study_days = {b["day_id"] for g in timed for b in blocks[g["level_id"], g["shift_id"]]}
    work = {t: [g for g in timed if links.get((g["id"], row["kind_id"])) == t] for t, row in teachers.items()}
    weekly = {}  # (level, kind) -> minutes of one group
    for g in timed:
        for k in kinds:
            weekly[g["level_id"], k] = sum(n["minutes"] * n["count"] for n in lines[g["level_id"]]
                                           if subjects[n["subject_id"]]["kind_id"] == k)
    minutes = {t: sum(weekly[g["level_id"], row["kind_id"]] for g in work[t]) for t, row in teachers.items()}

    for t, row in teachers.items():
        if len(work[t]) < 2:  # a group that does not fit alone is not the fault of the teacher
            continue
        free, wanted = kinds[row["kind_id"]]["free_day"] == "strict", row["free_day_id"]
        free = free and (wanted is None or wanted in study_days)
        wants, possible = Counter(), defaultdict(set)  # of one group: minutes, and (day, start, end) of its sessions
        for level, shift in {(g["level_id"], g["shift_id"]) for g in work[t]}:
            for n in lines[level]:
                subject = subjects[n["subject_id"]]
                if subject["kind_id"] != row["kind_id"]:
                    continue
                ends = [_beside(r, n, lines[level], subjects) for r in strict[level] if r.type == "place" and n["id"] in r.a]
                places = _places(blocks[level, shift], n["minutes"], ends, step)
                if places:
                    wants[level, shift] += n["minutes"] * n["count"]
                    possible[level, shift] |= places
        # All groups together may fit while those of one or two shifts do not: they want the same times.
        mine = [s for s in shifts if any(shift == s for _, shift in wants)]
        for only in (c for n in range(len(mine), 0, -1) for c in itertools.combinations(mine, n)):
            groups = [g for g in work[t] if g["shift_id"] in only]
            some = [(g["level_id"], g["shift_id"]) for g in groups]
            places = set().union(*(possible[key] for key in some))
            most = {day: _most([(start, end) for d, start, end in places if d == day]) for day in study_days}
            time = sum(most.values()) - (0 if not free else min(most.values()) if wanted is None else most[wanted])
            total = sum(wants[key] for key in some)
            if total > time and len(some) > 1:
                yield reason("too_much_free_day" if free else "too_much", [g["id"] for g in groups], teacher=row["name"], hours=hours(total),
                             time=hours(time), shifts="" if len(only) == len(mine) else IN_SHIFTS.format(
                                 shifts="، ".join(shifts[s]["name"] for s in only)))
                break

    for k, kind in kinds.items():
        staff = [t for t, row in teachers.items() if row["kind_id"] == k]
        if kind["homeroom"] or not staff:  # with one group each, hours only depend on the level
            continue
        a, b = max(staff, key=minutes.get), min(staff, key=minutes.get)
        # shortcut: "very different" is 1.5 times as much, and more than one group; a setting if he wants another limit
        if minutes[a] > 1.5 * minutes[b] and minutes[a] - minutes[b] > max(weekly[g["level_id"], k] for g in work[a]):
            yield reason("uneven", [g["id"] for g in work[a]], kind=kind["name"], a=teachers[a]["name"], most=hours(minutes[a]),
                         b=teachers[b]["name"], least=hours(minutes[b]))


def _beside(rule, line, lines, subjects):
    """How many minutes can stand between a session of this line and each end of the period, if a rule of the type
    place is strict: the sums of the sessions that may stand there too. No end: an empty set."""
    found = []
    for end, others in (("first", rule.first), ("last", rule.last)):
        sums = {0} if rule.choice in (end, "either") else set()
        lengths = defaultdict(set)
        for n in lines:
            if n["id"] in others:
                lengths[n["subject_id"]].add(n["minutes"])
        for s, some in lengths.items():
            for _ in range(subjects[s]["max_per_day"] - (s == line["subject_id"])):
                sums |= {t + minutes for t in sums for minutes in some}
        found.append(sums)
    return found


def _places(blocks, minutes, ends, step):
    """Where one session can be: {(day, start, end)}. ends: what _beside() says, for each rule."""
    found = set()
    for b in blocks:
        same = [o for o in blocks if (o["day_id"], o["period"]) == (b["day_id"], b["period"])]
        before = sum(o["end"] - o["start"] for o in same if o["start"] < b["start"])
        after = sum(o["end"] - o["start"] for o in same if o["start"] > b["start"])
        found |= {(b["day_id"], start, start + minutes) for start in range(b["start"], b["end"] - minutes + 1, step)
                  if all(before + start - b["start"] in first or after + b["end"] - start - minutes in last for first, last in ends)}
    return found


def _most(places):
    """The most minutes of sessions (start, end) that one teacher can give, one after the other."""
    best = {0: 0}  # end -> minutes
    for start, end in sorted(places, key=lambda p: p[1]):
        best[end] = max(max(best.values()), max(n for t, n in best.items() if t <= start) + end - start)
    return max(best.values())


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    with closing(db.connect()) as con:
        found = find(con)
    for r in found:
        print(f"{r.level} | {r.page} | {r.sentence}")
    return any(r.level == "stop" for r in found)


if __name__ == "__main__":
    sys.exit(main())
