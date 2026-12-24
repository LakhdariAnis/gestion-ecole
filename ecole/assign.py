"""Gives every group a room and its teachers. What the director fixed stays. Run: uv run python -m ecole.assign

The web server uses this too, so nothing heavy is imported here.
"""
import argparse
import itertools
import math
import sys
import time
from collections import Counter, defaultdict
from contextlib import closing

from ecole import api, db

NOT_ENOUGH = "الحجرات لا تكفي، العدد الناقص: {n}. "
CHANGE = "غيّر {changes}."
CHANGE_ONE = "{n} من {old} إلى {new}"
ADD_ROOMS = "أضف حجرات."
ADD_OR_FREE = "أضف حجرات، أو غيّر الحجرات التي ثبّتها."
NO_TIME = "لم نجد في الوقت المحدد حجرة لكل فوج. أضف حجرات، أو غيّر دوام بعض الأفواج، ثم حاول من جديد."


def assign(con, save=False, seconds=2):
    """Propose rooms and teachers for all groups, and save them only if asked. The search for rooms takes
    at most the given seconds. Returns what the pages show:

    groups: id, title, room_id (None: no room left)
    links: group_id, kind_id, teacher_id, fixed
    rooms: total, used, missing, exact (False: time was up, so fewer may be missing), message (empty: all fits),
           changes (group_id, title, shift_id: with these shifts all fits; None: no such changes found),
           use (id, name, groups, clash: the director fixed groups there at the same time)
    teachers: id, name, kind_id, minutes, groups
    missing: kind_id, name, groups that have no teacher of this type
    """
    with con:
        con.execute("BEGIN IMMEDIATE" if save else "BEGIN")
        groups = _rows(con, """SELECT g.*, l.name || ' ' || g.name AS title FROM groups g
                               JOIN levels l ON l.id = g.level_id ORDER BY l.pos, g.id""")
        rooms, placed = _rooms(con, groups, time.monotonic() + seconds)
        links, teachers, missing = _teachers(con, groups)
        if save:
            con.executemany("UPDATE groups SET room_id = ?, room_fixed = 0 WHERE id = ?",
                            [(placed[g["id"]], g["id"]) for g in groups if not _fixed(g)])
            con.execute("DELETE FROM links WHERE NOT fixed")
            con.executemany("INSERT INTO links (group_id, kind_id, teacher_id) VALUES (?, ?, ?)",
                            [(k["group_id"], k["kind_id"], k["teacher_id"]) for k in links if not k["fixed"]])
    return {"groups": [{"id": g["id"], "title": g["title"], "room_id": placed[g["id"]]} for g in groups],
            "links": links, "rooms": rooms, "teachers": teachers, "missing": missing}


def _rows(con, sql):
    return [dict(row) for row in con.execute(sql)]


def _fixed(group):
    return group["room_fixed"] and group["room_id"] is not None


# Rooms

