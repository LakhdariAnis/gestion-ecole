-- Schema version 19. Times are minutes from midnight. A mode is 'strict', 'preferred' or 'off'.
-- A foreign key without ON DELETE refuses to delete a row that is in use.

-- The texts of the printed sheets, and search_minutes: so many without a better timetable end the search.
CREATE TABLE school (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
) STRICT;

CREATE TABLE days (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE CHECK (trim(name) <> ''),
    pos INTEGER NOT NULL,
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1))
) STRICT;

-- Teacher types. homeroom: one group per teacher, who teaches all that has no other type.
-- free_day: one study day of the week without sessions. free_afternoon: one afternoon.
-- no_holes: the hours are spread over the days, and the sessions of a day follow each other, with a pause at noon.
-- Never strict: the school has breaks.
-- words: other names of the type in an Excel file, with ، between them.
CREATE TABLE kinds (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE CHECK (trim(name) <> ''),
    homeroom INTEGER NOT NULL DEFAULT 0 CHECK (homeroom IN (0, 1)),
    free_day TEXT NOT NULL DEFAULT 'off' CHECK (free_day IN ('strict', 'preferred', 'off')),
    free_afternoon TEXT NOT NULL DEFAULT 'off' CHECK (free_afternoon IN ('strict', 'preferred', 'off')),
    no_holes TEXT NOT NULL DEFAULT 'off' CHECK (no_holes IN ('preferred', 'off')),
    words TEXT NOT NULL DEFAULT ''
) STRICT;

-- short: empty means: use the name.
-- max_per_day: most sessions of the subject on one day of a group, whatever their labels.
CREATE TABLE subjects (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE CHECK (trim(name) <> ''),
    short TEXT NOT NULL,
    color TEXT NOT NULL CHECK (color GLOB '#[0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f]'),
    kind_id INTEGER NOT NULL REFERENCES kinds (id),
    max_per_day INTEGER NOT NULL DEFAULT 1 CHECK (max_per_day > 0)
) STRICT;

CREATE TABLE levels (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE CHECK (trim(name) <> ''),
    pos INTEGER NOT NULL,
    has_timetable INTEGER NOT NULL DEFAULT 1 CHECK (has_timetable IN (0, 1))
) STRICT;

-- The weekly sessions of a level. An empty label means: show the name of the subject.
-- level_id empty: he removed the line, but the saved timetable still has sessions of it. Gone with the next timetable.
CREATE TABLE lines (
    id INTEGER PRIMARY KEY,
    level_id INTEGER REFERENCES levels (id) ON DELETE CASCADE,
    subject_id INTEGER NOT NULL REFERENCES subjects (id),
    label TEXT NOT NULL DEFAULT '',
    minutes INTEGER NOT NULL CHECK (minutes > 0),
    count INTEGER NOT NULL CHECK (count > 0)
) STRICT;

CREATE TABLE shifts (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE CHECK (trim(name) <> ''),
    pos INTEGER NOT NULL
) STRICT;

-- Study time without a break. period numbers the periods of one day from 1;
-- the gap between two blocks of one period is a break.
CREATE TABLE blocks (
    id INTEGER PRIMARY KEY,
    level_id INTEGER NOT NULL REFERENCES levels (id) ON DELETE CASCADE,
    shift_id INTEGER NOT NULL REFERENCES shifts (id) ON DELETE CASCADE,
    day_id INTEGER NOT NULL REFERENCES days (id),
    period INTEGER NOT NULL CHECK (period > 0),
    start INTEGER NOT NULL CHECK (start >= 0),
    end INTEGER NOT NULL CHECK (end <= 1440),
    CHECK (start < end)
) STRICT;

CREATE TRIGGER blocks_insert BEFORE INSERT ON blocks
WHEN EXISTS (
    SELECT 1 FROM blocks b
    WHERE b.level_id = NEW.level_id AND b.shift_id = NEW.shift_id AND b.day_id = NEW.day_id
      AND b.start < NEW.end AND NEW.start < b.end
)
BEGIN
    SELECT RAISE(ABORT, 'blocks overlap');
END;

CREATE TRIGGER blocks_update BEFORE UPDATE ON blocks
WHEN EXISTS (
    SELECT 1 FROM blocks b
    WHERE b.level_id = NEW.level_id AND b.shift_id = NEW.shift_id AND b.day_id = NEW.day_id
      AND b.start < NEW.end AND NEW.start < b.end AND b.id <> OLD.id
)
BEGIN
    SELECT RAISE(ABORT, 'blocks overlap');
END;

CREATE TABLE rooms (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE CHECK (trim(name) <> '')
) STRICT;

