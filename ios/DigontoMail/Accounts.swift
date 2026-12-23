import Foundation
import Security

/// one mail account; the password is kept in the iPhone's Keychain (this device only)
struct Account: Codable, Identifiable, Hashable {
    var id = String(UUID().uuidString.prefix(12))
    var email = "", name = ""
    var imapHost = "", imapPort = 993
    var smtpHost = "", smtpPort = 465, smtpSecurity = "ssl"     // ssl | starttls
    var user = ""
    var login: String { user.isEmpty ? email : user }
}

/// the same provider presets as the desktop and Android apps
enum Presets {
    struct P { let imap: String, imapPort: Int, smtp: String, smtpPort: Int, sec: String, note: String }

    private static let gmail = P(imap: "imap.gmail.com", imapPort: 993, smtp: "smtp.gmail.com", smtpPort: 465, sec: "ssl", note: "Gmail needs an app password (Google account › Security › 2-Step Verification › App passwords).")
    private static let gmx = P(imap: "imap.gmx.net", imapPort: 993, smtp: "mail.gmx.net", smtpPort: 465, sec: "ssl", note: "GMX: switch on POP3/IMAP in GMX's settings first.")
    private static let yahoo = P(imap: "imap.mail.yahoo.com", imapPort: 993, smtp: "smtp.mail.yahoo.com", smtpPort: 465, sec: "ssl", note: "Yahoo needs an app password (Account security › Generate app password).")
    private static let icloud = P(imap: "imap.mail.me.com", imapPort: 993, smtp: "smtp.mail.me.com", smtpPort: 587, sec: "starttls", note: "iCloud needs an app-specific password (account.apple.com › Sign-in and security).")
    private static let posteo = P(imap: "posteo.de", imapPort: 993, smtp: "posteo.de", smtpPort: 465, sec: "ssl", note: "")

    static let all: [String: P] = [
        "gmail.com": gmail, "googlemail.com": gmail,
        "gmx.de": gmx, "gmx.net": gmx, "gmx.at": gmx, "gmx.com": P(imap: "imap.gmx.com", imapPort: 993, smtp: "mail.gmx.com", smtpPort: 465, sec: "ssl", note: gmx.note),
        "web.de": P(imap: "imap.web.de", imapPort: 993, smtp: "smtp.web.de", smtpPort: 587, sec: "starttls", note: "WEB.DE: switch on POP3/IMAP in WEB.DE's settings first."),
        "t-online.de": P(imap: "secureimap.t-online.de", imapPort: 993, smtp: "securesmtp.t-online.de", smtpPort: 465, sec: "ssl", note: "Telekom: use the e-mail password (not the login password) from the Telekom e-mail centre."),
        "yahoo.com": yahoo, "yahoo.de": yahoo,
        "icloud.com": icloud, "me.com": icloud, "mac.com": icloud,
        "mailbox.org": P(imap: "imap.mailbox.org", imapPort: 993, smtp: "smtp.mailbox.org", smtpPort: 465, sec: "ssl", note: ""),
        "posteo.de": posteo, "posteo.net": posteo,
    ]
    static let oauthOnly: Set<String> = ["outlook.com", "hotmail.com", "hotmail.de", "live.com", "live.de", "msn.com", "outlook.de"]
    static let proton: Set<String> = ["proton.me", "protonmail.com", "pm.me"]

    static func domain(_ email: String) -> String { email.split(separator: "@").dropFirst().first.map { $0.trimmingCharacters(in: .whitespaces).lowercased() } ?? "" }
    static func guess(_ email: String) -> P { let d = domain(email); return all[d] ?? P(imap: "imap.\(d)", imapPort: 993, smtp: "smtp.\(d)", smtpPort: 465, sec: "ssl", note: "") }
    static func warning(_ email: String) -> String? {
        let d = domain(email)
        if oauthOnly.contains(d) { return "Outlook / Hotmail accounts only allow Microsoft's own sign-in (no app passwords). They do not work in Digonto Mail yet." }
        if proton.contains(d) { return "Proton Mail only works through Proton Mail Bridge, which does not exist on phones. Use the Proton app for this address." }
        return nil
    }
}

enum AccountStore {
    static func all() -> [Account] {
        guard let d = UserDefaults.standard.data(forKey: "accounts"), let l = try? JSONDecoder().decode([Account].self, from: d) else { return [] }
        return l
    }
    static func save(_ acc: Account, password: String?) {
        var l = all().filter { $0.id != acc.id }; l.append(acc)
        UserDefaults.standard.set(try? JSONEncoder().encode(l), forKey: "accounts")
        if let password { setPassword(acc.id, password) }
    }
    static func remove(_ id: String) {
        UserDefaults.standard.set(try? JSONEncoder().encode(all().filter { $0.id != id }), forKey: "accounts")
        SecItemDelete(query(id) as CFDictionary)
    }

    private static func query(_ id: String) -> [String: Any] {
        [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: "dev.digonto.mail", kSecAttrAccount as String: id]
    }
    static func setPassword(_ id: String, _ pw: String) {
        SecItemDelete(query(id) as CFDictionary)
        var q = query(id)
        q[kSecValueData as String] = Data(pw.utf8)
        q[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        SecItemAdd(q as CFDictionary, nil)
    }
    static func password(_ id: String) -> String {
        var q = query(id)
        q[kSecReturnData as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var out: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let d = out as? Data else { return "" }
        return String(decoding: d, as: UTF8.self)
    }
}
