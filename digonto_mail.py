"""Digonto Mail - e-mail, calendar and tasks in one app. Mail stays readable offline (local cache), pictures from
the internet are blocked until you allow them, passwords live in the system's password safe."""
try:
    from digonto_i18n import tr as _t
except ImportError:  # pragma: no cover
    def _t(s):
        return s

import datetime as dt
import os
import queue
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from PySide6.QtCore import QDate, QDateTime, QObject, QSettings, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QColor, QDesktopServices, QFont, QKeySequence, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDateEdit, QDateTimeEdit,
                               QDialog, QFileDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit,
                               QPushButton, QSplitter, QStackedWidget, QSystemTrayIcon, QTextBrowser, QToolButton,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

import digonto_ui as ui
from mailkit import __version__ as VERSION
from mailkit import accounts as accs
from mailkit import calendar as calk
from mailkit import message as mm
from mailkit import net
from mailkit import store as st

APP_NAME = "Digonto Mail"
SLUG = "digonto-mail"
SYNC_EVERY = 3 * 60 * 1000
ROLE_ICON = {"inbox": "📥", "sent": "📤", "drafts": "📝", "trash": "🗑", "junk": "⚠", "archive": "🗄", "starred": "⭐",
             "all": "📚"}


def settings():
    return QSettings("Digonto", "Mail")


def when(t):
    d = dt.datetime.fromtimestamp(t or 0)
    now = dt.datetime.now()
    if d.date() == now.date():
        return d.strftime("%H:%M")
    if (now - d).days < 6:
        return d.strftime("%a %H:%M")
    if d.year == now.year:
        return d.strftime("%d %b")
    return d.strftime("%d.%m.%Y")


# ------------------------------------------------------------------------------------------ background --
class Bridge(QObject):
    synced = Signal(str, str)              # account id, message ("" = fine)
    opened = Signal(str, str, int, bytes)  # account, folder, uid, raw
    failed = Signal(str, str)              # account id, message
    sent = Signal(str, str)                # account id, message ("" = fine)
    status = Signal(str)


class Worker:
    """one thread per account: talks to its servers, one job after the other"""

    def __init__(self, acc, store, br, ask_password):
        self.acc, self.store, self.br, self.ask = acc, store, br, ask_password
        self.q = queue.Queue()
        self.c = None
        self.alive = True
        threading.Thread(target=self._run, daemon=True).start()

    def do(self, job, *args):
        self.q.put((job, args))

    def stop(self):
        self.alive = False
        self.q.put(("quit", ()))

    def _conn(self):
        if self.c is not None:
            try:
                self.c.noop()
                return self.c
            except Exception:  # noqa: BLE001
                self.c = None
        pw = accs.get_password(self.acc)
        if pw is None:
            raise net.MailError("NOPASSWORD")
        self.c = net.connect(self.acc, pw)
        return self.c

    def _run(self):
        while self.alive:
            job, args = self.q.get()
            if job == "quit":
                break
            try:
                getattr(self, "j_" + job)(*args)
            except net.MailError as e:
                self.c = None
                (self.br.sent if job == "send" else self.br.failed).emit(self.acc.id, str(e))
            except Exception as e:  # noqa: BLE001
                self.c = None
                (self.br.sent if job == "send" else self.br.failed).emit(self.acc.id, f"{type(e).__name__}: {e}")
        try:
            if self.c is not None:
                self.c.logout()
        except Exception:  # noqa: BLE001
            pass

    def j_sync(self, which=None):
        c = self._conn()
        fl = net.folders(c)
        self.store.set_folders(self.acc.id, fl)
        names = [n for n, r in fl if r in ("inbox", "sent", "drafts", "archive", "junk", "trash")] + \
            [n for n, r in fl if not r]
        if which:
            names = [which] + [n for n in names if n != which]
        for i, name in enumerate(names):
            self.br.status.emit(f"{self.acc.email}: {net.label(name)} …")
            net.sync_folder(c, self.store, self.acc.id, name, newest=500 if i < 6 else 200)
            if i == 0:
                self.br.synced.emit(self.acc.id, "")
        self.br.synced.emit(self.acc.id, "")

    def j_open(self, folder, uid):
        raw = self.store.raw(self.acc.id, folder, uid)
        if raw is None:
            c = self._conn()
            raw = net.fetch_raw(c, folder, uid)
            self.store.set_raw(self.acc.id, folder, uid, raw, mm.snippet(mm.parse(raw)))
        self.br.opened.emit(self.acc.id, folder, uid, raw)

    def j_flag(self, folder, uid, flag, on):
        net.set_flag(self._conn(), folder, uid, flag, on)

    def j_move(self, folder, uid, target):
        net.move(self._conn(), folder, uid, target)
        net.sync_folder(self.c, self.store, self.acc.id, folder)
        net.sync_folder(self.c, self.store, self.acc.id, target)
        self.br.synced.emit(self.acc.id, "")

    def j_delete(self, folder, uid):
        net.delete_for_good(self._conn(), folder, uid)
        net.sync_folder(self.c, self.store, self.acc.id, folder)
        self.br.synced.emit(self.acc.id, "")

    def j_send(self, msg):
        pw = accs.get_password(self.acc)
        net.send(self.acc, pw, msg)
        if self.acc.save_sent:
            try:
                sent = self.store.folder_role(self.acc.id, "sent")
                if sent:
                    net.append(self._conn(), sent, bytes(msg))
            except Exception:  # noqa: BLE001 - sent; only the copy failed
                pass
        self.br.sent.emit(self.acc.id, "")