-- room_fixed: the director chose the room, the program does not change it.
CREATE TABLE groups (
    id INTEGER PRIMARY KEY,
    level_id INTEGER NOT NULL REFERENCES levels (id),
    name TEXT NOT NULL CHECK (trim(name) <> ''),
    shift_id INTEGER NOT NULL REFERENCES shifts (id),
    room_id INTEGER REFERENCES rooms (id),
    room_fixed INTEGER NOT NULL DEFAULT 0 CHECK (room_fixed IN (0, 1)),
    UNIQUE (level_id, name)
) STRICT;

-- free_day_id empty: the solver picks the day.
CREATE TABLE teachers (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL CHECK (trim(name) <> ''),
    kind_id INTEGER NOT NULL REFERENCES kinds (id),
    free_day_id INTEGER REFERENCES days (id),
    UNIQUE (id, kind_id)
) STRICT;

-- Times when a teacher cannot work ('strict'), or rather not ('preferred').
CREATE TABLE busy (
    id INTEGER PRIMARY KEY,
    teacher_id INTEGER NOT NULL REFERENCES teachers (id) ON DELETE CASCADE,
    day_id INTEGER NOT NULL REFERENCES days (id) ON DELETE CASCADE,
    start INTEGER NOT NULL CHECK (start >= 0),
    end INTEGER NOT NULL CHECK (end <= 1440),
    mode TEXT NOT NULL DEFAULT 'strict' CHECK (mode IN ('strict', 'preferred')),
    UNIQUE (teacher_id, day_id, start, end),
    CHECK (start < end)
) STRICT;

-- The teacher of a group for one type. No row: nobody yet.
-- fixed: the director chose the teacher, the program does not change it.
CREATE TABLE links (
    group_id INTEGER NOT NULL REFERENCES groups (id) ON DELETE CASCADE,
    kind_id INTEGER NOT NULL REFERENCES kinds (id),
    teacher_id INTEGER NOT NULL,
    fixed INTEGER NOT NULL DEFAULT 0 CHECK (fixed IN (0, 1)),
    PRIMARY KEY (group_id, kind_id),
    FOREIGN KEY (teacher_id, kind_id) REFERENCES teachers (id, kind_id)
) STRICT;

-- The timetable.
CREATE TABLE sessions (
    id INTEGER PRIMARY KEY,
    group_id INTEGER NOT NULL REFERENCES groups (id) ON DELETE CASCADE,
    line_id INTEGER NOT NULL REFERENCES lines (id),
    day_id INTEGER NOT NULL REFERENCES days (id),
    start INTEGER NOT NULL CHECK (start >= 0),
    minutes INTEGER NOT NULL CHECK (minutes > 0),
    locked INTEGER NOT NULL DEFAULT 0 CHECK (locked IN (0, 1)),
    CHECK (start + minutes <= 1440)
) STRICT;

-- The last changes by hand, so that he can go back. before is JSON. A move: where the sessions were, [[session, day, start]].
-- An exchange of teachers: {links: [[group, kind, old teacher, fixed, new teacher]], wrong: what the checker said before,
-- tables: the rows of lines and sessions, only after a repair}.
CREATE TABLE moves (
    id INTEGER PRIMARY KEY,
    before TEXT NOT NULL
) STRICT;

-- Going back is only possible in the same timetable.
CREATE TRIGGER sessions_delete AFTER DELETE ON sessions
BEGIN
    DELETE FROM moves;
END;

-- The timetables that he saved under a name: the sessions with their locks, and the teacher of each group and type
-- (teacher empty: nobody). What is deleted from the school later leaves an empty id here, so that a new row with the
-- same id is never taken for it. The texts say what it was.
-- sheets: what its sheets showed, see ecole/compare.py. Last and on this line, as the upgrade to version 11 writes it.
CREATE TABLE saved (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE CHECK (trim(name) <> ''),
    date TEXT NOT NULL
, sheets TEXT) STRICT;

CREATE TABLE saved_sessions (
    saved_id INTEGER NOT NULL REFERENCES saved (id) ON DELETE CASCADE,
    group_id INTEGER REFERENCES groups (id) ON DELETE SET NULL,
    line_id INTEGER REFERENCES lines (id) ON DELETE SET NULL,
    day_id INTEGER REFERENCES days (id) ON DELETE SET NULL,
    start INTEGER NOT NULL,
    minutes INTEGER NOT NULL,
    locked INTEGER NOT NULL,
    group_title TEXT NOT NULL,
    subject TEXT NOT NULL
) STRICT;

