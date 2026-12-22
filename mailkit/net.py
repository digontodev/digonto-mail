"""Talking to the mail servers: IMAP (folders, new mail, flags, move, delete) and SMTP (sending).
Only the standard library (imaplib, smtplib, ssl): no extra code between you and your provider."""
import email
import email.policy
import imaplib
import re
import smtplib
import ssl

from . import message as mm
from . import store as st

ROLE_FLAGS = {"\\sent": "sent", "\\drafts": "drafts", "\\trash": "trash", "\\junk": "junk", "\\archive": "archive",
              "\\all": "all", "\\flagged": "starred"}
ROLE_NAMES = {"sent": "sent", "sent items": "sent", "gesendet": "sent", "gesendete objekte": "sent",
              "sent messages": "sent", "drafts": "drafts", "entwürfe": "drafts", "entwurf": "drafts",
              "trash": "trash", "papierkorb": "trash", "deleted items": "trash", "gelöscht": "trash",
              "deleted messages": "trash", "bin": "trash", "junk": "junk", "spam": "junk", "junk e-mail": "junk",
              "archive": "archive", "archiv": "archive"}


class MailError(Exception):
    pass


def connect(acc, password, timeout=40):
    try:
        if acc.imap_ssl:
            c = imaplib.IMAP4_SSL(acc.imap_host, acc.imap_port, ssl_context=ssl.create_default_context(),
                                  timeout=timeout)
        else:
            c = imaplib.IMAP4(acc.imap_host, acc.imap_port, timeout=timeout)
            if "STARTTLS" in c.capabilities:
                c.starttls(ssl.create_default_context())
        c.login(acc.username, password)
        return c
    except imaplib.IMAP4.error as e:
        raise MailError("The server did not accept the sign-in: " + _txt(e)) from e
    except (OSError, ssl.SSLError) as e:
        raise MailError(f"Cannot reach {acc.imap_host}:{acc.imap_port} - {e}") from e


def _txt(e):
    s = str(e)
    m = re.search(r"b'(.*)'", s)
    return m.group(1) if m else s


def _q(name):
    return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _decode_utf7(s):
    """IMAP's modified UTF-7 folder names (Entw&APw-rfe -> Entwürfe)"""
    out, i = "", 0
    while i < len(s):
        if s[i] == "&":
            j = s.index("-", i)
            if j == i + 1:
                out += "&"
            else:
                import base64
                b = s[i + 1:j].replace(",", "/")
                b += "=" * (-len(b) % 4)
                out += base64.b64decode(b).decode("utf-16-be")
            i = j + 1
        else:
            out += s[i]
            i += 1
    return out


def folders(c):
    """-> [(name as on the server, role)]"""
    typ, data = c.list()
    if typ != "OK":
        raise MailError("The folder list did not come.")
    out = []
    for line in data:
        if not line:
            continue
        s = line.decode("utf-8", "replace") if isinstance(line, bytes) else str(line)
        m = re.match(r'\((?P<flags>[^)]*)\)\s+(?P<sep>"[^"]*"|NIL)\s+(?P<name>.+)$', s)
        if not m:
            continue
        flags = m.group("flags").lower()
        if "\\noselect" in flags or "\\nonexistent" in flags:
            continue
        name = m.group("name").strip()
        if name.startswith('"') and name.endswith('"'):
            name = name[1:-1].replace('\\"', '"').replace("\\\\", "\\")
        role = ""
        if name.upper() == "INBOX":
            role = "inbox"
        else:
            for f, r in ROLE_FLAGS.items():
                if f in flags:
                    role = r
            if not role:
                leaf = _decode_utf7(name).split("/")[-1].split(".")[-1].lower()
                role = ROLE_NAMES.get(leaf, "")
        out.append((name, role))
    return out


def label(name):
    return _decode_utf7(name)


HEADER_FIELDS = "FROM TO CC SUBJECT DATE MESSAGE-ID CONTENT-TYPE"


def sync_folder(c, store, acc_id, folder, newest=500, progress=None):
    """new mail, changed flags and deleted mail of one folder -> number of new messages"""
    typ, data = c.select(_q(folder), readonly=True)
    if typ != "OK":
        return 0
    try:
        uv = int(c.untagged_responses.get("UIDVALIDITY", [b"0"])[0])
    except (ValueError, TypeError, IndexError):
        uv = 0
    store.set_uidvalidity(acc_id, folder, uv)
    typ, data = c.uid("SEARCH", None, "ALL")
    server = [int(x) for x in (data[0] or b"").split()] if typ == "OK" else []
    server_set = set(server)
    have = store.uids(acc_id, folder)
    gone = have - server_set
    if gone:
        store.remove(acc_id, folder, gone)
    new = sorted(server_set - have)[-newest:]
    added = 0
    for i in range(0, len(new), 100):
        chunk = new[i:i + 100]
        rows = fetch_headers(c, chunk)
        store.add(acc_id, folder, rows)
        added += len(rows)
        if progress:
            progress(added, len(new))
    # flags of the newest 300 (read on another device, starred …)
    recent = sorted(server_set & (have - gone))[-300:]
    if recent:
        typ, data = c.uid("FETCH", ",".join(map(str, recent)), "(FLAGS)")
        for item in data or []:
            s = item.decode() if isinstance(item, bytes) else (item[0].decode() if isinstance(item, tuple) else "")
            m = re.search(r"UID (\d+)", s)
            fm = re.search(r"FLAGS \(([^)]*)\)", s)
            if m and fm:
                fl = fm.group(1)
                store.set_flags(acc_id, folder, int(m.group(1)), seen="\\Seen" in fl, flagged="\\Flagged" in fl,
                                answered="\\Answered" in fl)
    store.count(acc_id, folder)
    return added


