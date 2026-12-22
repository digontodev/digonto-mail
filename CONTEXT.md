# CONTEXT – Digonto Mail

> Read this first. Status and open work: [PROJECT_NOTES.md](PROJECT_NOTES.md), [TODO.md](TODO.md).

## What it is
**Digonto Mail** – e-mail (IMAP/SMTP), calendar and tasks in one app. One of the Digonto (দিগন্ত) programs by Razaur
(GitHub org **digontodev**, digonto.dev). AGPL-3.0-or-later. DigontoOS, Ubuntu 24.04+ / Debian 13+, Windows 10/11
(x64 + ARM), macOS 11+.

## Tech
- Python 3.12 + PySide6; mail with the standard library (imaplib, smtplib, email); keyring; icalendar + dateutil.
- `mailkit/accounts.py` (presets, accounts.json, passwords in keyring), `store.py` (SQLite cache), `net.py` (IMAP
  sync / flags / move / delete, SMTP send), `message.py` (parts, safe HTML, build / reply / forward),
  `calendar.py` (.ics calendars, repeats, reminders, tasks). One worker thread per account (`digonto_mail.Worker`).
- Tests: `tests/test_mail.py` with `tests/fake_servers.py` (a small IMAP4rev1 + SMTP server).

## Rules
- Nothing is published without Razaur's OK; branch + pull request; release only when he asks.
- Never store passwords in our files; never load remote content without the user's click.
