import contextlib
import json
import os
import sqlite3
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple


DEFAULT_SHIFT_TYPES = [
    {"code": "day", "name": "白班", "color": "#52b748", "bg": "#52b748", "text": "#ffffff"},
    {"code": "night_major", "name": "大夜", "color": "#2f6fed", "bg": "#2f6fed", "text": "#ffffff"},
    {"code": "night_minor", "name": "小夜", "color": "#8b46e5", "bg": "#8b46e5", "text": "#ffffff"},
    {"code": "rest", "name": "休息", "color": "#1db5b5", "bg": "#1db5b5", "text": "#ffffff"},
]

DEFAULT_CYCLE_PATTERN = ["day", "day", "night_major", "night_minor", "rest", "rest"]
DEFAULT_CYCLE_START_DATE = "2027-01-03"

DEFAULT_SUBJECTS = [
    {"id": "chinese", "name": "语文", "color": "#ea580c", "bg": "#fff7ed", "border": "#fdba74"},
    {"id": "math", "name": "数学", "color": "#2563eb", "bg": "#eff6ff", "border": "#93c5fd"},
    {"id": "english", "name": "英语", "color": "#db2777", "bg": "#fdf2f8", "border": "#f9a8d4"},
]

DEFAULT_SETTINGS = {
    "cycle_start_date": DEFAULT_CYCLE_START_DATE,
    "cycle_pattern": DEFAULT_CYCLE_PATTERN,
    "shift_types": DEFAULT_SHIFT_TYPES,
    "default_duration_min": 150,
    "min_gap_min": 30,
    "day_start_time": "08:00",
    "day_end_time": "21:30",
    "update_proxy": "",
}


def parse_time_to_min(t: str) -> int:
    parts = t.strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"Invalid time format: {t}")
    h, m = int(parts[0]), int(parts[1])
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ValueError(f"Time out of range: {t}")
    return h * 60 + m


def format_min_to_time(minutes: int) -> str:
    h = minutes // 60
    m = minutes % 60
    return f"{h:02d}:{m:02d}"


def parse_date(d: str) -> date:
    return datetime.strptime(d, "%Y-%m-%d").date()


def date_to_sunday_weekday(d: date) -> int:
    """Return 0=Sunday, 1=Monday, ..., 6=Saturday."""
    return (d.weekday() + 1) % 7


def _describe_course_label(c: Dict[str, Any]) -> str:
    """Build a concise course identifier: 「科目 · 备注」(HH:MM-HH:MM)."""
    name = c.get("subject_name") or c.get("subject_id") or ""
    extra = (c.get("note") or "").strip() or (c.get("location") or "").strip()
    title = f"「{name} · {extra}」" if extra else f"「{name}」"
    time_part = f"{c.get('start_time', '')}-{c.get('end_time', '')}"
    return f"{title}({time_part})"


def parse_rule_weekdays(row: Any) -> List[int]:
    raw = ""
    try:
        raw = row["weekdays"] or ""
    except (KeyError, IndexError, TypeError):
        raw = ""
    if raw:
        vals = sorted(set(int(x) for x in str(raw).split(",") if x.strip().isdigit()))
        if vals:
            return vals
    return [int(row["weekday"])]


def format_weekdays_csv(weekdays: List[int]) -> str:
    return ",".join(str(w) for w in sorted(set(int(w) for w in weekdays)))