def fetch_headers(c, uids):
    typ, data = c.uid("FETCH", ",".join(map(str, uids)),
                      f"(UID FLAGS RFC822.SIZE BODYSTRUCTURE BODY.PEEK[HEADER.FIELDS ({HEADER_FIELDS})])")
    rows = []
    for item in data or []:
        if not isinstance(item, tuple):
            continue
        meta = item[0].decode("utf-8", "replace")
        m = re.search(r"UID (\d+)", meta)
        if not m:
            continue
        fl = re.search(r"FLAGS \(([^)]*)\)", meta)
        flags = fl.group(1) if fl else ""
        size = re.search(r"RFC822\.SIZE (\d+)", meta)
        h = email.message_from_bytes(item[1], policy=email.policy.default)
        attach = bool(re.search(r'"attachment"|"(application|image|audio|video)" ', meta, re.I)) or \
            "multipart/mixed" in str(h.get("Content-Type", "")).lower()
        rows.append({"uid": int(m.group(1)), "msgid": str(h.get("Message-ID", "")),
                     "subject": mm.decode_header(str(h.get("Subject", ""))), "sender": str(h.get("From", "")),
                     "recipients": str(h.get("To", "")) + (", " + str(h.get("Cc", "")) if h.get("Cc") else ""),
                     "date": st.ts(str(h.get("Date", ""))), "seen": "\\Seen" in flags,
                     "flagged": "\\Flagged" in flags, "answered": "\\Answered" in flags,
                     "size": int(size.group(1)) if size else 0, "attach": attach})
    return rows


def fetch_raw(c, folder, uid):
    typ, _d = c.select(_q(folder), readonly=True)
    if typ != "OK":
        raise MailError("The folder is not there any more.")
    typ, data = c.uid("FETCH", str(uid), "(BODY.PEEK[])")
    for item in data or []:
        if isinstance(item, tuple) and len(item) > 1:
            return item[1]
    raise MailError("The message is not on the server any more.")


def set_flag(c, folder, uid, flag, on=True):
    c.select(_q(folder))
    c.uid("STORE", str(uid), "+FLAGS" if on else "-FLAGS", f"({flag})")


def move(c, folder, uid, target):
    c.select(_q(folder))
    caps = c.capabilities
    if "MOVE" in caps:
        typ, _d = c.uid("MOVE", str(uid), _q(target))
        if typ == "OK":
            return
    typ, _d = c.uid("COPY", str(uid), _q(target))
    if typ != "OK":
        raise MailError("Could not move the message.")
    c.uid("STORE", str(uid), "+FLAGS", "(\\Deleted)")
    if "UIDPLUS" in caps:
        c.uid("EXPUNGE", str(uid))
    else:
        c.expunge()


def delete_for_good(c, folder, uid):
    c.select(_q(folder))
    c.uid("STORE", str(uid), "+FLAGS", "(\\Deleted)")
    if "UIDPLUS" in c.capabilities:
        c.uid("EXPUNGE", str(uid))
    else:
        c.expunge()


def append(c, folder, raw, seen=True):
    import time
    c.append(_q(folder), "(\\Seen)" if seen else None, imaplib.Time2Internaldate(time.time()), raw)


def send(acc, password, msg, timeout=60):
    """send an EmailMessage; Bcc is not in the sent text"""
    to = [a for _n, a in mm.addr_list(", ".join(str(msg.get(h, "")) for h in ("To", "Cc", "Bcc")))]
    if not to:
        raise MailError("Nobody to send to.")
    bcc = msg.get("Bcc")
    if bcc:
        del msg["Bcc"]
    ctx = ssl.create_default_context()
    try:
        if acc.smtp_security == "ssl":
            s = smtplib.SMTP_SSL(acc.smtp_host, acc.smtp_port, context=ctx, timeout=timeout)
        else:
            s = smtplib.SMTP(acc.smtp_host, acc.smtp_port, timeout=timeout)
            s.ehlo()
            if acc.smtp_security == "starttls":
                s.starttls(context=ctx)
                s.ehlo()
        with s:
            if password is not None:
                s.login(acc.username, password)
            s.send_message(msg, from_addr=acc.email, to_addrs=to)
    except smtplib.SMTPAuthenticationError as e:
        raise MailError("The mail server did not accept the sign-in for sending.") from e
    except (smtplib.SMTPException, OSError, ssl.SSLError) as e:
        raise MailError(f"Sending did not work: {e}") from e
    if bcc:
        msg["Bcc"] = bcc
    return msg
