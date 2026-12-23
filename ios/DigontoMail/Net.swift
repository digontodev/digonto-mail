import Foundation

// IMAP + SMTP for one account, written on Apple's own TLS streams (no extra library).
// Same features as the Android app (Net.kt): folders, list, search, read, attachments, star, unread, delete to Trash, send + Sent copy.

struct MailError: LocalizedError { let errorDescription: String? ; init(_ s: String) { errorDescription = s } }

/// a TLS (or STARTTLS) text connection
final class Wire {
    private let task: URLSessionStreamTask
    private var buf = Data()

    init(host: String, port: Int, tls: Bool) {
        task = URLSession.shared.streamTask(withHostName: host, port: port)
        task.resume()
        if tls { task.startSecureConnection() }
    }
    func startTLS() { task.startSecureConnection() }
    func close() { task.closeWrite(); task.closeRead(); task.cancel() }

    private func more() async throws {
        let d: Data = try await withCheckedThrowingContinuation { k in
            task.readData(ofMinLength: 1, maxLength: 65536, timeout: 40) { data, eof, err in
                if let err { k.resume(throwing: MailError(Wire.friendly(err))) }
                else if let data, !data.isEmpty { k.resume(returning: data) }
                else if eof { k.resume(throwing: MailError("The server closed the connection.")) }
                else { k.resume(returning: Data()) }
            }
        }
        buf.append(d)
    }

    static func friendly(_ e: Error) -> String {
        let n = e as NSError
        switch n.code {
        case NSURLErrorTimedOut: return "The server does not answer (timeout)."
        case NSURLErrorCannotFindHost, NSURLErrorDNSLookupFailed: return "Server not found - check the server name."
        case NSURLErrorCannotConnectToHost: return "Cannot connect - check the server name and port."
        case NSURLErrorNotConnectedToInternet: return "No internet connection."
        case NSURLErrorSecureConnectionFailed, NSURLErrorServerCertificateUntrusted, NSURLErrorServerCertificateHasBadDate, NSURLErrorServerCertificateHasUnknownRoot:
            return "The secure connection failed (certificate problem)."
        default: return n.localizedDescription
        }
    }

    /// one line without CRLF (bytes, because IMAP lines can carry 8-bit data)
    func line() async throws -> Data {
        while true {
            if let r = buf.range(of: Data([13, 10])) {
                let l = buf.subdata(in: buf.startIndex..<r.lowerBound)
                buf.removeSubrange(buf.startIndex..<r.upperBound)
                return l
            }
            if buf.count > 50_000_000 { throw MailError("The server sent too much.") }
            try await more()
        }
    }
    func bytes(_ n: Int) async throws -> Data {
        while buf.count < n { try await more() }
        let d = buf.prefix(n); buf.removeFirst(n)
        return Data(d)
    }
    func send(_ d: Data) async throws {
        try await withCheckedThrowingContinuation { (k: CheckedContinuation<Void, Error>) in
            task.write(d, timeout: 60) { err in if let err { k.resume(throwing: MailError(Wire.friendly(err))) } else { k.resume() } }
        }
    }
    func send(_ s: String) async throws { try await send(Data(s.utf8)) }
}

extension Data { var latin: String { String(decoding: self, as: UTF8.self) } }

// ---------------------------------------------------------------- IMAP

struct Header: Identifiable, Hashable {
    let uid: Int
    let from: String, subject: String
    let date: Date?
    var seen: Bool, flagged: Bool
    let attach: Bool
    var id: Int { uid }
}

