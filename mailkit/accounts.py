"""Mail accounts: server settings (presets for the common providers) and passwords in the system's password safe
(macOS Keychain, Windows Credential Manager, the Linux keyring). Settings are in <config>/digonto/mail/accounts.json."""
import json
import os
import sys
import uuid

PRESETS = {
    # domain: (imap host, imap port, smtp host, smtp port, smtp security, note)
    "gmail.com": ("imap.gmail.com", 993, "smtp.gmail.com", 465, "ssl",
                  "Gmail needs an app password (Google account > Security > 2-Step Verification > App passwords)."),
    "googlemail.com": ("imap.gmail.com", 993, "smtp.gmail.com", 465, "ssl",
                       "Gmail needs an app password (Google account > Security > 2-Step Verification > App passwords)."),
    "gmx.de": ("imap.gmx.net", 993, "mail.gmx.net", 465, "ssl", "GMX: switch on POP3/IMAP in GMX's settings first."),
    "gmx.net": ("imap.gmx.net", 993, "mail.gmx.net", 465, "ssl", "GMX: switch on POP3/IMAP in GMX's settings first."),
    "gmx.at": ("imap.gmx.net", 993, "mail.gmx.net", 465, "ssl", "GMX: switch on POP3/IMAP in GMX's settings first."),
    "gmx.com": ("imap.gmx.com", 993, "mail.gmx.com", 465, "ssl", "GMX: switch on POP3/IMAP in GMX's settings first."),
    "web.de": ("imap.web.de", 993, "smtp.web.de", 587, "starttls",
               "WEB.DE: switch on POP3/IMAP in WEB.DE's settings first."),
    "t-online.de": ("secureimap.t-online.de", 993, "securesmtp.t-online.de", 465, "ssl",
                    "Telekom: use the e-mail password (not the login password) from the Telekom e-mail centre."),
    "yahoo.com": ("imap.mail.yahoo.com", 993, "smtp.mail.yahoo.com", 465, "ssl",
                  "Yahoo needs an app password (Account security > Generate app password)."),
    "yahoo.de": ("imap.mail.yahoo.com", 993, "smtp.mail.yahoo.com", 465, "ssl",
                 "Yahoo needs an app password (Account security > Generate app password)."),
    "icloud.com": ("imap.mail.me.com", 993, "smtp.mail.me.com", 587, "starttls",
                   "iCloud needs an app-specific password (account.apple.com > Sign-in and security)."),
    "me.com": ("imap.mail.me.com", 993, "smtp.mail.me.com", 587, "starttls",
               "iCloud needs an app-specific password (account.apple.com > Sign-in and security)."),
    "mac.com": ("imap.mail.me.com", 993, "smtp.mail.me.com", 587, "starttls",
                "iCloud needs an app-specific password (account.apple.com > Sign-in and security)."),
    "mailbox.org": ("imap.mailbox.org", 993, "smtp.mailbox.org", 465, "ssl", ""),
    "posteo.de": ("posteo.de", 993, "posteo.de", 465, "ssl", ""),
    "posteo.net": ("posteo.de", 993, "posteo.de", 465, "ssl", ""),
    "proton.me": ("127.0.0.1", 1143, "127.0.0.1", 1025, "starttls",
                  "Proton: run Proton Mail Bridge and use the password it shows."),
    "protonmail.com": ("127.0.0.1", 1143, "127.0.0.1", 1025, "starttls",
                       "Proton: run Proton Mail Bridge and use the password it shows."),
}
OAUTH_ONLY = {"outlook.com", "hotmail.com", "hotmail.de", "live.com", "live.de", "msn.com", "outlook.de"}
SERVICE = "Digonto Mail"


def config_dir():
    if sys.platform == "win32":
        base = os.environ.get("APPDATA", os.path.expanduser("~"))
    elif sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config"))
    d = os.path.join(base, "digonto", "mail")
    os.makedirs(d, exist_ok=True)
    return d


class Account:
    def __init__(self, email="", name="", **kw):
        self.id = kw.get("id") or uuid.uuid4().hex[:12]
        self.email = email
        self.name = name                      # the name people see when you write
        self.imap_host = kw.get("imap_host", "")
        self.imap_port = int(kw.get("imap_port", 993))
        self.imap_ssl = bool(kw.get("imap_ssl", True))
        self.smtp_host = kw.get("smtp_host", "")
        self.smtp_port = int(kw.get("smtp_port", 465))
        self.smtp_security = kw.get("smtp_security", "ssl")   # ssl | starttls | none
        self.username = kw.get("username", "") or email
        self.signature = kw.get("signature", "")
        self.save_sent = kw.get("save_sent", True)              # Gmail saves sent mail by itself
        self.color = kw.get("color", "#D8456A")

    def to_dict(self):
        return dict(self.__dict__)

    @property
    def domain(self):
        return self.email.rsplit("@", 1)[-1].lower() if "@" in self.email else ""


def guess(email):
    """an e-mail address -> (Account with the right servers or None, a hint for the person)"""
    a = Account(email=email.strip())
    d = a.domain
    if d in OAUTH_ONLY:
        return None, ("Outlook.com / Hotmail need Microsoft's sign-in (OAuth): that comes in a later version of "
                      "Digonto Mail. For now: forward your mail to another address, or use Outlook on the web.")
    p = PRESETS.get(d)
    if p:
        a.imap_host, a.imap_port, a.smtp_host, a.smtp_port, a.smtp_security, note = p
        a.save_sent = "gmail" not in a.imap_host
        return a, note
    a.imap_host, a.smtp_host = "imap." + d, "smtp." + d          # most providers use these names
    return a, "Check the server names with your provider if signing in does not work."


def load():
    try:
        with open(os.path.join(config_dir(), "accounts.json"), encoding="utf-8") as f:
            return [Account(**d) for d in json.load(f)]
    except (OSError, ValueError, TypeError):
        return []


def save(accounts):
    path = os.path.join(config_dir(), "accounts.json")
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump([a.to_dict() for a in accounts], f, indent=1)
    os.replace(tmp, path)


# ---- passwords (never in our files)
_MEMORY = {}


def set_password(acc, pw, remember=True):
    _MEMORY[acc.id] = pw
    if remember:
        try:
            import keyring
            keyring.set_password(SERVICE, acc.id, pw)
            return True
        except Exception:  # noqa: BLE001 - no password safe on this system: only for this session
            return False
    return True


def get_password(acc):
    if acc.id in _MEMORY:
        return _MEMORY[acc.id]
    try:
        import keyring
        pw = keyring.get_password(SERVICE, acc.id)
        if pw:
            _MEMORY[acc.id] = pw
        return pw
    except Exception:  # noqa: BLE001
        return None


def forget_password(acc):
    _MEMORY.pop(acc.id, None)
    try:
        import keyring
        keyring.delete_password(SERVICE, acc.id)
    except Exception:  # noqa: BLE001
        pass
