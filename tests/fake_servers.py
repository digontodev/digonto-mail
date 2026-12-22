"""A tiny IMAP4rev1 + SMTP server for the tests (enough of each to test the real client code)."""
import re
import socketserver
import threading


class Box:
    def __init__(self):
        self.folders = {"INBOX": [], "Sent": [], "Trash": [], "Entw&APw-rfe": []}     # Entwürfe (UTF-7)
        self.roles = {"Sent": "\\Sent", "Trash": "\\Trash", "Entw&APw-rfe": "\\Drafts"}
        self.next_uid = {k: 1 for k in self.folders}
        self.sent = []                                   # (from, to, data) via SMTP

    def add(self, folder, raw, flags=()):
        u = self.next_uid[folder]
        self.next_uid[folder] += 1
        self.folders[folder].append({"uid": u, "raw": raw, "flags": set(flags)})
        return u


class IMAPHandler(socketserver.StreamRequestHandler):
    box = None

    def send(self, s):
        self.wfile.write(s if isinstance(s, bytes) else s.encode())

    def handle(self):
        box = self.box
        sel = None
        self.send("* OK [CAPABILITY IMAP4rev1 MOVE UIDPLUS] fake ready\r\n")
        while True:
            line = self.rfile.readline()
            if not line:
                return
            line = line.decode("utf-8", "replace").rstrip("\r\n")
            m = re.match(r"(\S+) (\S+)(.*)", line)
            if not m:
                continue
            tag, cmd, rest = m.group(1), m.group(2).upper(), m.group(3).strip()
            if cmd == "CAPABILITY":
                self.send("* CAPABILITY IMAP4rev1 MOVE UIDPLUS\r\n" + f"{tag} OK done\r\n")
            elif cmd == "LOGIN":
                ok = rest.split()[-1].strip('"') == "secret"
                self.send(f"{tag} OK logged in\r\n" if ok else f"{tag} NO [AUTHENTICATIONFAILED] wrong\r\n")
            elif cmd == "LIST":
                for f in box.folders:
                    fl = box.roles.get(f, "")
                    self.send(f'* LIST (\\HasNoChildren{(" " + fl) if fl else ""}) "/" "{f}"\r\n')
                self.send(f"{tag} OK done\r\n")
            elif cmd in ("SELECT", "EXAMINE"):
                sel = rest.strip('"')
                msgs = box.folders.get(sel)
                if msgs is None:
                    self.send(f"{tag} NO no such folder\r\n")
                    sel = None
                    continue
                self.send(f"* {len(msgs)} EXISTS\r\n* OK [UIDVALIDITY 42] ok\r\n{tag} OK [READ-WRITE] selected\r\n")
            elif cmd == "UID":
                sub, args = rest.split(" ", 1)
                sub = sub.upper()
                msgs = box.folders[sel]
                if sub == "SEARCH":
                    self.send("* SEARCH " + " ".join(str(x["uid"]) for x in msgs) + f"\r\n{tag} OK done\r\n")
                elif sub == "FETCH":
                    uids, what = args.split(" ", 1)
                    want = {int(u) for u in uids.split(",")}
                    for i, x in enumerate(msgs):
                        if x["uid"] not in want:
                            continue
                        fl = " ".join(sorted(x["flags"]))
                        if "BODY.PEEK[]" in what:
                            self.send(f"* {i + 1} FETCH (UID {x['uid']} BODY[] {{{len(x['raw'])}}}\r\n")
                            self.send(x["raw"] + b")\r\n")
                        elif "HEADER.FIELDS" in what:
                            hdr = x["raw"].split(b"\r\n\r\n", 1)[0] + b"\r\n\r\n"
                            self.send(f"* {i + 1} FETCH (UID {x['uid']} FLAGS ({fl}) RFC822.SIZE {len(x['raw'])} "
                                      f'BODYSTRUCTURE ("text" "plain" NIL NIL NIL "7bit" 10 1 NIL NIL NIL) '
                                      f"BODY[HEADER.FIELDS (FROM)] {{{len(hdr)}}}\r\n")
                            self.send(hdr + b")\r\n")
                        else:
                            self.send(f"* {i + 1} FETCH (UID {x['uid']} FLAGS ({fl}))\r\n")
                    self.send(f"{tag} OK done\r\n")
                elif sub == "STORE":
                    uid, op, flags = args.split(" ", 2)
                    for x in msgs:
                        if x["uid"] == int(uid):
                            fs = set(flags.strip("()").split())
                            x["flags"] = (x["flags"] | fs) if op.startswith("+") else (x["flags"] - fs)
                    self.send(f"{tag} OK done\r\n")
                elif sub == "MOVE":
                    uid, target = args.split(" ", 1)
                    target = target.strip('"')
                    for x in list(msgs):
                        if x["uid"] == int(uid):
                            msgs.remove(x)
                            box.add(target, x["raw"], x["flags"])
                    self.send(f"{tag} OK moved\r\n")
                elif sub == "EXPUNGE":
                    box.folders[sel] = [x for x in msgs if "\\Deleted" not in x["flags"]]
                    self.send(f"{tag} OK done\r\n")
                else:
                    self.send(f"{tag} BAD {sub}\r\n")
            elif cmd == "APPEND":
                m2 = re.match(r'"?([^"]+)"?\s.*\{(\d+)\}$', rest)
                folder, n = m2.group(1), int(m2.group(2))
                self.send("+ go ahead\r\n")
                data = self.rfile.read(n)
                self.rfile.readline()
                box.add(folder, data, {"\\Seen"})
                self.send(f"{tag} OK appended\r\n")
            elif cmd == "LOGOUT":
                self.send(f"* BYE\r\n{tag} OK bye\r\n")
                return
            elif cmd == "NOOP":
                self.send(f"{tag} OK\r\n")
            else:
                self.send(f"{tag} BAD unknown {cmd}\r\n")


