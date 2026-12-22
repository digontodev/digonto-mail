"""Mail engine against a small fake IMAP + SMTP server: folders (roles, UTF-7 names), new mail, flags, opening,
moving, deleting, sending (+ Bcc not visible), replies; safe HTML; calendar (repeating events, reminders, invitations)
and tasks."""
import datetime as dt
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
tmp = tempfile.mkdtemp()
os.environ["XDG_CONFIG_HOME"] = os.environ["APPDATA"] = tmp
import fake_servers  # noqa: E402
from mailkit import accounts, calendar as calk, message as mm, net, store as st  # noqa: E402

box = fake_servers.Box()


def raw_mail(subj, frm="Anna <anna@example.org>", body="Hallo!", html=None):
    m = mm.EmailMessage()
    m["From"], m["To"], m["Subject"] = frm, "me@example.org", subj
    m["Date"] = "Tue, 22 Dec 2026 10:00:00 +0100"
    m["Message-ID"] = mm.email.utils.make_msgid()
    m.set_content(body)
    if html:
        m.add_alternative(html, subtype="html")
    return bytes(m).replace(b"\n", b"\r\n").replace(b"\r\r\n", b"\r\n")


box.add("INBOX", raw_mail("Rechnung Dezember", body="Bitte bezahlen."))
box.add("INBOX", raw_mail("Pläne für Silvester", html='<p>Hi <img src="https://track.example/p.gif"></p>'
                          '<script>alert(1)</script><a href="javascript:x()">x</a>'), {"\\Seen"})
ip, sp = fake_servers.start(box)

acc = accounts.Account("me@example.org", "Raz", imap_host="127.0.0.1", imap_port=ip, imap_ssl=False,
                       smtp_host="127.0.0.1", smtp_port=sp, smtp_security="none")
try:
    net.connect(acc, "wrong")
    raise SystemExit("wrong password accepted")
except net.MailError:
    pass
c = net.connect(acc, "secret")
fl = net.folders(c)
roles = {n: r for n, r in fl}
assert roles["INBOX"] == "inbox" and roles["Sent"] == "sent" and roles["Trash"] == "trash", roles
assert net.label("Entw&APw-rfe") == "Entwürfe" and roles["Entw&APw-rfe"] == "drafts"
s = st.Store(os.path.join(tmp, "cache.db"))
s.set_folders(acc.id, fl)
assert net.sync_folder(c, s, acc.id, "INBOX") == 2
rows = s.messages(acc.id, "INBOX")
assert [r["subject"] for r in rows] and {r["subject"] for r in rows} == {"Rechnung Dezember", "Pläne für Silvester"}
assert s.count(acc.id, "INBOX") == (2, 1)
first = next(r for r in rows if r["subject"].startswith("Rechnung"))
raw = net.fetch_raw(c, "INBOX", first["uid"])
msg = mm.parse(raw)
h, t, atts, inline = mm.parts(msg)
assert "bezahlen" in t
net.set_flag(c, "INBOX", first["uid"], "\\Seen")
assert net.sync_folder(c, s, acc.id, "INBOX") == 0 and s.count(acc.id, "INBOX") == (2, 0)
# safe HTML: no script, no javascript link, the tracking picture blocked
second = next(r for r in rows if r["subject"].startswith("Pläne"))
h2, _t, _a, _i = mm.parts(mm.parse(net.fetch_raw(c, "INBOX", second["uid"])))
safe, blocked = mm.safe_html(h2)
assert "<script" not in safe and "javascript:" not in safe and "track.example" not in safe and blocked == 1
assert "track.example" in mm.safe_html(h2, allow_remote=True)[0]
# move to trash, then delete for good
net.move(c, "INBOX", first["uid"], "Trash")
assert net.sync_folder(c, s, acc.id, "INBOX") == 0 and len(s.messages(acc.id, "INBOX")) == 1
assert net.sync_folder(c, s, acc.id, "Trash") == 1
tuid = s.messages(acc.id, "Trash")[0]["uid"]
net.delete_for_good(c, "Trash", tuid)
net.sync_folder(c, s, acc.id, "Trash")
assert not s.messages(acc.id, "Trash")
# send (Bcc stays secret) + keep a copy in Sent
att = os.path.join(tmp, "plan.txt")
open(att, "w").write("the plan")
to, cc, subj, body = mm.reply_text(msg)
assert subj == "Re: Rechnung Dezember" and "anna@example.org" in to and "> Bitte bezahlen." in body
out = mm.build(acc, "anna@example.org", subj, "Erledigt!" + body, bcc="boss@example.org", attachments=[att],
               reply_to=msg)
net.send(acc, None, out)
frm, rcpt, data = box.sent[-1]
assert frm == "me@example.org" and set(rcpt) == {"anna@example.org", "boss@example.org"}
assert b"boss@example.org" not in data and b"In-Reply-To" in data and b"plan.txt" in data
net.append(c, "Sent", bytes(out))
assert net.sync_folder(c, s, acc.id, "Sent") == 1
# accounts: presets and the password safe
a2, hint = accounts.guess("someone@gmx.de")
assert a2.imap_host == "imap.gmx.net" and "IMAP" in hint
assert accounts.guess("x@outlook.com")[0] is None
accounts.save([acc])
assert accounts.load()[0].email == "me@example.org"

# calendar
cals = calk.Calendars(os.path.join(tmp, "cal"))
start = dt.datetime(2026, 12, 28, 9, 0, tzinfo=calk.LOCAL)
cals.save_event("Personal", "Team call", start, start + dt.timedelta(hours=1), repeat="WEEKLY", alarm_min=15)
cals.save_event("Personal", "Holiday", start, start, all_day=True)
jan = cals.occurrences(dt.datetime(2027, 1, 1, tzinfo=calk.LOCAL), dt.datetime(2027, 2, 1, tzinfo=calk.LOCAL))
assert [o[0].day for o in jan if str(o[4]["SUMMARY"]) == "Team call"] == [4, 11, 18, 25], jan
dec = cals.occurrences(dt.datetime(2026, 12, 28, tzinfo=calk.LOCAL), dt.datetime(2026, 12, 29, tzinfo=calk.LOCAL))
assert {str(o[4]["SUMMARY"]) for o in dec} == {"Team call", "Holiday"} and any(o[2] for o in dec)
rem = cals.reminders(start - dt.timedelta(minutes=20), start)
assert rem and rem[0][1] == "Team call" and rem[0][0] == start - dt.timedelta(minutes=15)
inv = (b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:abc@x\r\nDTSTART:20270105T140000Z\r\n"
       b"DTEND:20270105T150000Z\r\nSUMMARY:Dentist\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
assert cals.import_ics(inv, "Personal") == 1
cals2 = calk.Calendars(os.path.join(tmp, "cal"))           # read back from the files
assert any(str(o[4]["SUMMARY"]) == "Dentist" for o in cals2.occurrences(
    dt.datetime(2027, 1, 5, tzinfo=calk.LOCAL), dt.datetime(2027, 1, 6, tzinfo=calk.LOCAL)))
uid = str(cals2.tasks_file().todos()[0]["UID"]) if cals2.tasks_file().todos() else None
t = cals2.save_task("Pay invoice", due=dt.date(2026, 12, 30))
assert [str(x["SUMMARY"]) for x in cals2.tasks()] == ["Pay invoice"]
cals2.save_task("Pay invoice", due=dt.date(2026, 12, 30), uid=str(t["UID"]), done=True)
assert not cals2.tasks() and len(cals2.tasks(done=True)) == 1
c.logout()
print("mail + calendar ok")