def _rooms(con, groups, until):
    rooms = _rows(con, "SELECT * FROM rooms ORDER BY id")
    place = {room["id"]: i for i, room in enumerate(rooms)}
    shifts = {s["id"]: s["name"] for s in con.execute("SELECT * FROM shifts")}

    # The week of a level in a shift, as a number with one bit per minute.
    weeks = {(g["level_id"], shift): 0 for g in groups for shift in shifts}
    for b in con.execute("SELECT b.* FROM blocks b JOIN days d ON d.id = b.day_id WHERE d.active"):
        if (b["level_id"], b["shift_id"]) in weeks:
            weeks[b["level_id"], b["shift_id"]] |= ((1 << b["end"] - b["start"]) - 1) << b["day_id"] * 1440 + b["start"]
    # Many weeks are equal: each different one gets a number, and clash[a] has bit b if a and b overlap.
    different = list(dict.fromkeys(weeks.values()))
    clash = [sum(1 << j for j, other in enumerate(different) if week & other) for week in different]
    week_of = {key: different.index(week) for key, week in weeks.items()}

    times = {g["id"]: week_of[g["level_id"], g["shift_id"]] for g in groups}
    fixed = {g["id"]: place[g["room_id"]] for g in groups if _fixed(g)}
    found, count, exact = _fewest(times, clash, fixed, len(rooms), until)
    missing = count - len(rooms)

    def overlap(a, b):
        return clash[times[a]] >> times[b] & 1

    # Every group that can keep its room keeps it. In one room, first those that disturb the fewest others.
    now = {g["id"]: place[g["room_id"]] for g in groups if g["room_id"] is not None}
    pinned = dict(fixed)
    try:
        for g in sorted(now.keys() - fixed.keys(), key=lambda g: (
                sum(overlap(g, o) for o in now if o != g and now[o] == now[g]), list(times).index(g))):
            if not any(overlap(g, o) for o in pinned if pinned[o] == now[g]):
                kept = _pack(times, clash, {**pinned, g: now[g]}, count, until)
                if kept:
                    found, pinned[g] = kept, now[g]
    except TimeoutError:
        pass

    # The other rooms are all the same: in the order of the groups, or if some are missing, the fullest first.
    inside = defaultdict(list)
    for g in times:
        inside[found[g]].append(g)
    taken = set(pinned.values())
    loose = sorted((inside[i] for i in inside.keys() - taken),
                   key=lambda some: (-len(some) if missing else 0, list(times).index(some[0])))
    for i, some in zip((i for i in range(count) if i not in taken), loose):
        found.update(dict.fromkeys(some, i))
    placed = {g: rooms[i]["id"] if i < len(rooms) else None for g, i in found.items()}

    changes, message = [], ""
    if missing:
        changes = _changes(groups, times, week_of, different, clash, fixed, len(rooms), count, until)
        message = _message(missing, exact, groups, changes, shifts)
    use = []
    for room in rooms:
        some = [g for g in times if placed[g] == room["id"]]
        use.append({"id": room["id"], "name": room["name"], "groups": some,
                    "clash": any(overlap(a, b) for a, b in itertools.combinations(some, 2))})
    return {"total": len(rooms), "used": sum(bool(u["groups"]) for u in use), "missing": missing, "exact": exact,
            "message": message, "changes": changes, "use": use}, placed


def _fewest(times, clash, pinned, total, until):
    """All groups in as few rooms as possible, but not fewer than there are: (places, rooms, whether it is proved)."""
    # With a room for everyone the search never goes back, so this is quick and always finds a way.
    found = _pack(times, clash, pinned, total + len(times), math.inf)
    count = max(total, *(i + 1 for i in found.values())) if found else total
    try:
        while count > total and (better := _pack(times, clash, pinned, count - 1, until)):
            found, count = better, count - 1
    except TimeoutError:
        return found, count, False
    return found, count, True


def _pack(times, clash, pinned, count, until):
    """Put all groups in rooms 0 to count - 1, by trying everything. None: impossible.

    A room is the set of weeks that do not fit in it any more. Rooms that refuse the same of the
    remaining weeks are the same, so only one of them is tried."""
    rooms = [0] * count
    for g, i in pinned.items():
        rooms[i] |= clash[times[g]]
    size = Counter(times.values())
    weight = {t: sum(n for other, n in size.items() if clash[t] >> other & 1) for t in size}
    todo = sorted((g for g in times if g not in pinned), key=lambda g: (-weight[times[g]], times[g]))
    rest = [Counter(times[g] for g in todo[i:] if clash[times[g]]) for i in range(len(todo))]
    care = [sum(1 << t for t in left) for left in rest]
    found, failed = dict(pinned), set()

    def put(i):
        if i == len(todo):
            return True
        if time.monotonic() > until:
            raise TimeoutError
        state = [room & care[i] for room in rooms]
        key = i, tuple(sorted(state))
        if key in failed:
            return False
        week = times[todo[i]]
        if all(sum(not room >> t & 1 for room in state) >= n for t, n in rest[i].items()):
            tried = set()
            for r in sorted(range(count), key=lambda r: -state[r].bit_count()):  # the fullest first
                if rooms[r] >> week & 1 or state[r] in tried:
                    continue
                tried.add(state[r])
                before, rooms[r] = rooms[r], rooms[r] | clash[week]
                if put(i + 1):
                    found[todo[i]] = r
                    return True
                rooms[r] = before
        failed.add(key)
        return False

    return found if put(0) else None