# ------------------------------------------------------------------------------------------------ dialogs --
class AccountDialog(QDialog):
    """add an e-mail account: address + password; the servers are found for most providers"""

    def __init__(self, parent, acc=None):
        super().__init__(parent)
        self.setWindowTitle(_t("E-mail account"))
        self.acc = acc
        self.result_acc = None
        f = QFormLayout(self)
        self.email = QLineEdit(acc.email if acc else "")
        self.email.setPlaceholderText(_t("you@example.org"))
        self.email.editingFinished.connect(self._guess)
        f.addRow("E-mail", self.email)
        self.name = QLineEdit(acc.name if acc else "")
        self.name.setPlaceholderText(_t("Your name (people see it)"))
        f.addRow("Name", self.name)
        self.pw = QLineEdit()
        self.pw.setEchoMode(QLineEdit.Password)
        self.pw.setPlaceholderText(_t("Password or app password") + (" (leave empty to keep)" if acc else ""))
        f.addRow("Password", self.pw)
        self.remember = QCheckBox(_t("Keep the password in this computer's password safe"))
        self.remember.setChecked(True)
        f.addRow("", self.remember)
        self.hint = QLabel("")
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color:#F0C95A;")
        f.addRow("", self.hint)
        self.more = QCheckBox(_t("Server settings"))
        f.addRow("", self.more)
        self.srv = QWidget()
        sf = QFormLayout(self.srv)
        sf.setContentsMargins(0, 0, 0, 0)
        self.imap_host = QLineEdit()
        self.imap_port = QLineEdit("993")
        self.imap_ssl = QCheckBox(_t("SSL"))
        self.imap_ssl.setChecked(True)
        r = QHBoxLayout()
        r.addWidget(self.imap_host, 1)
        r.addWidget(self.imap_port)
        r.addWidget(self.imap_ssl)
        sf.addRow("Incoming (IMAP)", r)
        self.smtp_host = QLineEdit()
        self.smtp_port = QLineEdit("465")
        self.smtp_sec = QComboBox()
        self.smtp_sec.addItems(["ssl", "starttls", "none"])
        r2 = QHBoxLayout()
        r2.addWidget(self.smtp_host, 1)
        r2.addWidget(self.smtp_port)
        r2.addWidget(self.smtp_sec)
        sf.addRow("Outgoing (SMTP)", r2)
        self.user = QLineEdit()
        self.user.setPlaceholderText(_t("usually your e-mail address"))
        sf.addRow("User name", self.user)
        self.sig = QPlainTextEdit()
        self.sig.setMaximumHeight(70)
        self.sig.setPlaceholderText(_t("Signature (optional)"))
        sf.addRow("Signature", self.sig)
        self.srv.setVisible(False)
        self.more.toggled.connect(self.srv.setVisible)
        f.addRow(self.srv)
        self.msg = QLabel("")
        self.msg.setWordWrap(True)
        f.addRow(self.msg)
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = QPushButton(_t("Cancel"))
        cancel.clicked.connect(self.reject)
        self.ok = QPushButton(_t("Check and save"))
        ui.primary(self.ok)
        self.ok.clicked.connect(self._check)
        row.addWidget(cancel)
        row.addWidget(self.ok)
        f.addRow(row)
        self.br = Bridge()
        self.br.failed.connect(self._failed)
        self.br.synced.connect(self._ok)
        if acc:
            self._fill(acc)
            self.more.setChecked(True)

    def _fill(self, a):
        self.imap_host.setText(a.imap_host)
        self.imap_port.setText(str(a.imap_port))
        self.imap_ssl.setChecked(a.imap_ssl)
        self.smtp_host.setText(a.smtp_host)
        self.smtp_port.setText(str(a.smtp_port))
        self.smtp_sec.setCurrentText(a.smtp_security)
        self.user.setText(a.username)
        self.sig.setPlainText(a.signature)

    def _guess(self):
        if self.acc:
            return
        a, hint = accs.guess(self.email.text())
        self.hint.setText(hint)
        if a is not None:
            self._fill(a)

    def _collect(self):
        a = self.acc or accs.Account()
        a.email = self.email.text().strip()
        a.name = self.name.text().strip()
        a.imap_host, a.smtp_host = self.imap_host.text().strip(), self.smtp_host.text().strip()
        a.imap_port, a.smtp_port = int(self.imap_port.text() or 993), int(self.smtp_port.text() or 465)
        a.imap_ssl = self.imap_ssl.isChecked()
        a.smtp_security = self.smtp_sec.currentText()
        a.username = self.user.text().strip() or a.email
        a.signature = self.sig.toPlainText()
        a.save_sent = "gmail" not in a.imap_host
        return a

    def _check(self):
        if not self.imap_host.text().strip():
            self._guess()
        a = self._collect()
        if "@" not in a.email or not a.imap_host:
            self.msg.setText(_t("Type your e-mail address (and the server settings if they are not found)."))
            return
        pw = self.pw.text() or accs.get_password(a) or ""
        if not pw:
            self.msg.setText(_t("Type the password."))
            return
        self.ok.setEnabled(False)
        self.msg.setText(_t("Checking …"))
        self._pending = (a, pw)

        def work():
            try:
                c = net.connect(a, pw)
                c.logout()
                self.br.synced.emit(a.id, "")
            except Exception as e:  # noqa: BLE001
                self.br.failed.emit(a.id, str(e))
        threading.Thread(target=work, daemon=True).start()

    def _failed(self, _aid, text):
        self.ok.setEnabled(True)
        self.msg.setText("❌ " + text + ("\n" + self.hint.text() if self.hint.text() else ""))

    def _ok(self, _aid, _t):
        a, pw = self._pending
        if not accs.set_password(a, pw, self.remember.isChecked()) and self.remember.isChecked():
            QMessageBox.information(self, APP_NAME, "This computer has no password safe: Digonto Mail will ask for "
                                    "the password once each time it starts.")
        self.result_acc = a
        self.accept()


class Compose(QMainWindow):
    """write a mail (new, reply, forward)"""

    def __init__(self, win, acc=None, to="", cc="", subject="", body="", reply_msg=None, attach_parts=()):
        super().__init__(win)
        self.win = win
        self.reply_msg = reply_msg
        self.files = []
        self.tmp_parts = list(attach_parts)
        self.setWindowTitle(subject or "New mail")
        self.resize(760, 620)
        w = QWidget()
        f = QFormLayout(w)
        self.frm = QComboBox()
        for a in win.accounts:
            self.frm.addItem(f"{a.name} <{a.email}>" if a.name else a.email, a.id)
        if acc is not None:
            self.frm.setCurrentIndex(max(0, self.frm.findData(acc.id)))
        f.addRow("From", self.frm)
        self.to = QLineEdit(to)
        f.addRow("To", self.to)
        self.cc = QLineEdit(cc)
        f.addRow("Cc", self.cc)
        self.bcc = QLineEdit()
        self.bcc.setPlaceholderText(_t("Bcc: the others do not see these addresses"))
        f.addRow("Bcc", self.bcc)
        self.subject = QLineEdit(subject)
        f.addRow("Subject", self.subject)
        self.body = QPlainTextEdit()
        a = self._acc()
        sig = ("\n\n-- \n" + a.signature) if a is not None and a.signature else ""
        self.body.setPlainText(body if body else sig)
        if body and sig:
            self.body.setPlainText(sig + body)
        f.addRow(self.body)
        self.att = QListWidget()
        self.att.setMaximumHeight(70)
        self.att.setContextMenuPolicy(Qt.CustomContextMenu)
        self.att.customContextMenuRequested.connect(self._att_menu)
        for p in self.tmp_parts:
            self.att.addItem(f"📎 {p['name']}  ({p['size'] // 1024} KB)")
        f.addRow("Attachments", self.att)
        row = QHBoxLayout()
        add = QPushButton(_t("📎 Attach …"))
        add.clicked.connect(self.add_files)
        row.addWidget(add)
        row.addStretch(1)
        self.send_btn = QPushButton(_t("Send"))
        ui.primary(self.send_btn)
        self.send_btn.clicked.connect(self.send)
        row.addWidget(self.send_btn)
        f.addRow(row)
        self.setCentralWidget(w)
        self.setAcceptDrops(True)
        sa = QAction(self)
        sa.setShortcut(QKeySequence("Ctrl+Return"))
        sa.triggered.connect(self.send)
        self.addAction(sa)
        (self.to if not to else self.body).setFocus()
        if not to:
            self.to.setFocus()
        else:
            from PySide6.QtGui import QTextCursor
            self.body.moveCursor(QTextCursor.Start)

    def _acc(self):
        aid = self.frm.currentData()
        return next((a for a in self.win.accounts if a.id == aid), None)

    def add_files(self):
        files, _ = QFileDialog.getOpenFileNames(self, _t("Attach"), os.path.expanduser("~"))
        for p in files:
            self.files.append(p)
            self.att.addItem(f"📎 {os.path.basename(p)}  ({os.path.getsize(p) // 1024} KB)")

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        for u in e.mimeData().urls():
            p = u.toLocalFile()
            if p and os.path.isfile(p):
                self.files.append(p)
                self.att.addItem(f"📎 {os.path.basename(p)}  ({os.path.getsize(p) // 1024} KB)")

    def _att_menu(self, pos):
        it = self.att.itemAt(pos)
        if it is None:
            return
        m = QMenu(self)
        m.addAction(_t("Remove"), lambda: self._remove_att(self.att.row(it)))
        m.exec(self.att.mapToGlobal(pos))

    def _remove_att(self, row):
        n_parts = len(self.tmp_parts)
        if row < n_parts:
            del self.tmp_parts[row]
        else:
            del self.files[row - n_parts]
        self.att.takeItem(row)

    def send(self):
        a = self._acc()
        if a is None:
            return
        if not self.to.text().strip() and not self.cc.text().strip() and not self.bcc.text().strip():
            QMessageBox.information(self, _t("Send"), "Type who gets the mail (To).")
            return
        if not self.subject.text().strip() and QMessageBox.question(self, _t("Send"), "Send without a subject?") \
                != QMessageBox.Yes:
            return
        import tempfile
        paths = list(self.files)
        for p in self.tmp_parts:                        # forwarded attachments
            d = tempfile.mkdtemp(prefix="digonto-mail-")
            fp = os.path.join(d, p["name"])
            with open(fp, "wb") as fh:
                fh.write(p["data"])
            paths.append(fp)
        msg = mm.build(a, self.to.text(), self.subject.text(), self.body.toPlainText(), self.cc.text(),
                       self.bcc.text(), paths, self.reply_msg)
        self.send_btn.setEnabled(False)
        self.send_btn.setText(_t("Sending …"))
        self.win.send_mail(a, msg, self)

    def done(self, err):
        if err:
            self.send_btn.setEnabled(True)
            self.send_btn.setText(_t("Send"))
            QMessageBox.warning(self, _t("Send"), err)
        else:
            self.close()