class SMTPHandler(socketserver.StreamRequestHandler):
    box = None

    def send(self, s):
        self.wfile.write(s.encode())

    def handle(self):
        self.send("220 fake smtp\r\n")
        frm, to = "", []
        while True:
            line = self.rfile.readline().decode("utf-8", "replace").rstrip("\r\n")
            if not line:
                return
            u = line.upper()
            if u.startswith("EHLO") or u.startswith("HELO"):
                self.send("250-fake\r\n250-AUTH PLAIN LOGIN\r\n250 OK\r\n")
            elif u.startswith("AUTH"):
                self.send("235 ok\r\n")
            elif u.startswith("MAIL FROM"):
                frm = line.split(":", 1)[1].strip().strip("<>").split(">")[0]
                self.send("250 ok\r\n")
            elif u.startswith("RCPT TO"):
                to.append(line.split(":", 1)[1].strip().strip("<>").split(">")[0])
                self.send("250 ok\r\n")
            elif u == "DATA":
                self.send("354 go\r\n")
                data = b""
                while True:
                    ln = self.rfile.readline()
                    if ln in (b".\r\n", b".\n"):
                        break
                    data += ln
                self.box.sent.append((frm, list(to), data))
                to = []
                self.send("250 queued\r\n")
            elif u == "QUIT":
                self.send("221 bye\r\n")
                return
            else:
                self.send("250 ok\r\n")


def start(box):
    class I(IMAPHandler):
        pass
    I.box = box

    class S(SMTPHandler):
        pass
    S.box = box
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    socketserver.ThreadingTCPServer.daemon_threads = True
    imap = socketserver.ThreadingTCPServer(("127.0.0.1", 0), I)
    smtp = socketserver.ThreadingTCPServer(("127.0.0.1", 0), S)
    for s in (imap, smtp):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    return imap.server_address[1], smtp.server_address[1]
