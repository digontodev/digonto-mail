"""Read and write e-mails: the parts of a message, safe HTML to show (no scripts, no tracking pictures unless you
allow them), and new messages / replies / forwards with attachments."""
import email
import email.policy
import email.utils
import html
import mimetypes
import os
import re
from email.message import EmailMessage


def parse(raw):
    return email.message_from_bytes(raw, policy=email.policy.default)


def addr_list(value):
    """'Anna <a@x.org>, b@y.de' -> [(name, address)] (empty parts and odd separators are fine)"""
    out = []
    for part in re.split(r",(?=(?:[^\"]*\"[^\"]*\")*[^\"]*$)|;", str(value or "")):
        if part.strip():
            out += [(n, a) for n, a in email.utils.getaddresses([part.strip()]) if a and "@" in a]
    return out


def nice_addr(value):
    out = []
    for n, a in addr_list(value):
        out.append(n or a)
    return ", ".join(out)


def decode_header(value):
    try:
        return str(email.header.make_header(email.header.decode_header(value or "")))
    except Exception:  # noqa: BLE001
        return value or ""


def parts(msg):
    """-> (html or "", text or "", [attachment dict], {cid: (mime, bytes)})"""
    html_body = text_body = ""
    atts, inline = [], {}
    for p in msg.walk():
        if p.is_multipart():
            continue
        ctype = p.get_content_type()
        disp = (p.get_content_disposition() or "").lower()
        cid = (p.get("Content-ID") or "").strip("<> ")
        try:
            payload = p.get_payload(decode=True) or b""
        except Exception:  # noqa: BLE001
            payload = b""
        name = p.get_filename()
        if ctype == "text/html" and disp != "attachment" and not html_body:
            html_body = _text_of(p, payload)
        elif ctype == "text/plain" and disp != "attachment" and not text_body:
            text_body = _text_of(p, payload)
        elif cid and ctype.startswith("image/") and disp != "attachment":
            inline[cid] = (ctype, payload)
        else:
            if name or disp == "attachment" or not ctype.startswith("text/"):
                out_name = decode_header(name) if name else "attachment" + (mimetypes.guess_extension(ctype) or "")
                atts.append({"name": out_name, "mime": ctype, "data": payload, "size": len(payload)})
    return html_body, text_body, atts, inline


def _text_of(part, payload):
    cs = part.get_content_charset() or "utf-8"
    try:
        return payload.decode(cs, errors="replace")
    except LookupError:
        return payload.decode("utf-8", errors="replace")


_BAD_TAGS = re.compile(r"<\s*(script|iframe|object|embed|form|meta|link|base|frame|frameset|applet)\b[^>]*>.*?"
                       r"<\s*/\s*\1\s*>|<\s*(script|iframe|object|embed|form|meta|link|base|frame|frameset|applet)"
                       r"\b[^>]*/?>", re.I | re.S)
_ON_ATTR = re.compile(r"\son[a-z]+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", re.I)
_JS_URL = re.compile(r"(href|src)\s*=\s*([\"']?)\s*javascript:[^\"'>\s]*\2", re.I)
_REMOTE_IMG = re.compile(r"(<img\b[^>]*?\bsrc\s*=\s*)([\"']?)(https?://[^\"'\s>]+)\2", re.I)
_CSS_URL = re.compile(r"url\(\s*([\"']?)https?://[^)]*\)", re.I)


def safe_html(body, inline=None, allow_remote=False):
    """-> (html that is safe to show, number of blocked remote pictures)"""
    s = _BAD_TAGS.sub("", body)
    s = _ON_ATTR.sub("", s)
    s = _JS_URL.sub(r"\1=\2#\2", s)
    blocked = 0
    if not allow_remote:
        blocked = len(_REMOTE_IMG.findall(s)) + len(_CSS_URL.findall(s))
        s = _REMOTE_IMG.sub(r'\1\2data:,\2 data-blocked="1"', s)
        s = _CSS_URL.sub("none", s)
    if inline:
        import base64

        def cid(m):
            key = m.group(3)
            if key in inline:
                mime, data = inline[key]
                return f'{m.group(1)}{m.group(2)}data:{mime};base64,{base64.b64encode(data).decode()}{m.group(2)}'
            return m.group(0)
        s = re.sub(r"(src\s*=\s*)([\"']?)cid:([^\"'\s>]+)\2", cid, s, flags=re.I)
    return s, blocked


