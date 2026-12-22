"""Calendar and tasks as standard iCalendar files (.ics) in a folder you choose - every calendar program can read
them, and Digonto Sync keeps them the same on every computer. Repeating events (every week, every month …) work.
One .ics file = one calendar (Personal.ics, Work.ics …); tasks are VTODOs in Tasks.ics."""
import datetime as dt
import os
import uuid

from dateutil import rrule as du_rrule
from dateutil import tz
from icalendar import Calendar, Event, Todo, vRecur

COLOURS = ["#D8456A", "#1F6FD1", "#1E9E7A", "#E0662A", "#7B3FE4", "#C77D0A"]
LOCAL = tz.tzlocal()


def default_folder():
    home = os.path.expanduser("~")
    for cand in (os.path.join(home, "Digonto Sync", "Calendar"),):
        if os.path.isdir(os.path.dirname(cand)):
            return cand
    docs = os.path.join(home, "Documents")
    return os.path.join(docs if os.path.isdir(docs) else home, "Digonto Calendar")


def _aware(v):
    """date / naive datetime / aware datetime -> (aware datetime, all-day?)"""
    if isinstance(v, dt.datetime):
        return (v if v.tzinfo else v.replace(tzinfo=LOCAL)), False
    return dt.datetime(v.year, v.month, v.day, tzinfo=LOCAL), True


class Item:
    """an event or a task as the app shows it"""

    def __init__(self, cal, comp):
        self.cal = cal
        self.comp = comp

    @property
    def uid(self):
        return str(self.comp.get("UID", ""))

    @property
    def title(self):
        return str(self.comp.get("SUMMARY", ""))


class CalFile:
    def __init__(self, path, colour="#D8456A"):
        self.path = path
        self.name = os.path.splitext(os.path.basename(path))[0]
        self.colour = colour
        self.cal = None
        self.load()

    def load(self):
        try:
            with open(self.path, "rb") as f:
                self.cal = Calendar.from_ical(f.read())
        except (OSError, ValueError):
            self.cal = Calendar()
            self.cal.add("prodid", "-//Digonto//Digonto Mail//EN")
            self.cal.add("version", "2.0")
            self.cal.add("x-wr-calname", self.name)

    def save(self):
        tmp = self.path + ".part"
        with open(tmp, "wb") as f:
            f.write(self.cal.to_ical())
        os.replace(tmp, self.path)

    def events(self):
        return [c for c in self.cal.walk("VEVENT")]

    def todos(self):
        return [c for c in self.cal.walk("VTODO")]

    def remove(self, uid):
        self.cal.subcomponents = [c for c in self.cal.subcomponents if str(c.get("UID", "")) != uid]