class EventDialog(QDialog):
    def __init__(self, parent, cals, start, ev=None, cal_name=None):
        super().__init__(parent)
        self.setWindowTitle(_t("Event"))
        self.cals, self.ev = cals, ev
        f = QFormLayout(self)
        self.title = QLineEdit(str(ev.get("SUMMARY", "")) if ev else "")
        self.title.setPlaceholderText(_t("What?"))
        f.addRow("Title", self.title)
        self.cal = QComboBox()
        self.cal.addItems([c.name for c in cals.calendars()])
        if cal_name:
            self.cal.setCurrentText(cal_name)
        f.addRow("Calendar", self.cal)
        self.allday = QCheckBox(_t("All day"))
        f.addRow("", self.allday)
        self.start = QDateTimeEdit()
        self.start.setCalendarPopup(True)
        self.end = QDateTimeEdit()
        self.end.setCalendarPopup(True)
        s0 = start
        e0 = start + dt.timedelta(hours=1)
        if ev is not None:
            s0, allday = calk._aware(ev.decoded("DTSTART"))
            e0 = calk._aware(ev.decoded("DTEND"))[0] if "DTEND" in ev else s0 + dt.timedelta(hours=1)
            self.allday.setChecked(allday)
            if allday:
                e0 -= dt.timedelta(days=1)
        self.start.setDateTime(QDateTime(s0.replace(tzinfo=None)))
        self.end.setDateTime(QDateTime(e0.replace(tzinfo=None)))
        f.addRow("Start", self.start)
        f.addRow("End", self.end)
        self.repeat = QComboBox()
        for label, val in (("Does not repeat", ""), ("Every day", "DAILY"), ("Every week", "WEEKLY"),
                           ("Every month", "MONTHLY"), ("Every year", "YEARLY")):
            self.repeat.addItem(label, val)
        if ev is not None and "RRULE" in ev:
            freq = ev["RRULE"].get("FREQ", [""])[0]
            self.repeat.setCurrentIndex(max(0, self.repeat.findData(freq)))
        f.addRow("Repeat", self.repeat)
        self.alarm = QComboBox()
        for label, val in (("No reminder", None), ("5 minutes before", 5), ("15 minutes before", 15),
                           ("1 hour before", 60), ("1 day before", 1440)):
            self.alarm.addItem(label, val)
        self.alarm.setCurrentIndex(2 if ev is None else 0)
        if ev is not None:
            for a in ev.walk("VALARM"):
                tr = a.decoded("TRIGGER") if "TRIGGER" in a else None
                if isinstance(tr, dt.timedelta):
                    self.alarm.setCurrentIndex(max(0, self.alarm.findData(int(-tr.total_seconds() // 60))))
        f.addRow("Reminder", self.alarm)
        self.where = QLineEdit(str(ev.get("LOCATION", "")) if ev else "")
        f.addRow("Where", self.where)
        self.notes = QPlainTextEdit(str(ev.get("DESCRIPTION", "")) if ev else "")
        self.notes.setMaximumHeight(90)
        f.addRow("Notes", self.notes)
        row = QHBoxLayout()
        if ev is not None:
            rm = QPushButton(_t("Delete"))
            rm.clicked.connect(self._delete)
            row.addWidget(rm)
        row.addStretch(1)
        cancel = QPushButton(_t("Cancel"))
        cancel.clicked.connect(self.reject)
        ok = QPushButton(_t("Save"))
        ui.primary(ok)
        ok.clicked.connect(self._save)
        row.addWidget(cancel)
        row.addWidget(ok)
        f.addRow(row)
        self.allday.toggled.connect(self._allday)
        self._allday(self.allday.isChecked())

    def _allday(self, on):
        fmt = "dd.MM.yyyy" if on else "dd.MM.yyyy HH:mm"
        self.start.setDisplayFormat(fmt)
        self.end.setDisplayFormat(fmt)

    def _save(self):
        s = self.start.dateTime().toPython().replace(tzinfo=calk.LOCAL)
        e = self.end.dateTime().toPython().replace(tzinfo=calk.LOCAL)
        if self.allday.isChecked():
            e = e + dt.timedelta(days=1)
        self.cals.save_event(self.cal.currentText(), self.title.text().strip(), s, e, self.allday.isChecked(),
                             self.where.text().strip(), self.notes.toPlainText(), self.repeat.currentData(),
                             self.alarm.currentData(), uid=str(self.ev["UID"]) if self.ev is not None else None)
        self.accept()

    def _delete(self):
        if QMessageBox.question(self, _t("Event"), "Delete this event" + (" (every time it repeats)" if "RRULE" in
                                                                       self.ev else "") + "?") == QMessageBox.Yes:
            self.cals.delete_event(str(self.ev["UID"]))
            self.accept()


class MonthView(QWidget):
    """a month: each day with its events; click a day, double-click to add"""
    picked = Signal(object)
    add = Signal(object)

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.month = dt.date.today().replace(day=1)
        self.sel = dt.date.today()
        self.setMinimumHeight(380)

    def days(self):
        first = self.month - dt.timedelta(days=self.month.weekday())
        return [first + dt.timedelta(days=i) for i in range(42)]

    def cell(self, i):
        w, h = self.width() / 7, (self.height() - 24) / 6
        return (i % 7) * w, 24 + (i // 7) * h, w, h

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        days = self.days()
        start = dt.datetime.combine(days[0], dt.time(), calk.LOCAL)
        occ = self.win.cals.occurrences(start, start + dt.timedelta(days=42))
        w = self.width() / 7
        p.setPen(QColor("#B9A9CC"))
        for k, name in enumerate(["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]):
            p.drawText(int(k * w + 6), 16, name)
        f = p.font()
        small = QFont(f)
        small.setPixelSize(11)
        for i, d in enumerate(days):
            x, y, cw, ch = self.cell(i)
            inside = d.month == self.month.month
            p.setPen(QPen(QColor(255, 255, 255, 30)))
            p.setBrush(QColor(255, 255, 255, 18 if inside else 6))
            if d == self.sel:
                p.setBrush(QColor(216, 69, 106, 70))
            p.drawRoundedRect(int(x + 2), int(y + 2), int(cw - 4), int(ch - 4), 8, 8)
            p.setPen(QColor("#FFFFFF" if inside else "#7E6E92"))
            if d == dt.date.today():
                p.setBrush(QColor("#D8456A"))
                p.setPen(Qt.NoPen)
                p.drawEllipse(int(x + 6), int(y + 5), 22, 20)
                p.setPen(QColor("#FFFFFF"))
            p.setFont(f)
            p.drawText(int(x + 10), int(y + 20), str(d.day))
            p.setFont(small)
            row = 0
            for s, e, allday, cf, ev in occ:
                if not (s.date() <= d < (e - dt.timedelta(seconds=1)).date() + dt.timedelta(days=1)):
                    continue
                ty = y + 26 + row * 15
                if ty > y + ch - 14:
                    p.setPen(QColor("#B9A9CC"))
                    p.drawText(int(x + 8), int(y + ch - 6), "…")
                    break
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(cf.colour))
                p.drawRoundedRect(int(x + 6), int(ty), int(cw - 12), 13, 4, 4)
                p.setPen(QColor("#FFFFFF"))
                label = ("" if allday else s.strftime("%H:%M ")) + str(ev.get("SUMMARY", ""))
                p.drawText(int(x + 10), int(ty + 10), p.fontMetrics().elidedText(label, Qt.ElideRight,
                                                                                 int(cw - 20)))
                row += 1
        p.end()

    def _day_at(self, pos):
        w, h = self.width() / 7, (self.height() - 24) / 6
        if pos.y() < 24:
            return None
        i = int((pos.y() - 24) // h) * 7 + int(pos.x() // w)
        return self.days()[i] if 0 <= i < 42 else None

    def mousePressEvent(self, e):
        d = self._day_at(e.position())
        if d:
            self.sel = d
            self.update()
            self.picked.emit(d)

    def mouseDoubleClickEvent(self, e):
        d = self._day_at(e.position())
        if d:
            self.add.emit(d)

    def move_month(self, k):
        m = self.month.month - 1 + k
        self.month = dt.date(self.month.year + m // 12, m % 12 + 1, 1)
        self.update()


# -------------------------------------------------------------------------------------------------- main --
class Main(QMainWindow):
    def __init__(self):
        super().__init__()
        self.icon = ui.app_icon(HERE, SLUG)
        self.setWindowIcon(self.icon)
        self.setWindowTitle(APP_NAME)
        self.store = st.Store()
        self.accounts = accs.load()
        self.br = Bridge()
        self.br.synced.connect(self._synced)
        self.br.failed.connect(self._failed)
        self.br.opened.connect(self._opened)
        self.br.sent.connect(self._sent)
        self.br.status.connect(lambda t: self.state.setText(t))
        self.workers = {}
        self.composers = []
        self.cur = None                     # (account id, folder)
        self.open_msg = None                # (acc, folder, uid, parsed message)
        self.allow_pics = set()
        self.cals = calk.Calendars(settings().value("calfolder") or None)
        self.reminded = set()
        # ---- left
        self.nav = QTreeWidget()
        self.nav.setHeaderHidden(True)
        self.nav.setIndentation(14)
        self.nav.setMaximumWidth(260)
        self.nav.currentItemChanged.connect(self._nav_pick)
        self.nav.setContextMenuPolicy(Qt.CustomContextMenu)
        self.nav.customContextMenuRequested.connect(self._nav_menu)
        write = QPushButton(_t("✉  Write"))
        ui.primary(write)
        write.clicked.connect(lambda: self.compose())
        addacc = QPushButton(_t("+ Account"))
        addacc.clicked.connect(self.add_account)
        lv = QVBoxLayout()
        lv.setContentsMargins(8, 8, 0, 8)
        lv.addWidget(write)
        lv.addWidget(self.nav, 1)
        lv.addWidget(addacc)
        left = QWidget()
        left.setLayout(lv)
        left.setMaximumWidth(270)
        # ---- mail page
        self.search = QLineEdit()
        self.search.setPlaceholderText(_t("Search mail … (Ctrl+F)"))
        self.search.textChanged.connect(lambda _t: self.fill_list())
        self.list = QTreeWidget()
        self.list.setHeaderLabels(["", "From", "Subject", "Date"])
        self.list.setRootIsDecorated(False)
        self.list.setUniformRowHeights(True)
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.list.setColumnWidth(0, 28)
        self.list.setColumnWidth(1, 180)
        self.list.setColumnWidth(2, 300)
        from PySide6.QtWidgets import QHeaderView
        hv = self.list.header()
        hv.setStretchLastSection(False)
        hv.setSectionResizeMode(2, QHeaderView.Stretch)
        hv.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.list.currentItemChanged.connect(self._list_pick)
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._list_menu)
        lw = QWidget()
        lvv = QVBoxLayout(lw)
        lvv.setContentsMargins(0, 8, 0, 0)
        lvv.addWidget(self.search)
        lvv.addWidget(self.list, 1)
        # reader
        self.r_subject = QLabel()
        self.r_subject.setWordWrap(True)
        self.r_subject.setStyleSheet("font-size:18px; font-weight:700;")
        self.r_from = QLabel()
        self.r_from.setWordWrap(True)
        self.r_from.setTextInteractionFlags(Qt.TextSelectableByMouse)
        tb = QHBoxLayout()
        for text, fn in (("↩ Reply", lambda: self.reply(False)), ("↩↩ Reply all", lambda: self.reply(True)),
                         ("➜ Forward", self.forward), ("🗄 Archive", self.archive), ("🗑 Delete", self.delete),
                         ("● Unread", self.mark_unread), ("⭐", self.star)):
            b = QToolButton()
            b.setText(text)
            b.clicked.connect(fn)
            tb.addWidget(b)
        tb.addStretch(1)
        self.pics_bar = QWidget()
        pb = QHBoxLayout(self.pics_bar)
        pb.setContentsMargins(0, 0, 0, 0)
        self.pics_lab = QLabel()
        pb.addWidget(self.pics_lab)
        sp = QPushButton(_t("Show pictures"))
        sp.clicked.connect(self.show_pictures)
        pb.addWidget(sp)
        pb.addStretch(1)
        self.att_bar = QWidget()
        self.att_lay = QHBoxLayout(self.att_bar)
        self.att_lay.setContentsMargins(0, 0, 0, 0)
        self.view = QTextBrowser()
        self.view.setOpenLinks(False)
        self.view.anchorClicked.connect(self._link)
        rw = QWidget()
        rv = QVBoxLayout(rw)
        rv.setContentsMargins(6, 8, 8, 8)
        rv.addWidget(self.r_subject)
        rv.addWidget(self.r_from)
        rv.addLayout(tb)
        rv.addWidget(self.pics_bar)
        rv.addWidget(self.att_bar)
        rv.addWidget(self.view, 1)
        self.reader = QStackedWidget()
        empty = QLabel(_t("Choose a mail on the left."))
        empty.setAlignment(Qt.AlignCenter)
        self.reader.addWidget(empty)
        self.reader.addWidget(rw)
        mail = QSplitter(Qt.Horizontal)
        mail.addWidget(lw)
        mail.addWidget(self.reader)
        mail.setSizes([520, 600])
        # ---- calendar page
        cal = QWidget()
        cv = QVBoxLayout(cal)
        ch = QHBoxLayout()
        prev = QPushButton("◀")
        prev.clicked.connect(lambda: self._month(-1))
        nxt = QPushButton("▶")
        nxt.clicked.connect(lambda: self._month(1))
        today = QPushButton(_t("Today"))
        today.clicked.connect(self._today)
        self.month_lab = QLabel()
        self.month_lab.setStyleSheet("font-size:18px; font-weight:700;")
        newev = QPushButton(_t("+ Event"))
        ui.primary(newev)
        newev.clicked.connect(lambda: self.new_event(self.month.sel))
        newcal = QPushButton(_t("+ Calendar"))
        newcal.clicked.connect(self.new_calendar)
        for w in (prev, today, nxt, self.month_lab):
            ch.addWidget(w)
        ch.addStretch(1)
        ch.addWidget(newcal)
        ch.addWidget(newev)
        cv.addLayout(ch)
        self.month = MonthView(self)
        self.month.picked.connect(self._day_picked)
        self.month.add.connect(self.new_event)
        self.day_list = QListWidget()
        self.day_list.setMaximumHeight(170)
        self.day_list.itemDoubleClicked.connect(self._edit_event)
        cv.addWidget(self.month, 1)
        cv.addWidget(self.day_list)
        # ---- tasks page
        tasks = QWidget()
        tv = QVBoxLayout(tasks)
        tr = QHBoxLayout()
        self.task_new = QLineEdit()
        self.task_new.setPlaceholderText(_t("New task … (Enter)"))
        self.task_new.returnPressed.connect(self.add_task)
        self.task_due = QDateEdit(QDate.currentDate())
        self.task_due.setCalendarPopup(True)
        self.task_has_due = QCheckBox(_t("due"))
        tr.addWidget(self.task_new, 1)
        tr.addWidget(self.task_has_due)
        tr.addWidget(self.task_due)
        tv.addLayout(tr)
        self.task_list = QListWidget()
        self.task_list.itemChanged.connect(self._task_ticked)
        self.task_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.task_list.customContextMenuRequested.connect(self._task_menu)
        tv.addWidget(self.task_list, 1)
        self.show_done = QCheckBox(_t("Show done tasks"))
        self.show_done.toggled.connect(lambda _s: self.fill_tasks())
        tv.addWidget(self.show_done)
        # ---- pages
        self.pages = QStackedWidget()
        welcome = QWidget()
        wv = QVBoxLayout(welcome)
        wv.addStretch(1)
        wl = QLabel("<h2>Welcome to Digonto Mail</h2><p>Add your e-mail account to start. GMX, WEB.DE, Telekom, "
                    "mailbox.org, Posteo, iCloud, Yahoo and Gmail (with an app password) are set up by themselves."
                    "</p><p>Your calendar and tasks work right away - on the left.</p>")
        wl.setWordWrap(True)
        wl.setAlignment(Qt.AlignCenter)
        wv.addWidget(wl)
        wb = QPushButton(_t("+ Add an e-mail account"))
        ui.primary(wb)
        wb.clicked.connect(self.add_account)
        wv.addWidget(wb, 0, Qt.AlignCenter)
        wv.addStretch(2)
        for p in (welcome, mail, cal, tasks):
            self.pages.addWidget(p)
        body = QSplitter(Qt.Horizontal)
        body.addWidget(left)
        body.addWidget(self.pages)
        body.setStretchFactor(1, 1)
        body.setSizes([240, 1100])
        self.state = QLabel("")
        self.state.setStyleSheet("color:#B9A9CC; font-size:11px; padding: 2px 10px;")
        central = QWidget()
        cl = QVBoxLayout(central)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        self.header = ui.make_header(APP_NAME, "E-mail, calendar and tasks", self.icon, self.about)
        cl.addWidget(self.header)
        cl.addWidget(body, 1)
        cl.addWidget(self.state)
        self.setCentralWidget(central)
        self.build_menu()
        self.resize(1360, 840)
        geo = settings().value("geometry")
        if geo:
            try:
                self.restoreGeometry(geo)
            except Exception:  # noqa: BLE001
                pass
        self.tray = None
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(self.icon, self)
            self.tray.setToolTip(APP_NAME)
            self.tray.activated.connect(lambda *_: (self.showNormal(), self.raise_(), self.activateWindow()))
            self.tray.show()
        self.fill_nav()
        for a in self.accounts:
            self.start_worker(a)
        self.sync_timer = QTimer(self, interval=SYNC_EVERY, timeout=self.sync_all)
        self.sync_timer.start()
        self.remind_timer = QTimer(self, interval=30000, timeout=self.check_reminders)
        self.remind_timer.start()
        QTimer.singleShot(500, self.sync_all)
        self._month(0)

    # ---- menus
    def build_menu(self):
        mb = self.menuBar()

        def act(menu, text, fn, sc=None):
            a = QAction(text, self)
            if sc:
                a.setShortcut(QKeySequence(sc))
            a.triggered.connect(fn)
            menu.addAction(a)
            return a
        fm = mb.addMenu(_t("File"))
        act(fm, "Write a mail", lambda: self.compose(), "Ctrl+N")
        act(fm, "Get mail now", self.sync_all, "F5")
        fm.addSeparator()
        act(fm, "Add an e-mail account …", self.add_account)
        act(fm, "Calendar folder …", self.choose_cal_folder)
        act(fm, "Import calendar (.ics) …", self.import_ics_file)
        fm.addSeparator()
        act(fm, "Exit", self.close, "Ctrl+Q")
        mm_ = mb.addMenu(_t("Message"))
        act(mm_, "Reply", lambda: self.reply(False), "Ctrl+R")
        act(mm_, "Reply all", lambda: self.reply(True), "Ctrl+Shift+R")
        act(mm_, "Forward", self.forward, "Ctrl+L")
        act(mm_, "Archive", self.archive, "A")
        act(mm_, "Delete", self.delete, "Delete")
        act(mm_, "Mark as unread", self.mark_unread, "U")
        act(mm_, "Star", self.star, "S")
        act(mm_, "Find", lambda: (self.search.setFocus(), self.search.selectAll()), "Ctrl+F")
        vm = mb.addMenu(_t("Go"))
        act(vm, "Mail", lambda: self._goto("mail"), "Ctrl+1")
        act(vm, "Calendar", lambda: self._goto("calendar"), "Ctrl+2")
        act(vm, "Tasks", lambda: self._goto("tasks"), "Ctrl+3")
        ui.install_help_menu(self, APP_NAME, self.about)

    def about(self):
        html = ("<p>E-mail (IMAP / SMTP), calendar and tasks in one app. Mail is kept on this computer too, so you "
                "can read and search it offline. Pictures from the internet are blocked until you allow them "
                "(no tracking). Passwords are kept in the system's password safe.</p><p>Calendar and tasks are "
                "standard .ics files in a folder you choose - every calendar program reads them, and Digonto Sync "
                "keeps them the same everywhere.</p>")
        fr = getattr(ui, "_dg_frame", None)
        if fr is not None and hasattr(fr, "about_window"):
            fr.about_window(self, APP_NAME, VERSION, html, self.icon)
        else:
            QMessageBox.about(self, f"About {APP_NAME}", f"<h3>{APP_NAME} {VERSION}</h3>" + html)

    # ---- accounts / workers
    def ask_password(self, acc):
        pw, ok = QInputDialog.getText(self, APP_NAME, f"Password for {acc.email}:", QLineEdit.Password)
        if ok and pw:
            accs.set_password(acc, pw, remember=False)
            return True
        return False

    def start_worker(self, acc):
        if acc.id not in self.workers:
            self.workers[acc.id] = Worker(acc, self.store, self.br, self.ask_password)

    def add_account(self, acc=None):
        d = AccountDialog(self, acc if isinstance(acc, accs.Account) else None)
        if d.exec() != QDialog.Accepted or d.result_acc is None:
            return
        a = d.result_acc
        if all(x.id != a.id for x in self.accounts):
            self.accounts.append(a)
        accs.save(self.accounts)
        w = self.workers.pop(a.id, None)
        if w:
            w.stop()
        self.start_worker(a)
        self.fill_nav()
        self.workers[a.id].do("sync")

    def remove_account(self, acc):
        if QMessageBox.question(self, APP_NAME, f"Remove {acc.email} from Digonto Mail? (The mail stays on the "
                                "server.)") != QMessageBox.Yes:
            return
        w = self.workers.pop(acc.id, None)
        if w:
            w.stop()
        self.accounts = [a for a in self.accounts if a.id != acc.id]
        accs.save(self.accounts)
        accs.forget_password(acc)
        self.store.forget_account(acc.id)
        self.fill_nav()

    def sync_all(self):
        for a in self.accounts:
            if accs.get_password(a) is None and not self.ask_password(a):
                continue
            self.start_worker(a)
            self.workers[a.id].do("sync", self.cur[1] if self.cur and self.cur[0] == a.id else None)

    def _synced(self, aid, _msg):
        self.state.setText(time.strftime("Up to date (%H:%M)"))
        unread_before = getattr(self, "_unread", {})
        self.fill_nav(keep=True)
        if self.cur and self.cur[0] == aid:
            self.fill_list(keep=True)
        unread = {r["acc"]: r["unread"] for r in self.store.q("SELECT acc, unread FROM folders WHERE role='inbox'")}
        for a, n in unread.items():
            if n > unread_before.get(a, n) and self.tray is not None and not self.isActiveWindow():
                self.tray.showMessage(APP_NAME, f"{n - unread_before.get(a, n)} new mail", self.icon, 6000)
        self._unread = unread

    def _failed(self, aid, text):
        acc = next((a for a in self.accounts if a.id == aid), None)
        if text == "NOPASSWORD" and acc is not None:
            if self.ask_password(acc):
                self.workers[aid].do("sync")
            return
        self.state.setText(f"⚠ {acc.email if acc else ''}: {text}")

    # ---- navigation
    def fill_nav(self, keep=False):
        cur = self.nav.currentItem().data(0, Qt.UserRole) if keep and self.nav.currentItem() else None
        self.nav.blockSignals(True)
        self.nav.clear()
        sel = None
        for a in self.accounts:
            top = QTreeWidgetItem([a.email])
            top.setData(0, Qt.UserRole, ("account", a.id))
            f = top.font(0)
            f.setBold(True)
            top.setFont(0, f)
            self.nav.addTopLevelItem(top)
            for row in self.store.folders(a.id):
                name, role, unread = row["name"], row["role"], row["unread"] or 0
                label = ROLE_ICON.get(role, "📁") + "  " + net.label(name).split("/")[-1].split(".")[-1]
                if role == "inbox":
                    label = "📥  Inbox"
                it = QTreeWidgetItem([label + (f"   {unread}" if unread and role not in ("trash", "junk", "sent")
                                               else "")])
                it.setData(0, Qt.UserRole, ("folder", a.id, name))
                if unread and role not in ("trash", "junk", "sent"):
                    fb = it.font(0)
                    fb.setBold(True)
                    it.setFont(0, fb)
                top.addChild(it)
                if cur == ("folder", a.id, name) or (cur is None and sel is None and role == "inbox"):
                    sel = it
            top.setExpanded(True)
        for label, key in (("📅  Calendar", "calendar"), ("✅  Tasks", "tasks")):
            it = QTreeWidgetItem([label])
            it.setData(0, Qt.UserRole, (key,))
            self.nav.addTopLevelItem(it)
            if cur == (key,):
                sel = it
        self.nav.blockSignals(False)
        if sel is not None:
            self.nav.setCurrentItem(sel)
            if not keep:
                self._nav_pick(sel)
        elif not keep:
            self.pages.setCurrentIndex(0 if not self.accounts else 1)

    def _goto(self, key):
        for i in range(self.nav.topLevelItemCount()):
            it = self.nav.topLevelItem(i)
            if it.data(0, Qt.UserRole) == (key,):
                self.nav.setCurrentItem(it)
                return
        if key == "mail" and self.accounts:
            top = self.nav.topLevelItem(0)
            if top.childCount():
                self.nav.setCurrentItem(top.child(0))

    def _nav_pick(self, it, _prev=None):
        if it is None:
            return
        d = it.data(0, Qt.UserRole)
        if d[0] == "folder":
            self.cur = (d[1], d[2])
            self.pages.setCurrentIndex(1)
            self.fill_list()
        elif d[0] == "calendar":
            self.pages.setCurrentIndex(2)
            self._day_picked(self.month.sel)
        elif d[0] == "tasks":
            self.pages.setCurrentIndex(3)
            self.fill_tasks()
        elif d[0] == "account" and it.childCount():
            self.nav.setCurrentItem(it.child(0))

    def _nav_menu(self, pos):
        it = self.nav.itemAt(pos)
        if it is None:
            return
        d = it.data(0, Qt.UserRole)
        if d[0] not in ("account", "folder"):
            return
        acc = next((a for a in self.accounts if a.id == d[1]), None)
        if acc is None:
            return
        m = QMenu(self)
        m.addAction(_t("Get mail now"), lambda: self.workers[acc.id].do("sync"))
        m.addAction(_t("Account settings …"), lambda: self.add_account(acc))
        m.addAction(_t("Remove this account …"), lambda: self.remove_account(acc))
        m.exec(self.nav.mapToGlobal(pos))

    # ---- list
    def fill_list(self, keep=False):
        if not self.cur:
            return
        aid, folder = self.cur
        keep_uid = self.list.currentItem().data(0, Qt.UserRole) if keep and self.list.currentItem() else None
        rows = self.store.messages(aid, folder, self.search.text().strip())
        self.list.blockSignals(True)
        self.list.clear()
        sel = None
        sent = (self.store.folder_role(aid, "sent") == folder)
        for r in rows:
            who = mm.nice_addr(r["recipients"] if sent else r["sender"])
            it = QTreeWidgetItem(["⭐" if r["flagged"] else ("📎" if r["attach"] else ""), who,
                                  r["subject"] or "(no subject)", when(r["date"])])
            it.setData(0, Qt.UserRole, r["uid"])
            it.setToolTip(2, r["snippet"] or "")
            if not r["seen"]:
                for col in range(4):
                    f = it.font(col)
                    f.setBold(True)
                    it.setFont(col, f)
            self.list.addTopLevelItem(it)
            if r["uid"] == keep_uid:
                sel = it
        self.list.blockSignals(False)
        if sel is not None:
            self.list.setCurrentItem(sel)

    def _list_pick(self, it, _prev=None):
        if it is None or not self.cur:
            return
        aid, folder = self.cur
        uid = it.data(0, Qt.UserRole)
        self.r_subject.setText(it.text(2))
        self.r_from.setText(_t("Loading …"))
        self.view.setHtml("")
        self.reader.setCurrentIndex(1)
        self.workers[aid].do("open", folder, uid)
        row = self.store.q("SELECT seen FROM messages WHERE acc=? AND folder=? AND uid=?", (aid, folder, uid))
        if row and not row[0]["seen"]:
            self.store.set_flags(aid, folder, uid, seen=True)
            self.workers[aid].do("flag", folder, uid, "\\Seen", True)
            for col in range(4):
                f = it.font(col)
                f.setBold(False)
                it.setFont(col, f)
            QTimer.singleShot(300, lambda: (self.store.count(aid, folder), self.fill_nav(keep=True)))

    def _opened(self, aid, folder, uid, raw):
        cur = self.list.currentItem()
        if not self.cur or self.cur != (aid, folder) or cur is None or cur.data(0, Qt.UserRole) != uid:
            return
        msg = mm.parse(raw)
        self.open_msg = (aid, folder, uid, msg)
        self.r_subject.setText(mm.decode_header(str(msg.get("Subject", ""))) or "(no subject)")
        to = mm.nice_addr(str(msg.get("To", "")))
        cc = mm.nice_addr(str(msg.get("Cc", "")))
        self.r_from.setText(f"<b>{_esc(str(msg.get('From', '')))}</b><br>to {_esc(to)}" +
                            (f", cc {_esc(cc)}" if cc else "") + f"<br><span style='color:#B9A9CC'>"
                            f"{_esc(str(msg.get('Date', '')))}</span>")
        h, t, atts, inline = mm.parts(msg)
        key = (aid, folder, uid)
        if h:
            safe, blocked = mm.safe_html(h, inline, allow_remote=key in self.allow_pics)
            self.view.setHtml(safe)
        else:
            blocked = 0
            self.view.setHtml(mm.text_to_html(t))
        self.pics_bar.setVisible(bool(blocked))
        self.pics_lab.setText(f"🛡 {blocked} picture(s) from the internet are blocked (they can tell the sender you "
                              "read the mail).")
        while self.att_lay.count():
            w = self.att_lay.takeAt(0).widget()
            if w:
                w.deleteLater()
        for a in atts:
            b = QToolButton()
            b.setText(f"📎 {a['name']} ({max(1, a['size'] // 1024)} KB)")
            m = QMenu(b)
            m.addAction(_t("Open"), lambda a=a: self.open_attachment(a))
            m.addAction(_t("Save as …"), lambda a=a: self.save_attachment(a))
            if a["name"].lower().endswith(".ics") or a["mime"] == "text/calendar":
                m.addAction(_t("Add to my calendar"), lambda a=a: self.add_invite(a))
            b.setMenu(m)
            b.setPopupMode(QToolButton.InstantPopup)
            self.att_lay.addWidget(b)
        self.att_lay.addStretch(1)
        self.att_bar.setVisible(bool(atts))

    def show_pictures(self):
        if self.open_msg:
            aid, folder, uid, _m = self.open_msg
            self.allow_pics.add((aid, folder, uid))
            self.workers[aid].do("open", folder, uid)

    def _link(self, url):
        if url.scheme() in ("http", "https", "mailto"):
            if url.scheme() == "mailto":
                self.compose(to=url.path())
            else:
                QDesktopServices.openUrl(url)

    def open_attachment(self, a):
        import tempfile
        d = tempfile.mkdtemp(prefix="digonto-mail-")
        p = os.path.join(d, os.path.basename(a["name"]))
        with open(p, "wb") as f:
            f.write(a["data"])
        QDesktopServices.openUrl(QUrl.fromLocalFile(p))

    def save_attachment(self, a):
        p, _ = QFileDialog.getSaveFileName(self, _t("Save attachment"), os.path.join(os.path.expanduser("~"), a["name"]))
        if p:
            with open(p, "wb") as f:
                f.write(a["data"])

    def add_invite(self, a):
        names = [c.name for c in self.cals.calendars()]
        name, ok = QInputDialog.getItem(self, _t("Add to calendar"), "Calendar:", names, 0, False)
        if ok:
            n = self.cals.import_ics(a["data"], name)
            self.month.update()
            self.state.setText(f"{n} event(s) added to {name}")

    def _list_menu(self, pos):
        if self.list.itemAt(pos) is None:
            return
        m = QMenu(self)
        m.addAction(_t("Reply"), lambda: self.reply(False))
        m.addAction(_t("Forward"), self.forward)
        m.addAction(_t("Mark as unread"), self.mark_unread)
        m.addAction(_t("Star"), self.star)
        move = m.addMenu(_t("Move to"))
        aid = self.cur[0]
        for row in self.store.folders(aid):
            move.addAction(net.label(row["name"]), lambda n=row["name"]: self.move_to(n))
        m.addAction(_t("Archive"), self.archive)
        m.addAction(_t("Delete"), self.delete)
        m.exec(self.list.viewport().mapToGlobal(pos))

    def _sel_uid(self):
        it = self.list.currentItem()
        return it.data(0, Qt.UserRole) if it is not None and self.cur else None

    def move_to(self, target):
        uid = self._sel_uid()
        if uid is None:
            return
        aid, folder = self.cur
        if target == folder:
            return
        self.store.remove(aid, folder, [uid])
        self.fill_list()
        self.reader.setCurrentIndex(0)
        self.workers[aid].do("move", folder, uid, target)

    def archive(self):
        if not self.cur:
            return
        target = self.store.folder_role(self.cur[0], "archive")
        if target is None:
            QMessageBox.information(self, APP_NAME, "This account has no Archive folder.")
            return
        self.move_to(target)

    def delete(self):
        uid = self._sel_uid()
        if uid is None:
            return
        aid, folder = self.cur
        trash = self.store.folder_role(aid, "trash")
        if trash and folder != trash:
            self.move_to(trash)
        elif QMessageBox.question(self, APP_NAME, "Delete this mail for good?") == QMessageBox.Yes:
            self.store.remove(aid, folder, [uid])
            self.fill_list()
            self.reader.setCurrentIndex(0)
            self.workers[aid].do("delete", folder, uid)

    def mark_unread(self):
        uid = self._sel_uid()
        if uid is not None:
            aid, folder = self.cur
            self.store.set_flags(aid, folder, uid, seen=False)
            self.workers[aid].do("flag", folder, uid, "\\Seen", False)
            self.store.count(aid, folder)
            self.fill_list(keep=True)
            self.fill_nav(keep=True)

    def star(self):
        uid = self._sel_uid()
        if uid is not None:
            aid, folder = self.cur
            row = self.store.q("SELECT flagged FROM messages WHERE acc=? AND folder=? AND uid=?", (aid, folder, uid))
            on = not (row and row[0]["flagged"])
            self.store.set_flags(aid, folder, uid, flagged=on)
            self.workers[aid].do("flag", folder, uid, "\\Flagged", on)
            self.fill_list(keep=True)

    # ---- writing
    def compose(self, acc=None, **kw):
        if not self.accounts:
            self.add_account()
            if not self.accounts:
                return
        if acc is None and self.cur:
            acc = next((a for a in self.accounts if a.id == self.cur[0]), None)
        c = Compose(self, acc, **kw)
        self.composers.append(c)
        c.show()
        return c

    def reply(self, all_=False):
        if not self.open_msg:
            return
        aid, _f, _u, msg = self.open_msg
        acc = next((a for a in self.accounts if a.id == aid), None)
        to, cc, subj, body = mm.reply_text(msg, all_, acc.email if acc else "")
        self.compose(acc, to=to, cc=cc, subject=subj, body=body, reply_msg=msg)

    def forward(self):
        if not self.open_msg:
            return
        aid, _f, _u, msg = self.open_msg
        acc = next((a for a in self.accounts if a.id == aid), None)
        subj, body, atts = mm.forward_text(msg)
        self.compose(acc, subject=subj, body=body, attach_parts=atts)

    def send_mail(self, acc, msg, composer):
        if accs.get_password(acc) is None and not self.ask_password(acc):
            composer.done("No password.")
            return
        self._sending = getattr(self, "_sending", {})
        self._sending.setdefault(acc.id, []).append(composer)
        self.start_worker(acc)
        self.workers[acc.id].do("send", msg)

    def _sent(self, aid, err):
        c = self._sending.get(aid, []).pop(0) if getattr(self, "_sending", {}).get(aid) else None
        if c is not None:
            c.done(err)
        if not err:
            self.state.setText(_t("Sent ✓"))

    # ---- calendar
    def _month(self, k):
        self.month.move_month(k)
        self.month_lab.setText(self.month.month.strftime("%B %Y"))

    def _today(self):
        self.month.month = dt.date.today().replace(day=1)
        self.month.sel = dt.date.today()
        self._month(0)
        self._day_picked(self.month.sel)

    def _day_picked(self, d):
        s = dt.datetime.combine(d, dt.time(), calk.LOCAL)
        self.day_list.clear()
        for s0, e0, allday, cf, ev in self.cals.occurrences(s, s + dt.timedelta(days=1)):
            label = ("All day" if allday else f"{s0.strftime('%H:%M')} - {e0.strftime('%H:%M')}") + \
                f"   {ev.get('SUMMARY', '')}" + (f"   📍 {ev.get('LOCATION')}" if ev.get("LOCATION") else "") + \
                f"   ({cf.name})"
            it = QListWidgetItem(label)
            it.setData(Qt.UserRole, (cf.name, str(ev["UID"])))
            it.setForeground(QColor(cf.colour).lighter(150))
            self.day_list.addItem(it)
        if not self.day_list.count():
            self.day_list.addItem(d.strftime("%A, %d %B: nothing planned - double-click a day to add an event"))

    def new_event(self, d):
        start = dt.datetime.combine(d, dt.time(9, 0), calk.LOCAL)
        if d == dt.date.today():
            n = dt.datetime.now(calk.LOCAL)
            start = n.replace(minute=0, second=0, microsecond=0) + dt.timedelta(hours=1)
        if EventDialog(self, self.cals, start).exec() == QDialog.Accepted:
            self.month.update()
            self._day_picked(self.month.sel)

    def _edit_event(self, it):
        data = it.data(Qt.UserRole)
        if not data:
            return
        name, uid = data
        cf = self.cals.by_name(name)
        ev = next((e for e in cf.events() if str(e["UID"]) == uid), None)
        if ev is not None and EventDialog(self, self.cals, dt.datetime.now(calk.LOCAL), ev, name).exec() == \
                QDialog.Accepted:
            self.cals.reload()
            self.month.update()
            self._day_picked(self.month.sel)

    def new_calendar(self):
        name, ok = QInputDialog.getText(self, _t("New calendar"), "Name (e.g. Work, Family):")
        if ok and name.strip():
            self.cals.add_calendar(name)
            self.month.update()

    def choose_cal_folder(self):
        d = QFileDialog.getExistingDirectory(self, _t("Calendar folder"), self.cals.folder)
        if d:
            settings().setValue("calfolder", d)
            self.cals = calk.Calendars(d)
            self.month.update()
            self.fill_tasks()

    def import_ics_file(self):
        f, _ = QFileDialog.getOpenFileName(self, _t("Import calendar"), os.path.expanduser("~"), "Calendar (*.ics)")
        if f:
            names = [c.name for c in self.cals.calendars()]
            name, ok = QInputDialog.getItem(self, _t("Import"), "Into calendar:", names, 0, False)
            if ok:
                with open(f, "rb") as fh:
                    n = self.cals.import_ics(fh.read(), name)
                self.month.update()
                self.state.setText(f"{n} event(s) imported")

    def check_reminders(self):
        now = dt.datetime.now(calk.LOCAL)
        for whenr, title, start in self.cals.reminders(now - dt.timedelta(seconds=45), now + dt.timedelta(seconds=1)):
            key = (title, start)
            if key in self.reminded:
                continue
            self.reminded.add(key)
            text = f"{title} - {start.strftime('%H:%M')}"
            if self.tray is not None:
                self.tray.showMessage("Reminder", text, self.icon, 15000)
            else:
                QMessageBox.information(self, _t("Reminder"), text)

    # ---- tasks
    def fill_tasks(self):
        self.task_list.blockSignals(True)
        self.task_list.clear()
        for done in ([False, True] if self.show_done.isChecked() else [False]):
            for t in self.cals.tasks(done):
                due = t.decoded("DUE") if "DUE" in t else None
                label = str(t.get("SUMMARY", ""))
                if due is not None:
                    d = due.date() if isinstance(due, dt.datetime) else due
                    late = (not done) and d < dt.date.today()
                    label += f"   ·   {'⚠ ' if late else ''}{d.strftime('%d.%m.%Y')}"
                it = QListWidgetItem(label)
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(Qt.Checked if done else Qt.Unchecked)
                it.setData(Qt.UserRole, (str(t["UID"]), str(t.get("SUMMARY", "")),
                                         due if due is not None else None))
                self.task_list.addItem(it)
        self.task_list.blockSignals(False)

    def add_task(self):
        title = self.task_new.text().strip()
        if not title:
            return
        due = self.task_due.date().toPython() if self.task_has_due.isChecked() else None
        self.cals.save_task(title, due)
        self.task_new.clear()
        self.fill_tasks()

    def _task_ticked(self, it):
        uid, title, due = it.data(Qt.UserRole)
        self.cals.save_task(title, due, uid=uid, done=it.checkState() == Qt.Checked)
        QTimer.singleShot(0, self.fill_tasks)

    def _task_menu(self, pos):
        it = self.task_list.itemAt(pos)
        if it is None:
            return
        uid = it.data(Qt.UserRole)[0]
        m = QMenu(self)
        m.addAction(_t("Delete task"), lambda: (self.cals.delete_task(uid), self.fill_tasks()))
        m.exec(self.task_list.mapToGlobal(pos))

    def closeEvent(self, e):
        settings().setValue("geometry", self.saveGeometry())
        for w in self.workers.values():
            w.stop()
        super().closeEvent(e)


def _esc(s):
    import html
    return html.escape(s or "")


def main():
    if "--version" in sys.argv:
        print(VERSION)
        return
    ui.mac_app_name(APP_NAME)
    app = QApplication(sys.argv)
    if ui.forward_to_running(SLUG, sys.argv[1:]):
        os._exit(0)
    ui.setup_app(app, APP_NAME, SLUG, ui.app_icon(HERE, SLUG))
    w = Main()
    w.show()

    def _open(p):
        if p.lower().endswith(".ics"):
            names = [c.name for c in w.cals.calendars()]
            name, ok = QInputDialog.getItem(w, _t("Add to calendar"), "Calendar:", names, 0, False)
            if ok:
                with open(p, "rb") as fh:
                    w.cals.import_ics(fh.read(), name)
                w.month.update()
        return w
    for a in sys.argv[1:]:
        if os.path.isfile(a):
            _open(a)
    ui.serve_single(SLUG, w, _open)
    rc = app.exec()
    os._exit(rc)


if __name__ == "__main__":
    main()