actor Imap {
    let acc: Account, password: String
    private var w: Wire?
    private var tagN = 0
    private var selected: String?
    private var selectedWrite = false
    var folderList: [String] = []

    init(_ acc: Account, _ password: String) { self.acc = acc; self.password = password }

    struct Resp { var lines: [String] = []; var literals: [[Data]] = [] }

    private func conn() async throws -> Wire {
        if let w { return w }
        let n = Wire(host: acc.imapHost, port: acc.imapPort, tls: true)
        w = n; selected = nil
        do {
            _ = try await n.line()                          // greeting
            _ = try await cmd("LOGIN \(q(acc.login)) \(q(password))")
        } catch { w = nil; n.close(); throw error }
        return n
    }

    func close() { if let w { Task { try? await w.send("z LOGOUT\r\n") }; w.close() }; w = nil }

    func q(_ s: String) -> String {
        "\"" + s.replacingOccurrences(of: "\\", with: "\\\\").replacingOccurrences(of: "\"", with: "\\\"") + "\""
    }

    /// run a command: the untagged answers, each with its literals ({n} blocks)
    @discardableResult
    func cmd(_ c: String, literal: Data? = nil) async throws -> Resp {
        let w: Wire
        if let x = self.w { w = x } else { w = try await conn() }
        tagN += 1
        let tag = "a\(tagN)"
        try await w.send("\(tag) \(c)\r\n")
        if let literal {
            let l = try await w.line()
            guard l.latin.hasPrefix("+") else { throw MailError(l.latin) }
            try await w.send(literal + Data("\r\n".utf8))
        }
        var r = Resp()
        while true {
            var line = try await w.line().latin
            var lits: [Data] = []
            // a line ending in {n} is followed by n bytes, then the line goes on
            while let m = rx("\\{(\\d+)\\}$", line), let n = Int(m[1]) {
                lits.append(try await w.bytes(n))
                line += "\u{0}" + (try await w.line().latin)
            }
            if line.hasPrefix(tag + " ") {
                let rest = String(line.dropFirst(tag.count + 1))
                if rest.hasPrefix("OK") { return r }
                let msg = rest.replacingOccurrences(of: "^(NO|BAD)\\s*(\\[[^\\]]*\\])?\\s*", with: "", options: .regularExpression)
                if c.hasPrefix("LOGIN") { throw MailError("Sign-in refused: \(msg.isEmpty ? "wrong address or password" : msg)") }
                throw MailError(msg.isEmpty ? "The server said no." : msg)
            }
            if line.hasPrefix("+") { continue }
            r.lines.append(line); r.literals.append(lits)
        }
    }

    func test() async throws { _ = try await conn() }

    /// folder names (raw IMAP names), the inbox first, then the usual ones
    func folders() async throws -> [String] {
        _ = try await conn()
        let r = try await cmd("LIST \"\" \"*\"")
        var out: [String] = []
        for (i, l) in r.lines.enumerated() where l.hasPrefix("* LIST") {
            guard let m = rx("^\\* LIST \\(([^)]*)\\) (\"(?:[^\"\\\\]|\\\\.)*\"|NIL) (.*)$", l) else { continue }
            if m[1].lowercased().contains("\\noselect") || m[1].lowercased().contains("\\nonexistent") { continue }
            var name = m[3]
            if name.contains("\u{0}"), let lit = r.literals[i].first { name = lit.latin }
            else if name.hasPrefix("\"") { name = String(name.dropFirst().dropLast()).replacingOccurrences(of: "\\\"", with: "\"").replacingOccurrences(of: "\\\\", with: "\\") }
            out.append(name)
        }
        let order = ["inbox", "sent", "gesendet", "drafts", "entw", "archive", "spam", "junk", "trash", "papierkorb"]
        func rank(_ n: String) -> Int { order.firstIndex { n.lowercased().contains($0) } ?? 99 }
        folderList = out.sorted { rank($0) != rank($1) ? rank($0) < rank($1) : $0.lowercased() < $1.lowercased() }
        return folderList
    }

    private func select(_ f: String, write: Bool) async throws -> Int {
        _ = try await conn()
        let r = try await cmd((write ? "SELECT " : "EXAMINE ") + q(f))
        selected = f; selectedWrite = write
        return r.lines.compactMap { rx("^\\* (\\d+) EXISTS", $0).flatMap { Int($0[1]) } }.last ?? 0
    }
    private func ensure(_ f: String, write: Bool) async throws {
        if selected != f || (write && !selectedWrite) { _ = try await select(f, write: write) }
    }

    func list(_ folder: String, count: Int = 50, search: String? = nil) async throws -> [Header] {
        let n = try await select(folder, write: false)
        let items = "(UID FLAGS BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE CONTENT-TYPE)])"
        let r: Resp
        if let s = search?.trimmingCharacters(in: .whitespaces), !s.isEmpty {
            let qs = q(s)
            let found = try await cmd(s.canBeConverted(to: .ascii) ? "UID SEARCH OR OR SUBJECT \(qs) FROM \(qs) BODY \(qs)" : "UID SEARCH CHARSET UTF-8 OR OR SUBJECT \(qs) FROM \(qs) BODY \(qs)")
            let uids = found.lines.filter { $0.hasPrefix("* SEARCH") }.flatMap { $0.split(separator: " ").dropFirst(2).compactMap { Int($0) } }
            if uids.isEmpty { return [] }
            r = try await cmd("UID FETCH \(uids.suffix(100).map(String.init).joined(separator: ",")) \(items)")
        } else {
            if n == 0 { return [] }
            r = try await cmd("FETCH \(max(1, n - count + 1)):\(n) \(items)")
        }
        var out: [Header] = []
        for (i, l) in r.lines.enumerated() where l.contains(" FETCH ") {
            guard let uid = rx("UID (\\d+)", l).flatMap({ Int($0[1]) }) else { continue }
            let flags = rx("FLAGS \\(([^)]*)\\)", l)?[1].lowercased() ?? ""
            let h = Mime.headers(r.literals[i].first ?? Data())
            let ct = h["content-type"]?.lowercased() ?? ""
            out.append(Header(uid: uid, from: Mime.who(h["from"] ?? ""), subject: Mime.decodeWords(h["subject"] ?? "").nonEmpty ?? "(no subject)",
                              date: Mime.date(h["date"] ?? ""), seen: flags.contains("\\seen"), flagged: flags.contains("\\flagged"),
                              attach: ct.hasPrefix("multipart/mixed")))
        }
        return out.sorted { $0.uid > $1.uid }
    }

    /// the whole message (marks it read)
    func read(_ folder: String, uid: Int) async throws -> Mime.Message {
        try await ensure(folder, write: true)
        let r = try await cmd("UID FETCH \(uid) (BODY[])")
        guard let i = r.lines.firstIndex(where: { $0.contains(" FETCH ") }), let raw = r.literals[i].first else { throw MailError("The message is gone.") }
        return Mime.parse(raw)
    }

    func flag(_ folder: String, uid: Int, _ flag: String, _ on: Bool) async throws {
        try await ensure(folder, write: true)
        try await cmd("UID STORE \(uid) \(on ? "+" : "-")FLAGS.SILENT (\(flag))")
    }

    /// to the Trash folder (or deleted, if there is none / we are in it)
    func delete(_ folder: String, uid: Int) async throws {
        if folderList.isEmpty { _ = try? await folders() }
        let trash = folderList.first { let l = $0.lowercased(); return l.contains("trash") || l.contains("papierkorb") || l.contains("bin") || l.contains("deleted") }
        try await ensure(folder, write: true)
        if let trash, trash != folder { try await cmd("UID COPY \(uid) \(q(trash))") }
        try await cmd("UID STORE \(uid) +FLAGS.SILENT (\\Deleted)")
        try await cmd("EXPUNGE")
    }

    func appendSent(_ raw: Data) async throws {
        if folderList.isEmpty { _ = try? await folders() }
        guard let sent = folderList.first(where: { let l = $0.lowercased(); return l.contains("sent") || l.contains("gesendet") }) else { return }
        _ = try await conn()
        try await cmd("APPEND \(q(sent)) (\\Seen) {\(raw.count)}", literal: raw)
    }
}

