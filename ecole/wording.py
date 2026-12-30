"""The Arabic sentence of each rule, made from its row in this one place. sprint/rules.md says what each type means.

The names of sets and subjects are his own: masculine or feminine, one thing or many. So a name stands alone between
its marks, and all that follows speaks about its sessions.
"""

# (type, choice): sentence. a, b: names; days: names of days.
SENTENCES = {
    ("together", ""): "«{b}»: قبل كل حصة حصة خاصة بها من «{a}» في نفس اليوم",
    ("next", ""): "«{b}»: كل حصة مباشرة بعد حصة من «{a}» في نفس الفترة",
    ("not_same_day", ""): "«{a}» و«{b}»: لا تجتمع حصصهما في نفس اليوم",
    ("not_next_day", ""): "التناوب بين «{a}» و«{b}»: لا تأتي حصص أي منهما في يومين متتاليين",
    ("part", "first"): "«{a}»: كل حصة في الفترة الأولى من اليوم",
    ("part", "second"): "«{a}»: كل حصة بعد الفترة الأولى من اليوم",
    ("place", "first"): "«{a}»: كل حصة في أول الفترة",
    ("place", "last"): "«{a}»: كل حصة في آخر الفترة",
    ("place", "either"): "«{a}»: كل حصة في أول الفترة أو آخرها",
    ("not_after", ""): "«{b}»: لا تأتي أي حصة بعد «{a}» في نفس الفترة",
    ("days", ""): "«{a}»: كل حصة في أحد هذه الأيام: {days}",
}
ALONE = "«{a}»: لا تأتي الحصص في يومين متتاليين"
ONE_DAY = "«{a}»: كل حصة يوم {days}"
NO_DAY = "«{a}»: كل حصة في الأيام المختارة، لكن لا يوجد أي يوم مختار"

# The rules of a type of teacher: a column of the table kinds.
OF_KIND = {
    "free_day": "يوم راحة في الأسبوع {kind}",
    "free_afternoon": "مساء فارغ في الأسبوع {kind}",
    "no_holes": "ساعات موزعة على الأيام وبلا وقت فارغ {kind}",
}
# The order in the week, and why one session is not in its place. other: another session, with its time.
ORDER = "«{subject}» في {level}: ترتيب الحصص في الأسبوع"
TWO_BOXES = " (الخانتان {first} و{last})"
BOXES = " (الخانات من {first} إلى {last})"
OUT_OF_ORDER = {
    "after": "حصة «{name}» تأتي بعد حصة «{other}» ({time}) في ترتيب الأسبوع",
    "before": "حصة «{name}» تأتي قبل حصة «{other}» ({time}) في ترتيب الأسبوع",
    "day": "حصة «{name}» تأتي في نفس يوم حصة «{other}» ({time})",
    "next": "حصة «{name}» تأتي مباشرة بعد حصة «{other}» ({time}) في نفس الفترة",
}
BUSY = "الأوقات التي يفضل الأساتذة ألا يعملوا فيها"


def sentence(type, choice, a, b=None, days=(), levels=()):
    """levels: names, when the rule is only for some."""
    text = SENTENCES[type, choice]
    if type == "not_next_day" and not b:
        text = ALONE
    elif type == "days" and len(days) < 2:
        text = ONE_DAY if days else NO_DAY
    return text.format(a=a, b=b, days="، ".join(days)) + (f" ({'، '.join(levels)})" if levels else "")


def of_rules(data):
    """{id: sentence} for the rows of the table rules. data: {table: rows}, with the tables below."""
    sets, subjects = ({row["id"]: row["name"] for row in data[table]} for table in ("sets", "subjects"))

    def named(table, links, column, rule):
        ids = {row[column] for row in data[links] if row["rule_id"] == rule["id"]}
        return [row["name"] for row in sorted(data[table], key=lambda row: (row["pos"], row["id"])) if row["id"] in ids]

    return {r["id"]: sentence(r["type"], r["choice"], *(sets.get(r[f"set_{side}"]) or subjects.get(r[f"subject_{side}"]) for side in "ab"),
                              named("days", "rule_days", "day_id", r), named("levels", "rule_levels", "level_id", r))
            for r in data["rules"]}


def of_school(con):
    """The same, from the database."""
    return of_rules({table: con.execute(f"SELECT * FROM {table}").fetchall()
                     for table in ("sets", "subjects", "rules", "rule_days", "rule_levels", "days", "levels")})


def of_orders(con):
    """The orders in the week: id, level_id, subject_id, mode, sentence, boxes: for each {line: how many of its sessions},
    arrows: from each box to the next, so one less. One without boxes says nothing and is not here."""
    boxes = {}
    for b in con.execute("""SELECT b.order_id, b.number, b.arrow, c.line_id, c.count FROM boxes b
                            LEFT JOIN cards c ON c.box_id = b.id ORDER BY b.order_id, b.number, c.line_id"""):
        _, lines = boxes.setdefault(b["order_id"], {}).setdefault(b["number"], (b["arrow"], {}))
        if b["line_id"] is not None:
            lines[b["line_id"]] = b["count"]
    return [{"id": o["id"], "level_id": o["level_id"], "subject_id": o["subject_id"], "mode": o["mode"],
             "sentence": ORDER.format(subject=o["subject"], level=o["level"]),
             "boxes": tuple(lines for _, lines in boxes[o["id"]].values()),
             "arrows": tuple(arrow for arrow, _ in boxes[o["id"]].values())[:-1]}
            for o in con.execute("""SELECT o.*, s.name AS subject, l.name AS level FROM orders o JOIN subjects s ON s.id = o.subject_id
                                    JOIN levels l ON l.id = o.level_id ORDER BY l.pos, l.id, o.subject_id""") if o["id"] in boxes]


def order(subject, level, first, last):
    """An order in the week, with the numbers of the boxes that do not fit."""
    return ORDER.format(subject=subject, level=level) + (TWO_BOXES if last == first + 1 else BOXES).format(first=first, last=last)


def of_kind(field, name):
    return OF_KIND[field].format(kind=of_name(name))


def of_name(name):
    """The name after "of": السنة الأولى أ gives للسنة الأولى أ."""
    return "لل" + name[2:] if name.startswith("ال") else "ل" + name
