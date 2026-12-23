import Foundation

/// regex helper: groups of the first match (whole match first)
func rx(_ pattern: String, _ s: String, _ opts: NSRegularExpression.Options = []) -> [String]? {
    guard let re = try? NSRegularExpression(pattern: pattern, options: opts),
          let m = re.firstMatch(in: s, range: NSRange(s.startIndex..., in: s)) else { return nil }
    return (0..<m.numberOfRanges).map { i in Range(m.range(at: i), in: s).map { String(s[$0]) } ?? "" }
}
func rxAll(_ pattern: String, _ s: String, _ opts: NSRegularExpression.Options = []) -> String {
    s.replacingOccurrences(of: pattern, with: "", options: .regularExpression)
}

/// reading and writing e-mail messages (MIME)
enum Mime {
    struct Part {
        var headers: [String: String] = [:]
        var body = Data()          // decoded (base64 / quoted-printable undone)
        var contentType: String { (headers["content-type"] ?? "text/plain").split(separator: ";").first.map { $0.trimmingCharacters(in: .whitespaces).lowercased() } ?? "text/plain" }
        func param(_ h: String, _ name: String) -> String? { Mime.param(headers[h] ?? "", name) }
        var filename: String? { (param("content-disposition", "filename") ?? param("content-type", "name")).map(Mime.decodeWords) }
        var isAttachment: Bool {
            let d = (headers["content-disposition"] ?? "").lowercased()
            return d.hasPrefix("attachment") || (filename != nil && !contentType.hasPrefix("text/"))
        }
        var text: String { Mime.decode(body, charset: param("content-type", "charset")) }
    }

    struct Message {
        var headers: [String: String] = [:]
        var text = ""
        var html: String?
        var attachments: [Part] = []
        var from: String { Mime.decodeWords(headers["from"] ?? "") }
        var to: String { Mime.decodeWords(headers["to"] ?? "") }
        var cc: String { Mime.decodeWords(headers["cc"] ?? "") }
        var subject: String { Mime.decodeWords(headers["subject"] ?? "").nonEmpty ?? "(no subject)" }
        var date: Date? { Mime.date(headers["date"] ?? "") }
        var messageId: String? { headers["message-id"]?.trimmingCharacters(in: .whitespaces) }
        var replyTo: String { Mime.decodeWords(headers["reply-to"] ?? headers["from"] ?? "") }
    }

    // ------------------------------------------------------------ reading
    private static func split(_ raw: Data) -> (Data, Data) {
        if let r = raw.range(of: Data("\r\n\r\n".utf8)) { return (raw.subdata(in: raw.startIndex..<r.lowerBound), raw.subdata(in: r.upperBound..<raw.endIndex)) }
        if let r = raw.range(of: Data("\n\n".utf8)) { return (raw.subdata(in: raw.startIndex..<r.lowerBound), raw.subdata(in: r.upperBound..<raw.endIndex)) }
        return (raw, Data())
    }

    /// header lines (folded lines joined), names in lower case
    static func headers(_ d: Data) -> [String: String] {
        var out: [String: String] = [:]
        var last: String?
        let s = String(decoding: d, as: UTF8.self)
        for raw in s.components(separatedBy: "\n") {
            let l = raw.hasSuffix("\r") ? String(raw.dropLast()) : raw
            if l.isEmpty { continue }
            if l.first == " " || l.first == "\t", let k = last { out[k, default: ""] += " " + l.trimmingCharacters(in: .whitespaces); continue }
            guard let c = l.firstIndex(of: ":") else { continue }
            let k = l[..<c].trimmingCharacters(in: .whitespaces).lowercased()
            let v = l[l.index(after: c)...].trimmingCharacters(in: .whitespaces)
            if out[k] == nil { out[k] = v }
            last = k
        }
        return out
    }

    static func param(_ header: String, _ name: String) -> String? {
        // name*=UTF-8''encoded (RFC 2231) first, then name="..." or name=token
        if let m = rx("(?i)(?:^|;)\\s*" + name + "\\*(?:0\\*)?=([^;]*)", header) {
            let v = m[1].trimmingCharacters(in: CharacterSet(charactersIn: " \""))
            if let q = v.range(of: "''") { return String(v[q.upperBound...]).removingPercentEncoding ?? String(v[q.upperBound...]) }
            return v
        }
        if let m = rx("(?i)(?:^|;)\\s*" + name + "\\s*=\\s*(\"((?:[^\"\\\\]|\\\\.)*)\"|[^;\\s]+)", header) { return m[2].isEmpty ? m[1] : m[2] }
        return nil
    }