extension String { var nonEmpty: String? { trimmingCharacters(in: .whitespaces).isEmpty ? nil : self } }

// ---------------------------------------------------------------- SMTP

enum Smtp {
    static func send(_ acc: Account, _ password: String, raw: Data, from: String, to: [String]) async throws {
        let ssl = acc.smtpSecurity == "ssl"
        let w = Wire(host: acc.smtpHost, port: acc.smtpPort, tls: ssl)
        defer { w.close() }
        func reply() async throws -> (Int, String) {
            var text = ""
            while true {
                let l = try await w.line().latin
                text += l + "\n"
                if l.count < 4 || Array(l)[3] != "-" { return (Int(l.prefix(3)) ?? 0, text) }
            }
        }
        func expect(_ code: Int, _ what: String) async throws {
            let (c, t) = try await reply()
            guard c == code || (code == 250 && c / 100 == 2) else {
                if what == "sign-in" { throw MailError("Sending: sign-in refused (\(t.trimmingCharacters(in: .whitespacesAndNewlines))).") }
                throw MailError("Sending failed at \(what): \(t.trimmingCharacters(in: .whitespacesAndNewlines))")
            }
        }
        try await expect(220, "the greeting")
        try await w.send("EHLO digonto.local\r\n"); try await expect(250, "EHLO")
        if !ssl {
            try await w.send("STARTTLS\r\n"); try await expect(220, "STARTTLS")
            w.startTLS()
            try await w.send("EHLO digonto.local\r\n"); try await expect(250, "EHLO")
        }
        let plain = Data(("\u{0}" + acc.login + "\u{0}" + password).utf8).base64EncodedString()
        try await w.send("AUTH PLAIN \(plain)\r\n"); try await expect(235, "sign-in")
        try await w.send("MAIL FROM:<\(from)>\r\n"); try await expect(250, "MAIL FROM")
        for t in to { try await w.send("RCPT TO:<\(t)>\r\n"); try await expect(250, "the address \(t)") }
        try await w.send("DATA\r\n"); try await expect(354, "DATA")
        // dot-stuffing: a line starting with "." gets one more
        var body = raw.latin.replacingOccurrences(of: "\r\n.", with: "\r\n..")
        if body.hasPrefix(".") { body = "." + body }
        try await w.send(body + "\r\n.\r\n"); try await expect(250, "the message")
        try? await w.send("QUIT\r\n")
    }
}