def _changes(groups, times, week_of, different, clash, fixed, total, count, until):
    """Other shifts for a few groups, so that all rooms are enough. None: nothing found.

    shortcut: saves one room at a time with 1 or 2 changes, so it may name a group too many;
    search all sets of changes if that ever matters."""
    times, changes = dict(times), []
    shifts = dict.fromkeys(shift for _, shift in week_of)
    try:
        while count > total:
            moves, alike = [], Counter()
            changed = {c["group_id"] for c in changes}
            for g in sorted(groups, key=lambda g: g["id"] in fixed):
                for shift in shifts:
                    new = week_of[g["level_id"], shift]
                    key = times[g["id"]], new, fixed.get(g["id"])
                    # A pair needs at most two groups that are alike.
                    if g["id"] not in changed and different[new] and new != times[g["id"]] and alike[key] < 2:
                        alike[key] += 1
                        moves.append((g, shift, new))
            for some in itertools.chain(itertools.combinations(moves, 1), itertools.combinations(moves, 2)):
                after = times | {g["id"]: new for g, _, new in some}
                if len({g["id"] for g, *_ in some}) == len(some) and _pack(after, clash, fixed, count - 1, until):
                    break
            else:
                return None
            changes += [{"group_id": g["id"], "title": g["title"], "shift_id": shift} for g, shift, _ in some]
            times, count = after, count - 1
    except TimeoutError:
        return None
    return changes


def _message(missing, exact, groups, changes, shifts):
    if not exact:
        return NO_TIME
    few = NOT_ENOUGH.format(n=api.counted(missing, "rooms"))
    if not changes:
        return few + (ADD_OR_FREE if any(map(_fixed, groups)) else ADD_ROOMS)
    old = {g["id"]: shifts[g["shift_id"]] for g in groups}
    names = Counter()
    for c in changes:
        pair = old[c["group_id"]], shifts[c["shift_id"]]
        short = tuple(name.split(":")[0].strip() for name in pair)  # what several shifts have in common
        names[pair if short[0] == short[1] else short] += 1
    return few + CHANGE.format(changes="، و".join(
        CHANGE_ONE.format(n=api.counted(n, "groups", True), old=a, new=b) for (a, b), n in names.items()))


# Teachers

def _teachers(con, groups):
    kinds = _rows(con, "SELECT * FROM kinds ORDER BY id")
    teachers = _rows(con, "SELECT id, name, kind_id FROM teachers ORDER BY id")
    links = {(k["group_id"], k["kind_id"]): k for k in _rows(con, "SELECT * FROM links")}
    hours = {(r["level_id"], r["kind_id"]): r["minutes"] for r in con.execute("""
        SELECT n.level_id, s.kind_id, sum(n.minutes * n.count) AS minutes
        FROM lines n JOIN subjects s ON s.id = n.subject_id
        JOIN levels l ON l.id = n.level_id WHERE l.has_timetable GROUP BY 1, 2""")}
    minutes = {(g["id"], k["id"]): hours.get((g["level_id"], k["id"]), 0) for g in groups for k in kinds}
    homeroom = [k["id"] for k in kinds if k["homeroom"]]

    chosen, missing = {key: k["teacher_id"] for key, k in links.items() if k["fixed"]}, []
    for kind in kinds:
        k = kind["id"]
        staff = [t["id"] for t in teachers if t["kind_id"] == k]
        now = {g["id"]: links[g["id"], k]["teacher_id"] for g in groups if (g["id"], k) in links}
        keep = {g["id"]: chosen[g["id"], k] for g in groups if (g["id"], k) in chosen}
        if kind["homeroom"]:
            # A group without any hours, like preschool, needs one homeroom teacher of any type.
            need = [g["id"] for g in groups if minutes[g["id"], k] or g["id"] in now
                    or k == homeroom[0] and not any(minutes[g["id"], h] or (g["id"], h) in links for h in homeroom)]
            given = _one_each(need, staff, now, keep)
        else:
            need = [g["id"] for g in groups if minutes[g["id"], k]]
            level = {g["id"]: g["level_id"] for g in groups}
            given = _fair(need, staff, now, keep, {g: minutes[g, k] for g in level}, level)
        chosen |= {(g, k): t for g, t in given.items()}
        without = [g for g in need if g not in given]
        if without:
            missing.append({"kind_id": k, "name": kind["name"], "groups": without})

    for t in teachers:
        t["groups"] = [g["id"] for g in groups if chosen.get((g["id"], t["kind_id"])) == t["id"]]
        t["minutes"] = sum(minutes[g, t["kind_id"]] for g in t["groups"])
    return [{"group_id": g, "kind_id": k, "teacher_id": t, "fixed": int(bool((g, k) in links and links[g, k]["fixed"]))}
            for (g, k), t in sorted(chosen.items())], teachers, missing