    static func encoding(_ charset: String?) -> String.Encoding {
        guard let cs = charset?.trimmingCharacters(in: CharacterSet(charactersIn: " \"")).lowercased(), !cs.isEmpty else { return .utf8 }
        if cs == "utf-8" || cs == "utf8" || cs == "us-ascii" { return .utf8 }
        let cf = CFStringConvertIANACharSetNameToEncoding(cs as CFString)
        if cf == kCFStringEncodingInvalidId { return .utf8 }
        return String.Encoding(rawValue: CFStringConvertEncodingToNSStringEncoding(cf))
    }
    static func decode(_ d: Data, charset: String?) -> String {
        String(data: d, encoding: encoding(charset)) ?? String(decoding: d, as: UTF8.self)
    }

    static func qp(_ d: Data, header: Bool = false) -> Data {
        var out = Data(), i = d.startIndex
        let hex = { (b: UInt8) -> UInt8? in
            switch b { case 48...57: return b - 48; case 65...70: return b - 55; case 97...102: return b - 87; default: return nil }
        }
        while i < d.endIndex {
            let b = d[i]
            if b == 61 {  // =
                let n1 = d.index(after: i)
                if n1 < d.endIndex, d[n1] == 13 || d[n1] == 10 {   // soft line break
                    i = d[n1] == 13 && d.index(after: n1) < d.endIndex && d[d.index(after: n1)] == 10 ? d.index(n1, offsetBy: 2) : d.index(after: n1); continue
                }
                if d.distance(from: i, to: d.endIndex) >= 3, let h = hex(d[n1]), let l = hex(d[d.index(after: n1)]) { out.append(h << 4 | l); i = d.index(i, offsetBy: 3); continue }
            }
            out.append(header && b == 95 ? 32 : b)   // "_" is a space in headers
            i = d.index(after: i)
        }
        return out
    }

    /// =?charset?B?...?= and =?charset?Q?...?= in headers
    static func decodeWords(_ s: String) -> String {
        guard s.contains("=?") else { return s }
        let re = try! NSRegularExpression(pattern: "=\\?([^?]+)\\?([BbQq])\\?([^?]*)\\?=(\\s+(?==\\?))?")
        var out = "", last = s.startIndex
        for m in re.matches(in: s, range: NSRange(s.startIndex..., in: s)) {
            guard let r = Range(m.range, in: s), let cs = Range(m.range(at: 1), in: s), let enc = Range(m.range(at: 2), in: s), let txt = Range(m.range(at: 3), in: s) else { continue }
            out += s[last..<r.lowerBound]
            let charset = String(s[cs]).split(separator: "*").first.map(String.init)
            let raw = String(s[txt])
            let data: Data
            if s[enc].uppercased() == "B" {
                var b = raw; while b.count % 4 != 0 { b += "=" }
                data = Data(base64Encoded: b) ?? Data(raw.utf8)
            } else { data = qp(Data(raw.utf8), header: true) }
            out += decode(data, charset: charset)
            last = r.upperBound
        }
        return out + s[last...]
    }

    static func transfer(_ body: Data, _ enc: String?) -> Data {
        switch enc?.lowercased().trimmingCharacters(in: .whitespaces) {
        case "base64": return Data(base64Encoded: body, options: .ignoreUnknownCharacters) ?? body
        case "quoted-printable": return qp(body)
        default: return body
        }
    }