def text_to_html(text):
    t = html.escape(text or "")
    t = re.sub(r"(https?://[^\s<]+)", r'<a href="\1">\1</a>', t)
    return "<div style='white-space: pre-wrap; font-family: sans-serif;'>" + t + "</div>"


def html_to_text(h):
    t = re.sub(r"(?is)<(style|script)[^>]*>.*?</\1>", "", h or "")
    t = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</h\d>", "\n", t)
    t = re.sub(r"<[^>]+>", "", t)
    t = html.unescape(t)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


def snippet(msg, n=140):
    h, t, _a, _i = parts(msg)
    s = t or html_to_text(h)
    return re.sub(r"\s+", " ", s)[:n]


def build(acc, to, subject, body, cc="", bcc="", attachments=(), reply_to=None, html_body=None):
    """-> EmailMessage ready to send. attachments: paths. reply_to: the parsed message we answer."""
    m = EmailMessage()
    m["From"] = email.utils.formataddr((acc.name, acc.email)) if acc.name else acc.email
    m["To"] = to
    if cc:
        m["Cc"] = cc
    if bcc:
        m["Bcc"] = bcc
    m["Subject"] = subject
    m["Date"] = email.utils.formatdate(localtime=True)
    m["Message-ID"] = email.utils.make_msgid(domain=acc.domain or None)
    m["User-Agent"] = "Digonto Mail"
    if reply_to is not None:
        mid = reply_to.get("Message-ID", "")
        if mid:
            m["In-Reply-To"] = mid
            refs = (reply_to.get("References", "") + " " + mid).strip()
            m["References"] = refs
    m.set_content(body or "")
    if html_body:
        m.add_alternative(html_body, subtype="html")
    for path in attachments:
        with open(path, "rb") as f:
            data = f.read()
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        main, sub = ctype.split("/", 1)
        m.add_attachment(data, maintype=main, subtype=sub, filename=os.path.basename(path))
    return m


def reply_text(msg, all_=False, me=""):
    """-> (to, cc, subject, quoted body) for a reply"""
    subj = decode_header(msg.get("Subject", ""))
    if not re.match(r"(?i)^(re|aw|antw)\s*:", subj):
        subj = "Re: " + subj
    to = msg.get("Reply-To") or msg.get("From", "")
    cc = ""
    if all_:
        others = [a for _n, a in addr_list(msg.get("To", "") + "," + msg.get("Cc", ""))
                  if a.lower() != me.lower()]
        cc = ", ".join(others)
    h, t, _a, _i = parts(msg)
    original = t or html_to_text(h)
    when = msg.get("Date", "")
    quote = "\n".join("> " + ln for ln in original.splitlines())
    return to, cc, subj, f"\n\nOn {when}, {nice_addr(msg.get('From', ''))} wrote:\n{quote}\n"


def forward_text(msg):
    subj = decode_header(msg.get("Subject", ""))
    if not re.match(r"(?i)^(fwd?|wg)\s*:", subj):
        subj = "Fwd: " + subj
    h, t, atts, _i = parts(msg)
    original = t or html_to_text(h)
    head = (f"\n\n---------- Forwarded message ----------\nFrom: {msg.get('From', '')}\nDate: {msg.get('Date', '')}\n"
            f"Subject: {decode_header(msg.get('Subject', ''))}\nTo: {msg.get('To', '')}\n\n")
    return subj, head + original, atts