def _one_each(need, staff, now, keep):
    """A teacher has one group. A group keeps its teacher, else it gets one who has none."""
    given = dict(keep)
    for g in need:
        if g not in given and g in now and now[g] not in given.values():
            given[g] = now[g]
    free = [t for t in staff if t not in given.values()]
    return given | dict(zip((g for g in need if g not in given), free))


def _fair(need, staff, now, keep, minutes, level):
    """Hours as similar as possible, then few levels per teacher, then few changes."""
    todo = [g for g in need if g not in keep]
    if not staff:
        return dict(keep)

    def cost(teacher, some):
        return (sum(minutes[g] for g in some) ** 2, len({level[g] for g in some if minutes[g]}),
                sum(now.get(g, teacher) != teacher for g in some))

    def total(*costs):
        return tuple(map(sum, zip(*costs)))

    def improve(of):
        """Two teachers exchange up to two groups each, as long as that helps."""
        costs = {t: cost(t, of[t]) for t in staff}
        again = True
        while again:
            again = False
            for a, b in itertools.combinations(staff, 2):
                before = total(costs[a], costs[b])
                offers = []
                for t in (a, b):
                    alike = {}  # groups with the same level and the same teacher now are the same
                    for n in range(3):
                        for some in itertools.combinations([g for g in of[t] if g not in keep], n):
                            alike.setdefault(tuple(sorted((level[g], now.get(g, 0)) for g in some)), some)
                    offers.append(alike.values())
                best = before
                for gives, takes in itertools.product(*offers):
                    new_a = [g for g in of[a] if g not in gives] + list(takes)
                    new_b = [g for g in of[b] if g not in takes] + list(gives)
                    after = total(cost(a, new_a), cost(b, new_b))
                    if after < best:
                        best, new = after, (new_a, new_b)
                if best < before:
                    of[a], of[b] = new
                    costs[a], costs[b] = cost(a, of[a]), cost(b, of[b])
                    again = True
        return total(*costs.values()), of

    ways = []
    for start in ({}, now):  # from nothing, and from the teachers of today
        of = {t: [g for g in keep if keep[g] == t] for t in staff}
        for g in sorted(todo, key=lambda g: -minutes[g]):
            t = start.get(g) or min(staff, key=lambda t: (sum(minutes[o] for o in of[t]),
                                                          level[g] not in {level[o] for o in of[t]}, now.get(g) != t))
            of[t].append(g)
        ways.append(improve(of))
    of = min(ways, key=lambda way: way[0])[1]
    return keep | {g: t for t in staff for g in of[t]}


def main():
    parser = argparse.ArgumentParser(prog="python -m ecole.assign", description="Give rooms and teachers to all groups.")
    parser.add_argument("--preview", action="store_true", help="show the proposal, save nothing")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    with closing(db.connect()) as con:
        found = assign(con, save=not args.preview)
    title = {g["id"]: g["title"] for g in found["groups"]}

    def names(some):
        return "، ".join(title[g] for g in some)

    rooms = found["rooms"]
    for room in rooms["use"]:
        print(f"{room['name']}: {names(room['groups'])}{' (!)' if room['clash'] else ''}")
    for t in found["teachers"]:
        print(f"{t['name']} | {t['minutes'] // 60}:{t['minutes'] % 60:02} | {names(t['groups'])}")
    for kind in found["missing"]:
        print(f"missing | {kind['name']} | {names(kind['groups'])}")
    print(f"rooms used: {rooms['used']} / {rooms['total']}")
    if rooms["message"]:
        print(rooms["message"], names(c["group_id"] for c in rooms["changes"] or ()))
    return bool(found["missing"] or rooms["missing"])


if __name__ == "__main__":
    sys.exit(main())