    static func part(_ raw: Data) -> (Part, [Part]) {
        let (h, b) = split(raw)
        var p = Part(); p.headers = headers(h)
        if p.contentType.hasPrefix("multipart/"), let boundary = p.param("content-type", "boundary") {
            var kids: [Part] = []
            let sep = Data(("--" + boundary).utf8)
            var chunks: [Data] = []
            var rest = b
            while let r = rest.range(of: sep) {
                chunks.append(rest.subdata(in: rest.startIndex..<r.lowerBound))
                rest = rest.subdata(in: r.upperBound..<rest.endIndex)
                if rest.starts(with: Data("--".utf8)) { break }
            }
            for c in chunks.dropFirst() {
                var d = c
                if d.starts(with: Data("\r\n".utf8)) { d.removeFirst(2) } else if d.starts(with: Data("\n".utf8)) { d.removeFirst(1) }
                if d.count >= 2, d.suffix(2) == Data("\r\n".utf8) { d.removeLast(2) } else if d.last == 10 { d.removeLast() }
                kids += part(d).1
            }
            return (p, kids)
        }
        p.body = transfer(b, p.headers["content-transfer-encoding"])
        if p.contentType == "message/rfc822" && !p.isAttachment { return (p, part(p.body).1) }
        return (p, [p])
    }

    static func parse(_ raw: Data) -> Message {
        let (top, leaves) = part(raw)
        var m = Message(); m.headers = top.headers
        var text: String?
        for l in leaves {
            if l.isAttachment { m.attachments.append(l) }
            else if l.contentType == "text/plain" && text == nil { text = l.text }
            else if l.contentType == "text/html" && m.html == nil { m.html = l.text }
            else if !l.contentType.hasPrefix("text/") && !l.contentType.hasPrefix("multipart/") && !l.body.isEmpty { m.attachments.append(l) }
        }
        m.text = text ?? m.html.map(htmlToText) ?? ""
        return m
    }

    // ------------------------------------------------------------ addresses and dates
    /// "Name <a@b>, c@d" → the addresses
    static func addresses(_ s: String) -> [String] {
        var out: [String] = []
        for item in s.split(whereSeparator: { $0 == "," || $0 == ";" }) {
            let t = item.trimmingCharacters(in: .whitespaces)
            if let m = rx("<([^>]+)>", t) { out.append(m[1].trimmingCharacters(in: .whitespaces)) }
            else if t.contains("@") { out.append(t) }
        }
        return out
    }
    /// the name of the first sender (or the address)
    static func who(_ s: String) -> String {
        let d = decodeWords(s)
        if let m = rx("^\\s*\"?([^\"<]*?)\"?\\s*<([^>]+)>", d) { return m[1].nonEmpty ?? m[2] }
        return d.trimmingCharacters(in: .whitespaces)
    }

    static func date(_ s: String) -> Date? {
        let t = s.replacingOccurrences(of: "\\s*\\([^)]*\\)\\s*$", with: "", options: .regularExpression).trimmingCharacters(in: .whitespaces)
        let f = DateFormatter(); f.locale = Locale(identifier: "en_US_POSIX")
        for p in ["EEE, d MMM yyyy HH:mm:ss Z", "d MMM yyyy HH:mm:ss Z", "EEE, d MMM yyyy HH:mm Z", "EEE, d MMM yy HH:mm:ss Z", "EEE, d MMM yyyy HH:mm:ss zzz"] {
            f.dateFormat = p
            if let d = f.date(from: t) { return d }
        }
        return nil
    }