class Calendars:
    def __init__(self, folder=None):
        self.folder = folder or default_folder()
        os.makedirs(self.folder, exist_ok=True)
        self.files = []
        self.reload()

    def reload(self):
        names = sorted(f for f in os.listdir(self.folder) if f.lower().endswith(".ics"))
        if not names:
            CalFile(os.path.join(self.folder, "Personal.ics")).save()
            names = ["Personal.ics"]
        if "Tasks.ics" not in names:
            CalFile(os.path.join(self.folder, "Tasks.ics")).save()
            names.append("Tasks.ics")
        self.files = [CalFile(os.path.join(self.folder, n), COLOURS[i % len(COLOURS)]) for i, n in enumerate(names)]

    def calendars(self):
        return [c for c in self.files if c.name != "Tasks"]

    def tasks_file(self):
        return next(c for c in self.files if c.name == "Tasks")

    def by_name(self, name):
        return next((c for c in self.files if c.name == name), self.files[0])

    def add_calendar(self, name):
        path = os.path.join(self.folder, name.strip().replace("/", "-") + ".ics")
        if not os.path.exists(path):
            CalFile(path).save()
        self.reload()

    # ---- events
    def occurrences(self, start, end):
        """events between two aware datetimes -> [(start, end, all_day, CalFile, VEVENT)] sorted"""
        out = []
        for cf in self.calendars():
            for ev in cf.events():
                if "DTSTART" not in ev:
                    continue
                s0, allday = _aware(ev.decoded("DTSTART"))
                if "DTEND" in ev:
                    e0, _ = _aware(ev.decoded("DTEND"))
                elif "DURATION" in ev:
                    e0 = s0 + ev.decoded("DURATION")
                else:
                    e0 = s0 + (dt.timedelta(days=1) if allday else dt.timedelta(hours=1))
                length = e0 - s0
                if "RRULE" in ev:
                    rule = du_rrule.rrulestr(ev["RRULE"].to_ical().decode(), dtstart=s0, forceset=True)
                    for ex in ev.get("EXDATE", []) if isinstance(ev.get("EXDATE"), list) else \
                            ([ev.get("EXDATE")] if ev.get("EXDATE") else []):
                        for d in ex.dts:
                            rule.exdate(_aware(d.dt)[0])
                    for s in rule.between(start - length, end, inc=True):
                        out.append((s, s + length, allday, cf, ev))
                elif s0 < end and e0 > start:
                    out.append((s0, e0, allday, cf, ev))
        out.sort(key=lambda x: (x[0], not x[2]))
        return out

    def save_event(self, cal_name, title, start, end, all_day=False, where="", notes="", repeat="", alarm_min=None,
                   uid=None):
        """new or changed event. repeat: '' | DAILY | WEEKLY | MONTHLY | YEARLY"""
        if uid:
            for cf in self.calendars():
                cf.remove(uid)
                cf.save()
        cf = self.by_name(cal_name)
        ev = Event()
        ev.add("uid", uid or (uuid.uuid4().hex + "@digonto"))
        ev.add("dtstamp", dt.datetime.now(dt.timezone.utc))
        ev.add("summary", title or "(no title)")
        if all_day:
            ev.add("dtstart", start.date())
            ev.add("dtend", (end.date() if end.date() > start.date() else start.date() + dt.timedelta(days=1)))
        else:
            ev.add("dtstart", start)
            ev.add("dtend", end if end > start else start + dt.timedelta(hours=1))
        if where:
            ev.add("location", where)
        if notes:
            ev.add("description", notes)
        if repeat:
            ev.add("rrule", vRecur({"FREQ": repeat}))
        if alarm_min is not None:
            from icalendar import Alarm
            a = Alarm()
            a.add("action", "DISPLAY")
            a.add("description", title or "Reminder")
            a.add("trigger", dt.timedelta(minutes=-int(alarm_min)))
            ev.add_component(a)
        cf.cal.add_component(ev)
        cf.save()
        return ev

    def delete_event(self, uid):
        for cf in self.calendars():
            before = len(cf.cal.subcomponents)
            cf.remove(uid)
            if len(cf.cal.subcomponents) != before:
                cf.save()

    def reminders(self, start, end):
        """(when to remind, event title, event start) for alarms that fall between start and end"""
        out = []
        for s, _e, _ad, _cf, ev in self.occurrences(start, end + dt.timedelta(days=2)):
            for a in ev.walk("VALARM"):
                trig = a.decoded("TRIGGER") if "TRIGGER" in a else None
                if isinstance(trig, dt.timedelta):
                    when = s + trig
                    if start <= when < end:
                        out.append((when, str(ev.get("SUMMARY", "")), s))
        return out

    def import_ics(self, data, cal_name):
        """events from an .ics (e.g. an invitation in a mail) -> number added"""
        other = Calendar.from_ical(data)
        cf = self.by_name(cal_name)
        have = {str(e.get("UID", "")) for e in cf.events()}
        n = 0
        for ev in other.walk("VEVENT"):
            if str(ev.get("UID", "")) in have:
                cf.remove(str(ev.get("UID", "")))
            cf.cal.add_component(ev)
            n += 1
        cf.save()
        return n

    # ---- tasks
    def tasks(self, done=False):
        out = []
        for t in self.tasks_file().todos():
            is_done = str(t.get("STATUS", "")).upper() == "COMPLETED"
            if is_done == done:
                out.append(t)

        def key(t):
            due = t.decoded("DUE") if "DUE" in t else None
            return (_aware(due)[0] if due is not None else dt.datetime.max.replace(tzinfo=LOCAL)), str(t.get("SUMMARY"))
        return sorted(out, key=key)

    def save_task(self, title, due=None, notes="", uid=None, done=False):
        cf = self.tasks_file()
        if uid:
            cf.remove(uid)
        t = Todo()
        t.add("uid", uid or (uuid.uuid4().hex + "@digonto"))
        t.add("dtstamp", dt.datetime.now(dt.timezone.utc))
        t.add("summary", title or "(no title)")
        if due is not None:
            t.add("due", due)
        if notes:
            t.add("description", notes)
        t.add("status", "COMPLETED" if done else "NEEDS-ACTION")
        if done:
            t.add("completed", dt.datetime.now(dt.timezone.utc))
        cf.cal.add_component(t)
        cf.save()
        return t

    def delete_task(self, uid):
        cf = self.tasks_file()
        cf.remove(uid)
        cf.save()
