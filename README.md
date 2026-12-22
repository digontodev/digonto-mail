# Digonto Mail

E-mail, calendar and tasks in one free, offline-friendly app for Linux, Windows and macOS.
Part of the **Digonto** (দিগন্ত) programs · [digonto.dev](https://digonto.dev)

## Mail
- Several accounts (IMAP / SMTP). Set up by themselves: GMX, WEB.DE, Telekom, mailbox.org, Posteo, iCloud, Yahoo,
  Gmail (with an app password), Proton (with Proton Mail Bridge) - any other provider with its server names
- Read and search your mail **offline** (a local copy), reply, reply all, forward (with attachments), archive,
  delete, star, mark unread, move to any folder; attachments: open, save, **invitations into your calendar**
- **No tracking**: pictures from the internet are blocked until you allow them; scripts never run
- Passwords are kept in the system's password safe (Keychain, Windows Credential Manager, Linux keyring)
- New-mail notice in the system tray; `mailto:` links open a new mail
- Outlook.com / Hotmail need Microsoft's sign-in (OAuth): coming in a later version

## Calendar and tasks
- Month view, events with time or all day, repeating (daily, weekly, monthly, yearly), reminders, places, notes
- Several calendars (Personal, Work, Family …), each one standard **.ics** file in a folder you choose - every
  calendar program reads them; put the folder into **Digonto Sync** and every computer has the same calendar
- Tasks with due dates (late ones are marked), done / not done

## Install
Download from [Releases](https://github.com/digontodev/digonto-mail/releases): `.deb` (Linux x64 / ARM),
`.exe` (Windows x64 / ARM), `.dmg` (Mac with Apple chip / Intel).

## Licence
AGPL-3.0-or-later. Mail uses only Python's own imaplib / smtplib; icalendar (BSD) and keyring (MIT).