    // ------------------------------------------------------------ html helpers
    static func htmlToText(_ h: String) -> String {
        var s = h.replacingOccurrences(of: "(?is)<(script|style)[^>]*>.*?</\\1>", with: "", options: .regularExpression)
        s = s.replacingOccurrences(of: "(?i)<br\\s*/?>|</p>|</div>|</tr>|</h[1-6]>|</li>", with: "\n", options: .regularExpression)
        s = s.replacingOccurrences(of: "<[^>]+>", with: "", options: .regularExpression)
        for (a, b) in [("&nbsp;", " "), ("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">"), ("&quot;", "\""), ("&#39;", "'")] { s = s.replacingOccurrences(of: a, with: b) }
        s = s.replacingOccurrences(of: "[ \\t]+\n", with: "\n", options: .regularExpression).replacingOccurrences(of: "\n{3,}", with: "\n\n", options: .regularExpression)
        return s.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    /// remote pictures and scripts off: an e-mail can't tell the sender you opened it
    static func safeHtml(_ h: String, images: Bool) -> String {
        var s = h.replacingOccurrences(of: "(?is)<script[^>]*>.*?</script>", with: "", options: .regularExpression)
        s = s.replacingOccurrences(of: "(?i)\\son[a-z]+\\s*=\\s*(\"[^\"]*\"|'[^']*'|[^\\s>]+)", with: "", options: .regularExpression)
        if !images {
            s = s.replacingOccurrences(of: "(?i)(<img[^>]*?\\s)src\\s*=\\s*(\"https?:[^\"]*\"|'https?:[^']*')", with: "$1data-blocked=$2", options: .regularExpression)
            s = s.replacingOccurrences(of: "(?i)url\\(\\s*['\"]?https?:[^)]*\\)", with: "none", options: .regularExpression)
        }
        return s
    }
    static func hasRemoteImages(_ h: String) -> Bool {
        rx("(?i)<img[^>]+src\\s*=\\s*[\"']https?:", h) != nil || rx("(?i)url\\(\\s*['\"]?https?:", h) != nil
    }

    static func re(_ s: String) -> String { let l = s.trimmingCharacters(in: .whitespaces).lowercased(); return l.hasPrefix("re:") || l.hasPrefix("aw:") ? s : "Re: " + s }
    static func fwd(_ s: String) -> String { s.trimmingCharacters(in: .whitespaces).lowercased().hasPrefix("fwd:") ? s : "Fwd: " + s }
    static func quote(_ m: Message) -> String {
        let df = DateFormatter(); df.dateStyle = .medium; df.timeStyle = .short
        return "\n\nOn \(m.date.map(df.string) ?? ""), \(m.from) wrote:\n" + m.text.trimmingCharacters(in: .whitespacesAndNewlines).components(separatedBy: "\n").map { "> " + $0 }.joined(separator: "\n")
    }

    // ------------------------------------------------------------ writing
    static func word(_ s: String) -> String {
        s.canBeConverted(to: .ascii) && !s.contains("=?") ? s : "=?UTF-8?B?" + Data(s.utf8).base64EncodedString() + "?="
    }
    private static func b64(_ d: Data) -> String { d.base64EncodedString(options: [.lineLength76Characters, .endLineWithCarriageReturn, .endLineWithLineFeed]) }

    static func build(fromName: String, from: String, to: String, cc: String, subject: String, body: String,
                      files: [(String, Data)], inReplyTo: String?) -> Data {
        let df = DateFormatter(); df.locale = Locale(identifier: "en_US_POSIX"); df.dateFormat = "EEE, d MMM yyyy HH:mm:ss Z"
        let host = from.split(separator: "@").last.map(String.init) ?? "digonto.local"
        var h = "From: " + (fromName.isEmpty ? from : "\(word(fromName)) <\(from)>") + "\r\n"
        h += "To: \(addresses(to).joined(separator: ", "))\r\n"
        if !addresses(cc).isEmpty { h += "Cc: \(addresses(cc).joined(separator: ", "))\r\n" }
        h += "Subject: \(word(subject))\r\nDate: \(df.string(from: Date()))\r\nMessage-ID: <\(UUID().uuidString.lowercased())@\(host)>\r\n"
        if let r = inReplyTo { h += "In-Reply-To: \(r)\r\nReferences: \(r)\r\n" }
        h += "MIME-Version: 1.0\r\nX-Mailer: Digonto Mail\r\n"
        let textPart = "Content-Type: text/plain; charset=UTF-8\r\nContent-Transfer-Encoding: base64\r\n\r\n" + b64(Data(body.utf8)) + "\r\n"
        if files.isEmpty { return Data((h + textPart).utf8) }
        let boundary = "dg-" + UUID().uuidString
        var s = h + "Content-Type: multipart/mixed; boundary=\"\(boundary)\"\r\n\r\nThis is a message in MIME format.\r\n"
        s += "--\(boundary)\r\n" + textPart
        for (name, d) in files {
            let safe = name.replacingOccurrences(of: "\"", with: "")
            s += "--\(boundary)\r\nContent-Type: application/octet-stream; name=\"\(word(safe))\"\r\nContent-Transfer-Encoding: base64\r\n"
            s += "Content-Disposition: attachment; filename=\"\(word(safe))\"\r\n\r\n" + b64(d) + "\r\n"
        }
        return Data((s + "--\(boundary)--\r\n").utf8)
    }
}
