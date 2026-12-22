# Project notes – Digonto Mail

## Status
- 1.0.0 (22 Dec 2026): first version - accounts with presets, IMAP sync into a local cache (newest 500 per main
  folder), reading with safe HTML, reply / forward / archive / delete / star / move, sending with attachments (+ copy
  in Sent), month calendar with repeating events and reminders, several .ics calendars, tasks, invitations.

## Decisions
- Outlook.com / Hotmail: Microsoft allows only OAuth since Sept 2024 -> needs a Digonto app registration in
  Microsoft Entra (free). Gmail works with app passwords; full Google OAuth needs a Google Cloud project + review.
- Calendar = plain .ics files (one per calendar) so Digonto Sync and other calendar apps work with them.