class ScheduleDB:
    def __init__(self, db_path: str):
        self.db_path = db_path
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        self._init_db()

    @contextlib.contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS subjects (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    color TEXT NOT NULL,
                    bg TEXT NOT NULL,
                    border TEXT NOT NULL,
                    sort_order INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS shift_overrides (
                    date TEXT PRIMARY KEY,
                    shift_code TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS weekly_rules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    subject_id TEXT NOT NULL,
                    weekday INTEGER NOT NULL CHECK (weekday BETWEEN 0 AND 6),
                    weekdays TEXT NOT NULL DEFAULT '',
                    start_time TEXT NOT NULL,
                    duration_min INTEGER NOT NULL DEFAULT 150,
                    effective_from TEXT,
                    effective_until TEXT,
                    location TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '',
                    active INTEGER NOT NULL DEFAULT 1,
                    FOREIGN KEY (subject_id) REFERENCES subjects(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS course_instances (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    date TEXT NOT NULL,
                    subject_id TEXT NOT NULL,
                    start_time TEXT NOT NULL,
                    duration_min INTEGER NOT NULL DEFAULT 150,
                    location TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '',
                    source_rule_id INTEGER,
                    source_date TEXT,
                    status TEXT NOT NULL DEFAULT 'scheduled' CHECK (status IN ('scheduled', 'cancelled')),
                    FOREIGN KEY (subject_id) REFERENCES subjects(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_instances_date ON course_instances(date);
                CREATE INDEX IF NOT EXISTS idx_instances_source ON course_instances(source_rule_id, source_date);
                """
            )
            # Migrate existing weekly_rules table if missing weekdays column
            cols = [r["name"] for r in conn.execute("PRAGMA table_info(weekly_rules)").fetchall()]
            if "weekdays" not in cols:
                conn.execute("ALTER TABLE weekly_rules ADD COLUMN weekdays TEXT NOT NULL DEFAULT ''")
            conn.execute("UPDATE weekly_rules SET weekdays = CAST(weekday AS TEXT) WHERE weekdays = '' OR weekdays IS NULL")

            # Auto-merge legacy split rules (same subject, time, duration, effective range, location, note, active)
            all_rules = conn.execute("SELECT * FROM weekly_rules ORDER BY id ASC").fetchall()
            groups: Dict[Tuple[Any, ...], List[Any]] = {}
            for r in all_rules:
                key = (
                    r["subject_id"],
                    r["start_time"],
                    r["duration_min"],
                    r["effective_from"] or "",
                    r["effective_until"] or "",
                    r["location"] or "",
                    r["note"] or "",
                    int(r["active"]),
                )
                groups.setdefault(key, []).append(r)
            for grp in groups.values():
                if len(grp) <= 1:
                    continue
                keep = grp[0]
                merged_wds: List[int] = []
                for r in grp:
                    merged_wds.extend(parse_rule_weekdays(r))
                merged_wds = sorted(set(merged_wds))
                conn.execute(
                    "UPDATE weekly_rules SET weekday = ?, weekdays = ? WHERE id = ?",
                    (merged_wds[0], format_weekdays_csv(merged_wds), keep["id"]),
                )
                dup_ids = [r["id"] for r in grp[1:]]
                for did in dup_ids:
                    conn.execute(
                        "UPDATE course_instances SET source_rule_id = ? WHERE source_rule_id = ?",
                        (keep["id"], did),
                    )
                    conn.execute("DELETE FROM weekly_rules WHERE id = ?", (did,))

            # Seed default settings if missing
            for k, v in DEFAULT_SETTINGS.items():
                conn.execute(
                    "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                    (k, json.dumps(v, ensure_ascii=False)),
                )
            # Seed default subjects if table is empty
            count = conn.execute("SELECT COUNT(*) FROM subjects").fetchone()[0]
            if count == 0:
                for idx, s in enumerate(DEFAULT_SUBJECTS):
                    conn.execute(
                        "INSERT INTO subjects (id, name, color, bg, border, sort_order) VALUES (?, ?, ?, ?, ?, ?)",
                        (s["id"], s["name"], s["color"], s["bg"], s["border"], idx),
                    )
            conn.commit()

    # -------------------- Settings & Subjects --------------------

    def get_settings(self) -> Dict[str, Any]:
        with self._connect() as conn:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
        result = dict(DEFAULT_SETTINGS)
        for r in rows:
            try:
                result[r["key"]] = json.loads(r["value"])
            except Exception:
                result[r["key"]] = r["value"]
        return result

    def update_settings(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        allowed = set(DEFAULT_SETTINGS.keys())
        with self._connect() as conn:
            for k, v in updates.items():
                if k not in allowed:
                    continue
                if k == "cycle_start_date":
                    parse_date(str(v))
                elif k == "cycle_pattern":
                    if not isinstance(v, list) or len(v) == 0:
                        raise ValueError("轮班周期至少需要 1 天")
                elif k == "default_duration_min":
                    v = int(v)
                    if not (15 <= v <= 720):
                        raise ValueError("默认课时需在 15 到 720 分钟之间")
                elif k == "min_gap_min":
                    v = int(v)
                    if not (0 <= v <= 240):
                        raise ValueError("课间空档需在 0 到 240 分钟之间")
                elif k in ("day_start_time", "day_end_time"):
                    parse_time_to_min(str(v))
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (k, json.dumps(v, ensure_ascii=False)),
                )
            conn.commit()
        return self.get_settings()

    def get_subjects(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, name, color, bg, border, sort_order FROM subjects ORDER BY sort_order ASC, id ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    def upsert_subject(self, data: Dict[str, Any]) -> Dict[str, Any]:
        sid = str(data.get("id", "")).strip()
        name = str(data.get("name", "")).strip()
        if not name:
            raise ValueError("科目名称不能为空")
        if not sid:
            sid = f"subj_{int(datetime.now().timestamp() * 1000)}"
        color = str(data.get("color", "#0f766e"))
        bg = str(data.get("bg", "#f0fdfa"))
        border = str(data.get("border", "#99f6e4"))
        with self._connect() as conn:
            existing = conn.execute("SELECT sort_order FROM subjects WHERE id = ?", (sid,)).fetchone()
            if existing:
                conn.execute(
                    "UPDATE subjects SET name = ?, color = ?, bg = ?, border = ? WHERE id = ?",
                    (name, color, bg, border, sid),
                )
                order = existing["sort_order"]
            else:
                max_order = conn.execute("SELECT COALESCE(MAX(sort_order), -1) FROM subjects").fetchone()[0]
                order = max_order + 1
                conn.execute(
                    "INSERT INTO subjects (id, name, color, bg, border, sort_order) VALUES (?, ?, ?, ?, ?, ?)",
                    (sid, name, color, bg, border, order),
                )
            conn.commit()
        return {"id": sid, "name": name, "color": color, "bg": bg, "border": border, "sort_order": order}

    def delete_subject(self, sid: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM subjects WHERE id = ?", (sid,))
            conn.commit()

    # -------------------- Shifts --------------------

    def compute_shift_for_date(
        self, target: date, settings: Dict[str, Any], overrides: Dict[str, Dict[str, Any]]
    ) -> Dict[str, Any]:
        date_str = target.strftime("%Y-%m-%d")
        shift_map = {st["code"]: st for st in settings.get("shift_types", DEFAULT_SHIFT_TYPES)}
        pattern = settings.get("cycle_pattern") or DEFAULT_CYCLE_PATTERN
        start_d = parse_date(settings.get("cycle_start_date", DEFAULT_CYCLE_START_DATE))
        delta = (target - start_d).days
        cycle_code = pattern[delta % len(pattern)]

        if date_str in overrides:
            ov = overrides[date_str]
            code = ov["shift_code"]
            st = shift_map.get(code, {"code": code, "name": code, "color": "#64748b", "bg": "#64748b", "text": "#ffffff"})
            return {
                "code": st["code"],
                "name": st["name"],
                "color": st["color"],
                "bg": st["bg"],
                "text": st.get("text", "#ffffff"),
                "is_override": True,
                "cycle_code": cycle_code,
                "note": ov.get("note", ""),
            }

        st = shift_map.get(cycle_code, {"code": cycle_code, "name": cycle_code, "color": "#64748b", "bg": "#64748b", "text": "#ffffff"})
        return {
            "code": st["code"],
            "name": st["name"],
            "color": st["color"],
            "bg": st["bg"],
            "text": st.get("text", "#ffffff"),
            "is_override": False,
            "cycle_code": cycle_code,
            "note": "",
        }

    def set_shift_override(self, date_str: str, shift_code: str, note: str = "") -> Dict[str, Any]:
        target = parse_date(date_str)
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO shift_overrides (date, shift_code, note) VALUES (?, ?, ?) "
                "ON CONFLICT(date) DO UPDATE SET shift_code = excluded.shift_code, note = excluded.note",
                (date_str, shift_code, note or ""),
            )
            conn.commit()
        settings = self.get_settings()
        return self.compute_shift_for_date(target, settings, {date_str: {"shift_code": shift_code, "note": note or ""}})

    def clear_shift_override(self, date_str: str) -> Dict[str, Any]:
        target = parse_date(date_str)
        with self._connect() as conn:
            conn.execute("DELETE FROM shift_overrides WHERE date = ?", (date_str,))
            conn.commit()
        settings = self.get_settings()
        return self.compute_shift_for_date(target, settings, {})

    # -------------------- Courses & Conflict Engine --------------------

    def _get_overrides_in_range(self, start_str: str, end_str: str) -> Dict[str, Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT date, shift_code, note FROM shift_overrides WHERE date >= ? AND date <= ?",
                (start_str, end_str),
            ).fetchall()
        return {r["date"]: dict(r) for r in rows}

    def get_courses_for_date(
        self,
        date_str: str,
        exclude_instance_id: Optional[int] = None,
        exclude_rule_id: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        target = parse_date(date_str)
        wd = date_to_sunday_weekday(target)
        subjects = {s["id"]: s for s in self.get_subjects()}

        with self._connect() as conn:
            rules = conn.execute(
                "SELECT * FROM weekly_rules WHERE active = 1",
            ).fetchall()
            instances = conn.execute(
                "SELECT * FROM course_instances WHERE date = ? OR source_date = ?",
                (date_str, date_str),
            ).fetchall()

        # Rules cancelled or overridden on this date
        suppressed_rule_ids = set()
        for inst in instances:
            if inst["source_rule_id"] is not None and inst["source_date"] == date_str:
                suppressed_rule_ids.add(inst["source_rule_id"])

        items: List[Dict[str, Any]] = []

        for r in rules:
            if wd not in parse_rule_weekdays(r):
                continue
            if exclude_rule_id is not None and r["id"] == exclude_rule_id:
                continue
            if r["id"] in suppressed_rule_ids:
                continue
            if r["effective_from"] and date_str < r["effective_from"]:
                continue
            if r["effective_until"] and date_str > r["effective_until"]:
                continue
            start_min = parse_time_to_min(r["start_time"])
            end_min = start_min + int(r["duration_min"])
            subj = subjects.get(r["subject_id"], {"id": r["subject_id"], "name": r["subject_id"], "color": "#475569", "bg": "#f1f5f9", "border": "#cbd5e1"})
            items.append(
                {
                    "uid": f"rule_{r['id']}_{date_str}",
                    "type": "weekly",
                    "rule_id": r["id"],
                    "instance_id": None,
                    "date": date_str,
                    "subject_id": r["subject_id"],
                    "subject_name": subj["name"],
                    "color": subj["color"],
                    "bg": subj["bg"],
                    "border": subj["border"],
                    "start_time": r["start_time"],
                    "end_time": format_min_to_time(end_min),
                    "start_min": start_min,
                    "end_min": end_min,
                    "duration_min": int(r["duration_min"]),
                    "effective_from": r["effective_from"],
                    "effective_until": r["effective_until"],
                    "location": r["location"],
                    "note": r["note"],
                }
            )

        for inst in instances:
            if inst["status"] != "scheduled":
                continue
            if inst["date"] != date_str:
                continue
            if exclude_instance_id is not None and inst["id"] == exclude_instance_id:
                continue
            start_min = parse_time_to_min(inst["start_time"])
            end_min = start_min + int(inst["duration_min"])
            subj = subjects.get(inst["subject_id"], {"id": inst["subject_id"], "name": inst["subject_id"], "color": "#475569", "bg": "#f1f5f9", "border": "#cbd5e1"})
            items.append(
                {
                    "uid": f"inst_{inst['id']}",
                    "type": "rescheduled" if inst["source_rule_id"] is not None else "single",
                    "rule_id": inst["source_rule_id"],
                    "instance_id": inst["id"],
                    "date": date_str,
                    "subject_id": inst["subject_id"],
                    "subject_name": subj["name"],
                    "color": subj["color"],
                    "bg": subj["bg"],
                    "border": subj["border"],
                    "start_time": inst["start_time"],
                    "end_time": format_min_to_time(end_min),
                    "start_min": start_min,
                    "end_min": end_min,
                    "duration_min": int(inst["duration_min"]),
                    "location": inst["location"],
                    "note": inst["note"],
                }
            )

        items.sort(key=lambda x: (x["start_min"], x["end_min"]))
        return items

    def check_conflict_on_list(
        self,
        start_min: int,
        duration_min: int,
        existing_courses: List[Dict[str, Any]],
        min_gap_min: int,
        subject_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        end_min = start_min + duration_min
        conflicts = []
        for c in existing_courses:
            # Same-subject overlap does not count as conflict; only cross-subject conflicts matter
            if subject_id is not None and c.get("subject_id") == subject_id:
                continue
            c_start = c["start_min"]
            c_end = c["end_min"]
            if start_min < c_end and c_start < end_min:
                conflicts.append(
                    {
                        "kind": "overlap",
                        "message": f"与{_describe_course_label(c)}冲突",
                        "course": c,
                        "gap_min": 0,
                    }
                )
            else:
                gap = c_start - end_min if end_min <= c_start else start_min - c_end
                if gap < min_gap_min:
                    conflicts.append(
                        {
                            "kind": "gap",
                            "message": f"与{_describe_course_label(c)}间隔仅 {gap} 分钟，少于要求的 {min_gap_min} 分钟空档",
                            "course": c,
                            "gap_min": gap,
                        }
                    )
        return conflicts

    def recommend_slots(
        self,
        date_str: str,
        duration_min: Optional[int] = None,
        exclude_instance_id: Optional[int] = None,
        exclude_rule_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        settings = self.get_settings()
        dur = int(duration_min) if duration_min is not None else int(settings["default_duration_min"])
        gap = int(settings["min_gap_min"])
        day_start = parse_time_to_min(settings.get("day_start_time", "08:00"))
        day_end = parse_time_to_min(settings.get("day_end_time", "21:30"))

        existing = self.get_courses_for_date(
            date_str,
            exclude_instance_id=exclude_instance_id,
            exclude_rule_id=exclude_rule_id,
        )

        # Build blocked intervals [start - gap, end + gap] clamped to [day_start, day_end]
        # Wait: a new course [s, s+dur] is valid iff for every existing [cs, ce],
        # s + dur + gap <= cs  OR  s >= ce + gap.
        # That is: s is NOT in (cs - gap - dur, ce + gap).
        # Let's compute free windows where a course can live without violating gap to neighbors.
        free_windows: List[Tuple[int, int]] = []
        cursor = day_start
        for c in existing:
            win_end = min(day_end, c["start_min"] - gap)
            if win_end - cursor >= dur:
                free_windows.append((cursor, win_end))
            cursor = max(cursor, c["end_min"] + gap)
        if day_end - cursor >= dur:
            free_windows.append((cursor, day_end))

        # Generate concrete suggested slots (step by 30 min within each window, or earliest fit)
        slots: List[Dict[str, Any]] = []
        for ws, we in free_windows:
            # Round start up to nearest 30-min mark if it still fits nicely, else use ws
            candidates = [ws]
            # Add standard nice start times (08:30, 09:00, 14:00, 14:30, 18:30, 19:00) if inside window
            for nice in (510, 540, 810, 840, 870, 900, 1080, 1110, 1140):
                if ws < nice and nice + dur <= we:
                    candidates.append(nice)
            # Also add packed next slot after ws + dur + gap if window is huge
            t = ws + dur + gap
            while t + dur <= we:
                candidates.append(t)
                t += dur + gap

            for s in sorted(set(candidates)):
                if s + dur <= we:
                    slots.append(
                        {
                            "start_time": format_min_to_time(s),
                            "end_time": format_min_to_time(s + dur),
                            "start_min": s,
                            "end_min": s + dur,
                            "duration_min": dur,
                        }
                    )

        # Keep up to 8 most practical slots
        slots.sort(key=lambda x: x["start_min"])
        return {
            "date": date_str,
            "duration_min": dur,
            "min_gap_min": gap,
            "free_windows": [
                {"start_time": format_min_to_time(ws), "end_time": format_min_to_time(we)}
                for ws, we in free_windows
            ],
            "slots": slots[:10],
        }

    def get_calendar_range(self, start_str: str, end_str: str) -> Dict[str, Any]:
        start_d = parse_date(start_str)
        end_d = parse_date(end_str)
        if (end_d - start_d).days > 62:
            raise ValueError("单次查询范围不能超过 62 天")

        settings = self.get_settings()
        overrides = self._get_overrides_in_range(start_str, end_str)
        min_gap = int(settings["min_gap_min"])

        days = []
        cur = start_d
        while cur <= end_d:
            ds = cur.strftime("%Y-%m-%d")
            shift = self.compute_shift_for_date(cur, settings, overrides)
            courses = self.get_courses_for_date(ds)
            # Annotate gaps & cross-subject conflicts on this day (same-subject does not conflict)
            has_conflict = False
            conflict_messages: List[str] = []
            for i in range(len(courses)):
                courses[i]["gap_before_min"] = None
                courses[i]["has_conflict"] = False
                if i > 0:
                    courses[i]["gap_before_min"] = courses[i]["start_min"] - courses[i - 1]["end_min"]

            for a in range(len(courses)):
                for b in range(a + 1, len(courses)):
                    ca, cb = courses[a], courses[b]
                    if ca["subject_id"] == cb["subject_id"]:
                        continue
                    gap = cb["start_min"] - ca["end_min"]
                    if gap < 0:
                        has_conflict = True
                        ca["has_conflict"] = True
                        cb["has_conflict"] = True
                        conflict_messages.append(
                            f"{_describe_course_label(ca)} 与 {_describe_course_label(cb)} 冲突"
                        )
                    elif gap < min_gap:
                        has_conflict = True
                        ca["has_conflict"] = True
                        cb["has_conflict"] = True
                        conflict_messages.append(
                            f"{_describe_course_label(ca)} 与 {_describe_course_label(cb)} 课间空档仅 {gap} 分钟（需 ≥ {min_gap} 分钟）"
                        )
            days.append(
                {
                    "date": ds,
                    "weekday": date_to_sunday_weekday(cur),
                    "shift": shift,
                    "courses": courses,
                    "has_conflict": has_conflict,
                    "conflict_messages": conflict_messages,
                }
            )
            cur += timedelta(days=1)

        return {
            "start": start_str,
            "end": end_str,
            "settings": settings,
            "subjects": self.get_subjects(),
            "days": days,
        }

    # -------------------- Single-Day Course CRUD --------------------

    def create_course_instance(self, data: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
        date_str = str(data["date"]).strip()
        parse_date(date_str)
        subject_id = str(data["subject_id"]).strip()
        start_time = str(data["start_time"]).strip()
        start_min = parse_time_to_min(start_time)
        settings = self.get_settings()
        duration_min = int(data.get("duration_min") or settings["default_duration_min"])
        if duration_min < 15 or start_min + duration_min > 24 * 60:
            raise ValueError("课程时长不合法或跨过当天 24:00")

        existing = self.get_courses_for_date(date_str)
        conflicts = self.check_conflict_on_list(start_min, duration_min, existing, int(settings["min_gap_min"]), subject_id=subject_id)
        if conflicts:
            rec = self.recommend_slots(date_str, duration_min)
            return None, {"error": "课程时间冲突", "conflicts": conflicts, "recommendations": rec["slots"]}

        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO course_instances (date, subject_id, start_time, duration_min, location, note, source_rule_id, source_date, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'scheduled')",
                (
                    date_str,
                    subject_id,
                    format_min_to_time(start_min),
                    duration_min,
                    str(data.get("location", "")).strip(),
                    str(data.get("note", "")).strip(),
                    data.get("source_rule_id"),
                    data.get("source_date"),
                ),
            )
            new_id = cur.lastrowid
            conn.commit()
        return {"id": new_id, "date": date_str}, None

    def update_course_instance(self, inst_id: int, data: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM course_instances WHERE id = ?", (inst_id,)).fetchone()
            if not row:
                raise KeyError("课程记录不存在")

        date_str = str(data.get("date", row["date"])).strip()
        parse_date(date_str)
        subject_id = str(data.get("subject_id", row["subject_id"])).strip()
        start_time = str(data.get("start_time", row["start_time"])).strip()
        start_min = parse_time_to_min(start_time)
        duration_min = int(data.get("duration_min", row["duration_min"]))
        if duration_min < 15 or start_min + duration_min > 24 * 60:
            raise ValueError("课程时长不合法或跨过当天 24:00")

        settings = self.get_settings()
        existing = self.get_courses_for_date(date_str, exclude_instance_id=inst_id)
        conflicts = self.check_conflict_on_list(start_min, duration_min, existing, int(settings["min_gap_min"]), subject_id=subject_id)
        if conflicts:
            rec = self.recommend_slots(date_str, duration_min, exclude_instance_id=inst_id)
            return None, {"error": "课程时间冲突", "conflicts": conflicts, "recommendations": rec["slots"]}

        with self._connect() as conn:
            conn.execute(
                "UPDATE course_instances SET date = ?, subject_id = ?, start_time = ?, duration_min = ?, location = ?, note = ? WHERE id = ?",
                (
                    date_str,
                    subject_id,
                    format_min_to_time(start_min),
                    duration_min,
                    str(data.get("location", row["location"])).strip(),
                    str(data.get("note", row["note"])).strip(),
                    inst_id,
                ),
            )
            conn.commit()
        return {"id": inst_id, "date": date_str}, None

    def delete_course_instance(self, inst_id: int) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM course_instances WHERE id = ?", (inst_id,))
            conn.commit()

    def cancel_weekly_occurrence(self, rule_id: int, source_date: str) -> Dict[str, Any]:
        parse_date(source_date)
        with self._connect() as conn:
            rule = conn.execute("SELECT * FROM weekly_rules WHERE id = ?", (rule_id,)).fetchone()
            if not rule:
                raise KeyError("固定课表规则不存在")
            conn.execute(
                "DELETE FROM course_instances WHERE source_rule_id = ? AND source_date = ?",
                (rule_id, source_date),
            )
            conn.execute(
                "INSERT INTO course_instances (date, subject_id, start_time, duration_min, location, note, source_rule_id, source_date, status) "
                "VALUES (?, ?, ?, ?, '', '单次取消', ?, ?, 'cancelled')",
                (source_date, rule["subject_id"], rule["start_time"], rule["duration_min"], rule_id, source_date),
            )
            conn.commit()
        return {"rule_id": rule_id, "source_date": source_date, "status": "cancelled"}

    def reschedule_weekly_occurrence(
        self, rule_id: int, source_date: str, target_date: str, start_time: str, duration_min: Optional[int] = None, note: str = ""
    ) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
        parse_date(source_date)
        parse_date(target_date)
        with self._connect() as conn:
            rule = conn.execute("SELECT * FROM weekly_rules WHERE id = ?", (rule_id,)).fetchone()
            if not rule:
                raise KeyError("固定课表规则不存在")

        start_min = parse_time_to_min(start_time)
        dur = int(duration_min) if duration_min is not None else int(rule["duration_min"])
        if dur < 15 or start_min + dur > 24 * 60:
            raise ValueError("课程时长不合法或跨过当天 24:00")

        settings = self.get_settings()
        # If rescheduling on the same day, exclude this weekly rule from conflict check
        exclude_rule = rule_id if target_date == source_date else None
        existing = self.get_courses_for_date(target_date, exclude_rule_id=exclude_rule)
        conflicts = self.check_conflict_on_list(start_min, dur, existing, int(settings["min_gap_min"]), subject_id=rule["subject_id"])
        if conflicts:
            rec = self.recommend_slots(target_date, dur, exclude_rule_id=exclude_rule)
            return None, {"error": "调课目标时间冲突", "conflicts": conflicts, "recommendations": rec["slots"]}

        with self._connect() as conn:
            conn.execute(
                "DELETE FROM course_instances WHERE source_rule_id = ? AND source_date = ?",
                (rule_id, source_date),
            )
            # Mark original occurrence cancelled if moved to a different date
            if target_date != source_date:
                conn.execute(
                    "INSERT INTO course_instances (date, subject_id, start_time, duration_min, location, note, source_rule_id, source_date, status) "
                    "VALUES (?, ?, ?, ?, '', ?, ?, ?, 'cancelled')",
                    (source_date, rule["subject_id"], rule["start_time"], rule["duration_min"], f"调至 {target_date}", rule_id, source_date),
                )
            cur = conn.execute(
                "INSERT INTO course_instances (date, subject_id, start_time, duration_min, location, note, source_rule_id, source_date, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'scheduled')",
                (
                    target_date,
                    rule["subject_id"],
                    format_min_to_time(start_min),
                    dur,
                    rule["location"],
                    note or f"由 {source_date} 调课",
                    rule_id,
                    source_date,
                ),
            )
            new_id = cur.lastrowid
            conn.commit()
        return {"id": new_id, "target_date": target_date}, None

    # -------------------- Weekly Rules CRUD --------------------

    def get_weekly_rules(self) -> List[Dict[str, Any]]:
        subjects = {s["id"]: s for s in self.get_subjects()}
        weekday_names = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"]
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM weekly_rules ORDER BY id DESC"
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            wds = parse_rule_weekdays(r)
            d["weekdays"] = wds
            start_min = parse_time_to_min(d["start_time"])
            d["end_time"] = format_min_to_time(start_min + int(d["duration_min"]))
            subj = subjects.get(d["subject_id"], {"name": d["subject_id"], "color": "#475569", "bg": "#f1f5f9", "border": "#cbd5e1"})
            d["subject_name"] = subj["name"]
            d["color"] = subj["color"]
            d["bg"] = subj["bg"]
            d["border"] = subj["border"]
            d["active"] = bool(d["active"])
            if d["active"]:
                msgs = []
                for wd in wds:
                    conflicts = self._check_weekly_rule_conflicts(
                        wd,
                        start_min,
                        int(d["duration_min"]),
                        d["effective_from"],
                        d["effective_until"],
                        exclude_rule_id=d["id"],
                        subject_id=d["subject_id"],
                    )
                    for c in conflicts:
                        prefix = f"{weekday_names[wd]}：" if len(wds) > 1 else ""
                        msgs.append(f"{prefix}{c['message']}")
                d["has_conflict"] = len(msgs) > 0
                d["conflict_messages"] = msgs
            else:
                d["has_conflict"] = False
                d["conflict_messages"] = []
            out.append(d)
        return out

    def _check_weekly_rule_conflicts(
        self,
        weekday: int,
        start_min: int,
        duration_min: int,
        effective_from: Optional[str],
        effective_until: Optional[str],
        exclude_rule_id: Optional[int] = None,
        subject_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        settings = self.get_settings()
        min_gap = int(settings["min_gap_min"])
        subjects = {s["id"]: s for s in self.get_subjects()}

        with self._connect() as conn:
            rules = conn.execute(
                "SELECT * FROM weekly_rules WHERE active = 1",
            ).fetchall()

        existing = []
        for r in rules:
            if exclude_rule_id is not None and r["id"] == exclude_rule_id:
                continue
            if subject_id is not None and r["subject_id"] == subject_id:
                continue
            if weekday not in parse_rule_weekdays(r):
                continue
            # Check if effective date ranges overlap
            r_from = r["effective_from"] or "0001-01-01"
            r_until = r["effective_until"] or "9999-12-31"
            n_from = effective_from or "0001-01-01"
            n_until = effective_until or "9999-12-31"
            if n_until < r_from or r_until < n_from:
                continue
            s_min = parse_time_to_min(r["start_time"])
            e_min = s_min + int(r["duration_min"])
            subj = subjects.get(r["subject_id"], {"name": r["subject_id"]})
            existing.append(
                {
                    "rule_id": r["id"],
                    "subject_id": r["subject_id"],
                    "subject_name": subj["name"],
                    "start_time": r["start_time"],
                    "end_time": format_min_to_time(e_min),
                    "start_min": s_min,
                    "end_min": e_min,
                    "effective_from": r["effective_from"],
                    "effective_until": r["effective_until"],
                    "location": r["location"],
                    "note": r["note"],
                }
            )
        return self.check_conflict_on_list(start_min, duration_min, existing, min_gap, subject_id=subject_id)

    def create_weekly_rule(self, data: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
        raw_weekdays = data.get("weekdays")
        if raw_weekdays is None:
            if "weekday" not in data:
                raise ValueError("请至少选择一个星期")
            weekdays = [int(data["weekday"])]
        else:
            if not isinstance(raw_weekdays, list) or len(raw_weekdays) == 0:
                raise ValueError("请至少选择一个星期")
            weekdays = sorted(set(int(w) for w in raw_weekdays))

        for wd in weekdays:
            if not (0 <= wd <= 6):
                raise ValueError("星期必须在 0-6 之间")

        subject_id = str(data["subject_id"]).strip()
        start_time = str(data["start_time"]).strip()
        start_min = parse_time_to_min(start_time)
        settings = self.get_settings()
        duration_min = int(data.get("duration_min") or settings["default_duration_min"])
        if duration_min < 15 or start_min + duration_min > 24 * 60:
            raise ValueError("课程时长不合法或跨过当天 24:00")
        eff_from = (data.get("effective_from") or "").strip() or None
        eff_until = (data.get("effective_until") or "").strip() or None
        if eff_from:
            parse_date(eff_from)
        if eff_until:
            parse_date(eff_until)
        active = 1 if data.get("active", True) else 0

        weekday_names = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"]
        warnings = []
        if active:
            for wd in weekdays:
                conflicts = self._check_weekly_rule_conflicts(wd, start_min, duration_min, eff_from, eff_until, subject_id=subject_id)
                for c in conflicts:
                    c_copy = dict(c)
                    c_copy["weekday"] = wd
                    c_copy["message"] = f"{weekday_names[wd]}：{c['message']}"
                    warnings.append(c_copy)

        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO weekly_rules (subject_id, weekday, weekdays, start_time, duration_min, effective_from, effective_until, location, note, active) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    subject_id,
                    weekdays[0],
                    format_weekdays_csv(weekdays),
                    format_min_to_time(start_min),
                    duration_min,
                    eff_from,
                    eff_until,
                    str(data.get("location", "")).strip(),
                    str(data.get("note", "")).strip(),
                    active,
                ),
            )
            new_id = cur.lastrowid
        return {"id": new_id, "weekdays": weekdays, "count": 1, "warnings": warnings}, None

    def update_weekly_rule(self, rule_id: int, data: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM weekly_rules WHERE id = ?", (rule_id,)).fetchone()
            if not row:
                raise KeyError("周期课表规则不存在")

        raw_weekdays = data.get("weekdays")
        if raw_weekdays is not None:
            if not isinstance(raw_weekdays, list) or len(raw_weekdays) == 0:
                raise ValueError("请至少选择一个星期")
            weekdays = sorted(set(int(w) for w in raw_weekdays))
        elif "weekday" in data:
            weekdays = [int(data["weekday"])]
        else:
            weekdays = parse_rule_weekdays(row)
        for wd in weekdays:
            if not (0 <= wd <= 6):
                raise ValueError("星期必须在 0-6 之间")

        subject_id = str(data.get("subject_id", row["subject_id"])).strip()
        start_time = str(data.get("start_time", row["start_time"])).strip()
        start_min = parse_time_to_min(start_time)
        duration_min = int(data.get("duration_min", row["duration_min"]))
        if duration_min < 15 or start_min + duration_min > 24 * 60:
            raise ValueError("课程时长不合法或跨过当天 24:00")
        eff_from = data.get("effective_from", row["effective_from"])
        eff_from = eff_from.strip() if isinstance(eff_from, str) and eff_from.strip() else None
        eff_until = data.get("effective_until", row["effective_until"])
        eff_until = eff_until.strip() if isinstance(eff_until, str) and eff_until.strip() else None
        active = 1 if data.get("active", bool(row["active"])) else 0

        weekday_names = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"]
        warnings = []
        if active:
            for wd in weekdays:
                conflicts = self._check_weekly_rule_conflicts(
                    wd, start_min, duration_min, eff_from, eff_until, exclude_rule_id=rule_id, subject_id=subject_id
                )
                for c in conflicts:
                    c_copy = dict(c)
                    c_copy["weekday"] = wd
                    c_copy["message"] = f"{weekday_names[wd]}：{c['message']}"
                    warnings.append(c_copy)

        with self._connect() as conn:
            conn.execute(
                "UPDATE weekly_rules SET subject_id = ?, weekday = ?, weekdays = ?, start_time = ?, duration_min = ?, "
                "effective_from = ?, effective_until = ?, location = ?, note = ?, active = ? WHERE id = ?",
                (
                    subject_id,
                    weekdays[0],
                    format_weekdays_csv(weekdays),
                    format_min_to_time(start_min),
                    duration_min,
                    eff_from,
                    eff_until,
                    str(data.get("location", row["location"])).strip(),
                    str(data.get("note", row["note"])).strip(),
                    active,
                    rule_id,
                ),
            )
            conn.commit()
        return {"id": rule_id, "weekdays": weekdays, "warnings": warnings}, None

    def delete_weekly_rule(self, rule_id: int) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM course_instances WHERE source_rule_id = ?", (rule_id,))
            conn.execute("DELETE FROM weekly_rules WHERE id = ?", (rule_id,))
            conn.commit()

    # -------------------- Backup & Restore --------------------

    def export_all(self) -> Dict[str, Any]:
        with self._connect() as conn:
            overrides = [dict(r) for r in conn.execute("SELECT * FROM shift_overrides ORDER BY date").fetchall()]
            rules = [dict(r) for r in conn.execute("SELECT * FROM weekly_rules ORDER BY id").fetchall()]
            instances = [dict(r) for r in conn.execute("SELECT * FROM course_instances ORDER BY date, start_time").fetchall()]
        return {
            "version": 1,
            "exported_at": datetime.now().isoformat(timespec="seconds"),
            "settings": self.get_settings(),
            "subjects": self.get_subjects(),
            "shift_overrides": overrides,
            "weekly_rules": rules,
            "course_instances": instances,
        }

    def import_all(self, payload: Dict[str, Any]) -> None:
        if not isinstance(payload, dict):
            raise ValueError("备份数据格式不正确")
        with self._connect() as conn:
            conn.execute("DELETE FROM course_instances")
            conn.execute("DELETE FROM weekly_rules")
            conn.execute("DELETE FROM shift_overrides")
            conn.execute("DELETE FROM subjects")
            conn.execute("DELETE FROM settings")

            settings = payload.get("settings", DEFAULT_SETTINGS)
            for k, v in DEFAULT_SETTINGS.items():
                val = settings.get(k, v)
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?)",
                    (k, json.dumps(val, ensure_ascii=False)),
                )

            subjects = payload.get("subjects") or DEFAULT_SUBJECTS
            for idx, s in enumerate(subjects):
                conn.execute(
                    "INSERT INTO subjects (id, name, color, bg, border, sort_order) VALUES (?, ?, ?, ?, ?, ?)",
                    (s["id"], s["name"], s["color"], s["bg"], s["border"], s.get("sort_order", idx)),
                )

            for ov in payload.get("shift_overrides", []):
                conn.execute(
                    "INSERT INTO shift_overrides (date, shift_code, note) VALUES (?, ?, ?)",
                    (ov["date"], ov["shift_code"], ov.get("note", "")),
                )

            for r in payload.get("weekly_rules", []):
                wds = r.get("weekdays")
                if isinstance(wds, list) and wds:
                    wds_csv = format_weekdays_csv(wds)
                    first_wd = int(wds[0])
                elif isinstance(wds, str) and wds.strip():
                    wds_csv = wds.strip()
                    first_wd = int(wds_csv.split(",")[0])
                else:
                    first_wd = int(r["weekday"])
                    wds_csv = str(first_wd)
                conn.execute(
                    "INSERT INTO weekly_rules (id, subject_id, weekday, weekdays, start_time, duration_min, effective_from, effective_until, location, note, active) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        r.get("id"),
                        r["subject_id"],
                        first_wd,
                        wds_csv,
                        r["start_time"],
                        r.get("duration_min", 150),
                        r.get("effective_from"),
                        r.get("effective_until"),
                        r.get("location", ""),
                        r.get("note", ""),
                        1 if r.get("active", True) else 0,
                    ),
                )

            for inst in payload.get("course_instances", []):
                conn.execute(
                    "INSERT INTO course_instances (id, date, subject_id, start_time, duration_min, location, note, source_rule_id, source_date, status) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        inst.get("id"),
                        inst["date"],
                        inst["subject_id"],
                        inst["start_time"],
                        inst.get("duration_min", 150),
                        inst.get("location", ""),
                        inst.get("note", ""),
                        inst.get("source_rule_id"),
                        inst.get("source_date"),
                        inst.get("status", "scheduled"),
                    ),
                )
            conn.commit()