CREATE TABLE saved_links (
    saved_id INTEGER NOT NULL REFERENCES saved (id) ON DELETE CASCADE,
    group_id INTEGER REFERENCES groups (id) ON DELETE SET NULL,
    kind_id INTEGER REFERENCES kinds (id) ON DELETE SET NULL,
    teacher_id INTEGER REFERENCES teachers (id) ON DELETE SET NULL,
    fixed INTEGER NOT NULL,
    group_title TEXT NOT NULL,
    teacher TEXT NOT NULL
) STRICT;

-- Sets of sessions and the rules about them: sprint/rules.md says what each type means.
CREATE TABLE sets (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE CHECK (trim(name) <> '')
) STRICT;

-- A member is a whole subject, also with the lines it gets later, or one line. A line that leaves its level leaves its sets.
CREATE TABLE members (
    id INTEGER PRIMARY KEY,
    set_id INTEGER NOT NULL REFERENCES sets (id) ON DELETE CASCADE,
    subject_id INTEGER REFERENCES subjects (id) ON DELETE CASCADE,
    line_id INTEGER REFERENCES lines (id) ON DELETE CASCADE,
    UNIQUE (set_id, subject_id),
    UNIQUE (set_id, line_id),
    CHECK ((subject_id IS NULL) <> (line_id IS NULL))
) STRICT;

-- A and B: a set, or a subject alone.
-- choice: the part of the day ('part') or the place in the period ('place').
-- all_levels 0: only for the levels in rule_levels; none there (he removed them): the rule does nothing.
CREATE TABLE rules (
    id INTEGER PRIMARY KEY,
    type TEXT NOT NULL CHECK (type IN ('together', 'next', 'not_same_day', 'not_next_day', 'part', 'place', 'not_after', 'days')),
    mode TEXT NOT NULL CHECK (mode IN ('strict', 'preferred', 'off')),
    set_a INTEGER REFERENCES sets (id) ON DELETE CASCADE,
    subject_a INTEGER REFERENCES subjects (id) ON DELETE CASCADE,
    set_b INTEGER REFERENCES sets (id) ON DELETE CASCADE,
    subject_b INTEGER REFERENCES subjects (id) ON DELETE CASCADE,
    choice TEXT NOT NULL DEFAULT '',
    all_levels INTEGER NOT NULL DEFAULT 1 CHECK (all_levels IN (0, 1)),
    CHECK ((set_a IS NULL) <> (subject_a IS NULL)),
    CHECK (CASE WHEN type IN ('together', 'next', 'not_same_day', 'not_after') THEN (set_b IS NULL) <> (subject_b IS NULL)
                WHEN type = 'not_next_day' THEN set_b IS NULL OR subject_b IS NULL
                ELSE set_b IS NULL AND subject_b IS NULL END),
    CHECK (CASE type WHEN 'part' THEN choice IN ('first', 'second')
                     WHEN 'place' THEN choice IN ('first', 'last', 'either') ELSE choice = '' END),
    CHECK (set_a <> set_b),
    CHECK (subject_a <> subject_b)
) STRICT;

CREATE TABLE rule_levels (
    rule_id INTEGER NOT NULL REFERENCES rules (id) ON DELETE CASCADE,
    level_id INTEGER NOT NULL REFERENCES levels (id) ON DELETE CASCADE,
    PRIMARY KEY (rule_id, level_id)
) STRICT;

-- The days of a rule of the type 'days'.
CREATE TABLE rule_days (
    rule_id INTEGER NOT NULL REFERENCES rules (id) ON DELETE CASCADE,
    day_id INTEGER NOT NULL REFERENCES days (id),
    PRIMARY KEY (rule_id, day_id)
) STRICT;

CREATE TRIGGER rule_levels_insert BEFORE INSERT ON rule_levels
WHEN (SELECT all_levels FROM rules WHERE id = NEW.rule_id)
BEGIN
    SELECT RAISE(ABORT, 'the rule is for all levels');
END;

CREATE TRIGGER rule_days_insert BEFORE INSERT ON rule_days
WHEN (SELECT type FROM rules WHERE id = NEW.rule_id) <> 'days'
BEGIN
    SELECT RAISE(ABORT, 'a rule of this type has no days');
END;

CREATE TRIGGER rules_update BEFORE UPDATE ON rules
WHEN NEW.all_levels AND EXISTS (SELECT 1 FROM rule_levels WHERE rule_id = OLD.id)
  OR NEW.type <> 'days' AND EXISTS (SELECT 1 FROM rule_days WHERE rule_id = OLD.id)
BEGIN
    SELECT RAISE(ABORT, 'the rule still has levels or days');
END;

-- The order in the week of one subject in one level: "Order in the week" in sprint/rules.md.
CREATE TABLE orders (
    id INTEGER PRIMARY KEY,
    level_id INTEGER NOT NULL REFERENCES levels (id) ON DELETE CASCADE,
    subject_id INTEGER NOT NULL REFERENCES subjects (id) ON DELETE CASCADE,
    mode TEXT NOT NULL CHECK (mode IN ('strict', 'preferred', 'off')),
    UNIQUE (level_id, subject_id)
) STRICT;

-- arrow: to the next box: any time later, the same day, or directly after. The one of the last box says nothing.
CREATE TABLE boxes (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders (id) ON DELETE CASCADE,
    number INTEGER NOT NULL,
    arrow TEXT NOT NULL DEFAULT 'any' CHECK (arrow IN ('any', 'day', 'next')),
    UNIQUE (order_id, number)
) STRICT;

-- How many sessions of a line are in a box. The others of the line are free.
CREATE TABLE cards (
    box_id INTEGER NOT NULL REFERENCES boxes (id) ON DELETE CASCADE,
    line_id INTEGER NOT NULL REFERENCES lines (id) ON DELETE CASCADE,
    count INTEGER NOT NULL CHECK (count > 0),
    PRIMARY KEY (box_id, line_id)
) STRICT;

CREATE TRIGGER cards_insert BEFORE INSERT ON cards
WHEN NOT EXISTS (
    SELECT 1 FROM lines n JOIN orders o USING (level_id, subject_id) JOIN boxes b ON b.order_id = o.id
    WHERE n.id = NEW.line_id AND b.id = NEW.box_id
      AND NEW.count + (SELECT coalesce(sum(count), 0) FROM cards WHERE line_id = n.id) <= n.count
)
BEGIN
    SELECT RAISE(ABORT, 'more cards than sessions');
END;

CREATE TRIGGER cards_update BEFORE UPDATE ON cards
WHEN NEW.box_id <> OLD.box_id OR NEW.line_id <> OLD.line_id
  OR NEW.count - OLD.count + (SELECT sum(count) FROM cards WHERE line_id = OLD.line_id) > (SELECT count FROM lines WHERE id = OLD.line_id)
BEGIN
    SELECT RAISE(ABORT, 'more cards than sessions');
END;

-- What the order loses when the lines change. Less sessions of a line: first the free ones go, then those of the last boxes.
CREATE TRIGGER lines_moved AFTER UPDATE OF level_id, subject_id ON lines
WHEN NEW.level_id IS NOT OLD.level_id OR NEW.subject_id <> OLD.subject_id
BEGIN
    DELETE FROM cards WHERE line_id = NEW.id;
END;

CREATE TRIGGER lines_fewer AFTER UPDATE OF count ON lines
WHEN NEW.count < OLD.count
BEGIN
    DELETE FROM cards WHERE line_id = NEW.id AND NEW.count <= (
        SELECT coalesce(sum(c.count), 0) FROM cards c JOIN boxes b ON b.id = c.box_id
        WHERE c.line_id = NEW.id AND b.number < (SELECT number FROM boxes WHERE id = cards.box_id));
    UPDATE cards SET count = count - ((SELECT sum(count) FROM cards WHERE line_id = NEW.id) - NEW.count)
    WHERE line_id = NEW.id AND NEW.count < (SELECT sum(count) FROM cards WHERE line_id = NEW.id)
      AND box_id = (SELECT b.id FROM boxes b JOIN cards c ON c.box_id = b.id WHERE c.line_id = NEW.id ORDER BY b.number DESC LIMIT 1);
END;

-- A box without cards goes, and an order without boxes.
CREATE TRIGGER cards_delete AFTER DELETE ON cards
WHEN NOT EXISTS (SELECT 1 FROM cards WHERE box_id = OLD.box_id)
BEGIN
    DELETE FROM boxes WHERE id = OLD.box_id;
END;

-- The numbers close up, in two steps because each number is there once. He never said more about the two neighbours.
CREATE TRIGGER boxes_delete AFTER DELETE ON boxes
BEGIN
    UPDATE boxes SET arrow = 'any' WHERE order_id = OLD.order_id AND number = OLD.number - 1;
    UPDATE boxes SET number = -number WHERE order_id = OLD.order_id AND number > OLD.number;
    UPDATE boxes SET number = -number - 1 WHERE order_id = OLD.order_id AND number < 0;
    DELETE FROM orders WHERE id = OLD.order_id AND NOT EXISTS (SELECT 1 FROM boxes WHERE order_id = OLD.order_id);
END;

-- What the director has looked at on the way to the timetable, see ecole/stages.py: the stages, and the levels of the stage hours.
CREATE TABLE looked (
    stage TEXT PRIMARY KEY
) STRICT;

CREATE TABLE ready_levels (
    level_id INTEGER PRIMARY KEY REFERENCES levels (id) ON DELETE CASCADE
) STRICT;
