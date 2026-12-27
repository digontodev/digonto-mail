import SwiftUI
import UIKit
import WebKit
import UniformTypeIdentifiers

// Digonto Mail for iPhone and iPad: your own mail accounts over IMAP/SMTP, no account with us, no tracking pictures.

enum Dg {
    /// cards and bars: white in light mode, dark plum in dark mode
    static let card = dyn(0xFFFFFF, 0x221A36)
    static let wineFixed = Color(red: 0x8A / 255, green: 0x21 / 255, blue: 0x50 / 255)
    /// a colour that follows the device: light-mode value, dark-mode value
    static func dyn(_ light: UInt32, _ dark: UInt32) -> Color {
        func c(_ v: UInt32) -> UIColor { UIColor(red: CGFloat((v >> 16) & 255) / 255, green: CGFloat((v >> 8) & 255) / 255, blue: CGFloat(v & 255) / 255, alpha: 1) }
        return Color(UIColor { $0.userInterfaceStyle == .dark ? c(dark) : c(light) })
    }
    static let night = Color(red: 0x1D / 255, green: 0x15 / 255, blue: 0x48 / 255)
    static let plum = Color(red: 0x4A / 255, green: 0x1F / 255, blue: 0x6E / 255)
    static let wine = dyn(0x8A2150, 0xFF8FA8)      // text/icons: wine in light, soft rose in dark
    static let ink = dyn(0x1B1040, 0xF3EEFA)
    static let soft = dyn(0x8A7FA6, 0xA99FC4)
    static let paper = dyn(0xF6F2FA, 0x2B2240)
    static let rose = Color(red: 1, green: 0x6F / 255, blue: 0x8E / 255)
    static let amber = Color(red: 1, green: 0xB0 / 255, blue: 0x5A / 255)
    static let deep = dyn(0x2A1241, 0xFFFFFF)
    static let dusk = LinearGradient(colors: [night, plum, wineFixed], startPoint: .topLeading, endPoint: .bottomTrailing)
    static let main = LinearGradient(colors: [rose, amber], startPoint: .leading, endPoint: .trailing)
}

@main
struct DigontoMailApp: App {
    @StateObject private var box = MailBox()
    var body: some Scene {
        WindowGroup {
            OpeningHost(title: "Digonto Mail") {
                RootView().environmentObject(box).tint(Dg.wine)
                    .onOpenURL { box.mailto($0) }
        
            }
        }
    }
}

/// the chosen account, its connection and what the screens share
@MainActor
final class MailBox: ObservableObject {
    @Published var accounts: [Account] = AccountStore.all()
    @Published var current: Account?
    @Published var folders: [String] = ["INBOX"]
    @Published var folder = "INBOX"
    @Published var compose: Draft?
    private var clients: [String: Imap] = [:]

    init() { current = accounts.first(where: { $0.id == UserDefaults.standard.string(forKey: "current") }) ?? accounts.first }

    func imap(_ a: Account) -> Imap {
        if let c = clients[a.id] { return c }
        let c = Imap(a, AccountStore.password(a.id)); clients[a.id] = c; return c
    }
    func choose(_ a: Account) {
        current = a; folder = "INBOX"; folders = ["INBOX"]
        UserDefaults.standard.set(a.id, forKey: "current")
    }
    func reload() {
        accounts = AccountStore.all()
        for (_, c) in clients { Task { await c.close() } }
        clients = [:]
        if let c = current { current = accounts.first { $0.id == c.id } ?? accounts.first } else { current = accounts.first }
    }
    func mailto(_ u: URL) {
        guard u.scheme == "mailto" else { return }
        let c = URLComponents(url: u, resolvingAgainstBaseURL: false)
        var d = Draft()
        d.to = c?.path ?? ""
        for q in c?.queryItems ?? [] {
            switch q.name.lowercased() { case "subject": d.subject = q.value ?? ""; case "body": d.body = q.value ?? ""; case "cc": d.cc = q.value ?? ""; default: break }
        }
        compose = d
    }
    static func label(_ f: String) -> String {
        if f.uppercased() == "INBOX" { return "Inbox" }
        let last = f.split(whereSeparator: { $0 == "/" || $0 == "." }).last.map(String.init) ?? f
        return utf7(last)
    }
    /// IMAP folder names are in "modified UTF-7" (&AOQ- = ä)
    static func utf7(_ s: String) -> String {
        guard s.contains("&") else { return s }
        var out = "", i = s.startIndex
        while i < s.endIndex {
            if s[i] == "&", let end = s[i...].firstIndex(of: "-") {
                let chunk = s[s.index(after: i)..<end]
                if chunk.isEmpty { out += "&" } else {
                    var b = chunk.replacingOccurrences(of: ",", with: "/"); while b.count % 4 != 0 { b += "=" }
                    if let d = Data(base64Encoded: b), let t = String(data: d, encoding: .utf16BigEndian) { out += t } else { out += s[i...end] }
                }
                i = s.index(after: end)
            } else { out.append(s[i]); i = s.index(after: i) }
        }
        return out
    }
}

struct Draft: Identifiable {
    let id = UUID()
    var to = "", cc = "", subject = "", body = ""
    var inReplyTo: String?
    var files: [(String, Data)] = []
}

struct RootView: View {
    @EnvironmentObject var box: MailBox
    var body: some View {
        Group {
            if let a = box.current { MailboxView(acc: a).id(a.id) }
            else { NavigationStack { AccountEditor(acc: nil, first: true) } }
        }
        .sheet(item: $box.compose) { d in ComposeView(draft: d) }
    }
}

// ---------------------------------------------------------------- the list

struct MailboxView: View {
    let acc: Account
    @EnvironmentObject var box: MailBox
    @State private var items: [Header] = []
    @State private var loading = false
    @State private var error: String?
    @State private var search = ""
    @State private var editing: Account?
    @State private var adding = false
    @State private var drawer = false

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                head
                List {
                    if let error { Text(error).foregroundStyle(.red).font(.callout) }
                    ForEach(items) { h in
                        NavigationLink(value: h) { row(h) }
                            .swipeActions(edge: .trailing) {
                                Button(role: .destructive) { Task { await delete(h) } } label: { Label("Delete", systemImage: "trash") }
                            }
                            .swipeActions(edge: .leading) {
                                Button { Task { await star(h) } } label: { Label(h.flagged ? "Unstar" : "Star", systemImage: "star") }.tint(Dg.amber)
                            }
                    }
                    if items.isEmpty && !loading && error == nil { Text(search.isEmpty ? "No messages here." : "Nothing found.").foregroundStyle(Dg.soft) }
                }
                .listStyle(.plain)
                .overlay { if loading && items.isEmpty { ProgressView() } }
                .refreshable { await load() }
                .searchable(text: $search, prompt: "Search sender, subject, text")
                .onSubmit(of: .search) { Task { await load() } }
                .onChange(of: search) { _, v in if v.isEmpty { Task { await load() } } }
            }
            .overlay { if drawer { side } }
            .animation(.easeOut(duration: 0.2), value: drawer)
            .navigationBarHidden(true)
            .navigationDestination(for: Header.self) { h in ReadView(acc: acc, folder: box.folder, header: h) { await load() } }
            .task { await start() }
            .sheet(item: $editing) { a in NavigationStack { AccountEditor(acc: a, first: false) } }
            .sheet(isPresented: $adding) { NavigationStack { AccountEditor(acc: nil, first: false) } }
        }
    }

    private func initial(_ a: Account) -> String { String(a.email.first ?? "?").uppercased() }

    private func avatar(_ a: Account, size: CGFloat) -> some View {
        Text(initial(a)).font(.system(size: size * 0.42, weight: .bold)).foregroundStyle(.white)
            .frame(width: size, height: size).background(Circle().fill(Dg.main))
    }

    /** top bar: the account picture on the left (like Outlook) opens accounts, folders and settings */
    private var head: some View {
        HStack(spacing: 12) {
            Button { drawer = true } label: {
                HStack(spacing: 12) {
                    avatar(acc, size: 42).overlay(Circle().stroke(.white.opacity(0.4), lineWidth: 2))
                    VStack(alignment: .leading, spacing: 2) {
                        Text(MailBox.label(box.folder)).font(.title2.bold())
                        Text(acc.email).font(.caption).opacity(0.8).lineLimit(1)
                    }.foregroundStyle(.white)
                }
            }.accessibilityLabel("Accounts and folders")
            Spacer()
            Button { box.compose = Draft() } label: {
                Image(systemName: "square.and.pencil").font(.title3.bold()).foregroundStyle(.white).padding(10).background(Circle().fill(Dg.main))
            }
        }
        .padding(.horizontal, 18).padding(.vertical, 12)
        .background(Dg.dusk.ignoresSafeArea(edges: .top))
    }

    private func icon(_ f: String) -> String {
        let l = f.lowercased()
        if l == "inbox" { return "tray" }
        if l.contains("sent") || l.contains("gesendet") { return "paperplane" }
        if l.contains("draft") || l.contains("entw") { return "doc" }
        if l.contains("trash") || l.contains("papierkorb") || l.contains("bin") { return "trash" }
        if l.contains("spam") || l.contains("junk") { return "exclamationmark.octagon" }
        return "folder"
    }

    /** the side panel that slides in from the left */
    private var side: some View {
        ZStack(alignment: .leading) {
            Color.black.opacity(0.45).ignoresSafeArea().onTapGesture { drawer = false }
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    VStack(alignment: .leading, spacing: 4) {
                        Text("Digonto Mail").font(.title2.bold())
                        Text(acc.email).font(.caption).opacity(0.85)
                    }.foregroundStyle(.white).frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 20).padding(.top, 24).padding(.bottom, 18).background(Dg.dusk)
                    sectionTitle("Accounts")
                    ForEach(box.accounts) { a in
                        Button { drawer = false; if a.id != acc.id { box.choose(a) } } label: {
                            HStack(spacing: 12) {
                                avatar(a, size: 38)
                                VStack(alignment: .leading, spacing: 1) {
                                    Text(a.name.isEmpty ? String(a.email.split(separator: "@").first ?? "") : a.name).font(a.id == acc.id ? .body.bold() : .body).foregroundStyle(Dg.ink)
                                    Text(a.email).font(.caption).foregroundStyle(Dg.soft).lineLimit(1)
                                }
                                Spacer()
                                if a.id == acc.id { Image(systemName: "checkmark").foregroundStyle(Dg.rose) }
                            }.padding(.horizontal, 16).padding(.vertical, 8)
                            .background(a.id == acc.id ? Dg.rose.opacity(0.12) : .clear)
                        }
                    }
                    line("plus", "Add an account") { drawer = false; adding = true }
                    sectionTitle("Folders")
                    ForEach(box.folders, id: \.self) { f in
                        line(icon(f), MailBox.label(f), selected: f == box.folder) { drawer = false; box.folder = f; Task { await load() } }
                    }
                    Divider().padding(.vertical, 8)
                    line("gearshape", "Settings of this account") { drawer = false; editing = acc }
                }.padding(.bottom, 24)
            }
            .frame(width: min(340, UIScreen.main.bounds.width * 0.82))
            .background(Dg.card.ignoresSafeArea())
            .transition(.move(edge: .leading))
        }
    }

    private func sectionTitle(_ t: String) -> some View {
        Text(t.uppercased()).font(.caption.bold()).foregroundStyle(Dg.soft).padding(.horizontal, 20).padding(.top, 18).padding(.bottom, 6)
    }

    private func line(_ sf: String, _ t: String, selected: Bool = false, go: @escaping () -> Void) -> some View {
        Button(action: go) {
            HStack(spacing: 14) {
                Image(systemName: sf).frame(width: 24).foregroundStyle(Dg.rose)
                Text(t).font(selected ? .body.bold() : .body).foregroundStyle(Dg.ink)
                Spacer()
            }.padding(.horizontal, 20).padding(.vertical, 12)
            .background(selected ? Dg.rose.opacity(0.12) : .clear)
        }
    }

    private func row(_ h: Header) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            HStack {
                if !h.seen { Circle().fill(Dg.rose).frame(width: 8, height: 8) }
                Text(h.from).font(h.seen ? .body : .body.bold()).foregroundStyle(Dg.ink).lineLimit(1)
                Spacer()
                if h.flagged { Image(systemName: "star.fill").foregroundStyle(Dg.amber).font(.caption) }
                if h.attach { Image(systemName: "paperclip").foregroundStyle(Dg.soft).font(.caption) }
                Text(h.date.map(Self.when) ?? "").font(.caption).foregroundStyle(Dg.soft)
            }
            Text(h.subject).font(.subheadline).foregroundStyle(h.seen ? Dg.soft : Dg.ink).lineLimit(2)
        }.padding(.vertical, 4)
    }

    static func when(_ d: Date) -> String {
        let f = DateFormatter()
        if Calendar.current.isDateInToday(d) { f.timeStyle = .short } else { f.dateStyle = .short }
        return f.string(from: d)
    }

    private func start() async {
        await load()
        if let f = try? await box.imap(acc).folders(), !f.isEmpty { box.folders = f }
    }

    private func load() async {
        loading = true; defer { loading = false }
        do { items = try await box.imap(acc).list(box.folder, search: search); error = nil }
        catch let e { error = e.localizedDescription; await box.imap(acc).close() }
    }
    private func delete(_ h: Header) async {
        do { try await box.imap(acc).delete(box.folder, uid: h.uid); items.removeAll { $0.uid == h.uid } } catch let e { error = e.localizedDescription }
    }
    private func star(_ h: Header) async {
        do {
            try await box.imap(acc).flag(box.folder, uid: h.uid, "\\Flagged", !h.flagged)
            if let i = items.firstIndex(of: h) { items[i].flagged.toggle() }
        } catch let e { error = e.localizedDescription }
    }
}

// ---------------------------------------------------------------- reading

struct ReadView: View {
    let acc: Account, folder: String, header: Header
    let changed: () async -> Void
    @EnvironmentObject var box: MailBox
    @Environment(\.dismiss) private var dismiss
    @State private var msg: Mime.Message?
    @State private var error: String?
    @State private var images = false
    @State private var share: URL?
    @State private var flagged = false
    @State private var askDelete = false

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if let m = msg {
                VStack(alignment: .leading, spacing: 4) {
                    Text(m.subject).font(.title3.bold()).foregroundStyle(Dg.ink)
                    Text(m.from).font(.subheadline).foregroundStyle(Dg.wine)
                    if !m.to.isEmpty { Text("To: " + m.to).font(.caption).foregroundStyle(Dg.soft).lineLimit(2) }
                    if !m.cc.isEmpty { Text("Cc: " + m.cc).font(.caption).foregroundStyle(Dg.soft).lineLimit(2) }
                    if let d = m.date { Text(d.formatted(date: .abbreviated, time: .shortened)).font(.caption).foregroundStyle(Dg.soft) }
                    if !m.attachments.isEmpty {
                        ScrollView(.horizontal, showsIndicators: false) {
                            HStack { ForEach(Array(m.attachments.enumerated()), id: \.offset) { i, a in
                                Button { open(a) } label: {
                                    Label(a.filename ?? "attachment \(i + 1)", systemImage: "paperclip").font(.caption).padding(.horizontal, 10).padding(.vertical, 6)
                                        .background(Capsule().fill(Dg.paper))
                                }
                            } }
                        }
                    }
                    if let h = m.html, !images, Mime.hasRemoteImages(h) {
                        Button("Show pictures (the sender may see that you opened it)") { images = true }.font(.caption)
                    }
                }
                .padding(14)
                Divider()
                if let h = m.html { HtmlView(html: Mime.safeHtml(h, images: images)) }
                else { ScrollView { Text(m.text).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading).padding(14) } }
            } else if let error {
                Text(error).foregroundStyle(.red).padding()
                Spacer()
            } else { ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity) }
        }
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItemGroup(placement: .bottomBar) {
                Button { reply(all: false) } label: { Image(systemName: "arrowshape.turn.up.left") }
                Button { reply(all: true) } label: { Image(systemName: "arrowshape.turn.up.left.2") }
                Button { forward() } label: { Image(systemName: "arrowshape.turn.up.right") }
                Spacer()
                Button { Task { await flag() } } label: { Image(systemName: flagged ? "star.fill" : "star") }
                Button { Task { try? await box.imap(acc).flag(folder, uid: header.uid, "\\Seen", false); await changed(); dismiss() } } label: { Image(systemName: "envelope.badge") }
                Button(role: .destructive) { askDelete = true } label: { Image(systemName: "trash") }
            }
        }
        .confirmationDialog("Delete this message?", isPresented: $askDelete, titleVisibility: .visible) {
            Button("Delete", role: .destructive) { Task { do { try await box.imap(acc).delete(folder, uid: header.uid); await changed(); dismiss() } catch let e { error = e.localizedDescription } } }
        }
        .sheet(item: Binding(get: { share.map { SharedFile(url: $0) } }, set: { share = $0?.url })) { s in ShareSheet(items: [s.url]) }
        .task {
            flagged = header.flagged
            do { msg = try await box.imap(acc).read(folder, uid: header.uid); await changed() }
            catch let e { error = e.localizedDescription; await box.imap(acc).close() }
        }
    }

    private func open(_ a: Mime.Part) {
        let name = (a.filename ?? "attachment").replacingOccurrences(of: "/", with: "-")
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let u = dir.appendingPathComponent(name)
        if (try? a.body.write(to: u)) != nil { share = u }
    }
    private func flag() async {
        do { try await box.imap(acc).flag(folder, uid: header.uid, "\\Flagged", !flagged); flagged.toggle(); await changed() } catch let e { error = e.localizedDescription }
    }
    private func reply(all: Bool) {
        guard let m = msg else { return }
        var d = Draft()
        d.to = m.replyTo
        if all {
            let me = acc.email.lowercased()
            d.cc = (Mime.addresses(m.to) + Mime.addresses(m.cc)).filter { $0.lowercased() != me && !Mime.addresses(m.replyTo).contains($0) }.joined(separator: ", ")
        }
        d.subject = Mime.re(m.subject); d.body = Mime.quote(m); d.inReplyTo = m.messageId
        box.compose = d
    }
    private func forward() {
        guard let m = msg else { return }
        var d = Draft()
        d.subject = Mime.fwd(m.subject)
        d.body = "\n\n---------- Forwarded message ----------\nFrom: \(m.from)\nSubject: \(m.subject)\nTo: \(m.to)\n\n" + m.text
        d.files = m.attachments.enumerated().map { ($1.filename ?? "attachment \($0 + 1)", $1.body) }
        box.compose = d
    }
}

/// the mail's own HTML, with scripts off and links opening outside
struct HtmlView: UIViewRepresentable {
    let html: String
    func makeCoordinator() -> C { C() }
    func makeUIView(context: Context) -> WKWebView {
        let cfg = WKWebViewConfiguration()
        cfg.defaultWebpagePreferences.allowsContentJavaScript = false
        let w = WKWebView(frame: .zero, configuration: cfg)
        w.navigationDelegate = context.coordinator
        return w
    }
    func updateUIView(_ w: WKWebView, context: Context) {
        guard context.coordinator.shown != html else { return }
        context.coordinator.shown = html
        w.loadHTMLString("<meta name=viewport content='width=device-width,initial-scale=1'><style>body{font-family:-apple-system;margin:12px;word-wrap:break-word}img{max-width:100%;height:auto}</style>" + html, baseURL: nil)
    }
    final class C: NSObject, WKNavigationDelegate {
        var shown = ""
        func webView(_ w: WKWebView, decidePolicyFor a: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            if a.navigationType == .linkActivated, let u = a.request.url { UIApplication.shared.open(u); decisionHandler(.cancel) } else { decisionHandler(.allow) }
        }
    }
}

// ---------------------------------------------------------------- writing

struct ComposeView: View {
    @State var draft: Draft
    @EnvironmentObject var box: MailBox
    @Environment(\.dismiss) private var dismiss
    @State private var sending = false
    @State private var error: String?
    @State private var picking = false

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    if box.accounts.count > 1, let cur = box.current {
                        Picker("From", selection: Binding(get: { cur.id }, set: { id in if let a = box.accounts.first(where: { $0.id == id }) { box.choose(a) } })) {
                            ForEach(box.accounts) { Text($0.email).tag($0.id) }
                        }
                    }
                    TextField("To", text: $draft.to).keyboardType(.emailAddress).textInputAutocapitalization(.never).autocorrectionDisabled()
                    TextField("Cc", text: $draft.cc).keyboardType(.emailAddress).textInputAutocapitalization(.never).autocorrectionDisabled()
                    TextField("Subject", text: $draft.subject)
                }
                Section {
                    TextEditor(text: $draft.body).frame(minHeight: 260)
                }
                Section("Attachments") {
                    ForEach(Array(draft.files.enumerated()), id: \.offset) { i, f in
                        HStack { Image(systemName: "paperclip"); Text(f.0).lineLimit(1); Spacer(); Text(ByteCountFormatter.string(fromByteCount: Int64(f.1.count), countStyle: .file)).foregroundStyle(Dg.soft) }
                    }.onDelete { draft.files.remove(atOffsets: $0) }
                    Button("Add a file…") { picking = true }
                }
                if let error { Text(error).foregroundStyle(.red) }
            }
            .navigationTitle(draft.subject.isEmpty ? "New message" : draft.subject)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    if sending { ProgressView() } else { Button("Send") { Task { await send() } }.disabled(Mime.addresses(draft.to).isEmpty) }
                }
            }
            .fileImporter(isPresented: $picking, allowedContentTypes: [.item], allowsMultipleSelection: true) { r in
                guard case .success(let urls) = r else { return }
                for u in urls {
                    let ok = u.startAccessingSecurityScopedResource(); defer { if ok { u.stopAccessingSecurityScopedResource() } }
                    if let d = try? Data(contentsOf: u) { draft.files.append((u.lastPathComponent, d)) }
                }
            }
        }
    }

    private func send() async {
        guard let acc = box.current else { return }
        sending = true; defer { sending = false }
        let raw = Mime.build(fromName: acc.name, from: acc.email, to: draft.to, cc: draft.cc, subject: draft.subject, body: draft.body, files: draft.files, inReplyTo: draft.inReplyTo)
        do {
            try await Smtp.send(acc, AccountStore.password(acc.id), raw: raw, from: acc.email, to: Mime.addresses(draft.to) + Mime.addresses(draft.cc))
            // keep a copy in Sent (Gmail does this by itself)
            if !acc.imapHost.contains("gmail") { try? await box.imap(acc).appendSent(raw) }
            dismiss()
        } catch let e { error = e.localizedDescription }
    }
}

// ---------------------------------------------------------------- accounts

struct AccountEditor: View {
    let acc: Account?
    let first: Bool
    @EnvironmentObject var box: MailBox
    @Environment(\.dismiss) private var dismiss
    @State private var a = Account()
    @State private var password = ""
    @State private var advanced = false
    @State private var busy = false
    @State private var error: String?
    @State private var askRemove = false

    var body: some View {
        Form {
            if first {
                Section {
                    Text("Your own mail, on your phone. Digonto has no account and sees nothing: the app talks straight to your mail provider.").font(.callout).foregroundStyle(Dg.soft)
                }
            }
            Section("Account") {
                TextField("E-mail address", text: $a.email).keyboardType(.emailAddress).textInputAutocapitalization(.never).autocorrectionDisabled()
                    .onChange(of: a.email) { _, v in if acc == nil { fill(v) } }
                TextField("Your name (shown to others)", text: $a.name)
                SecureField(acc == nil ? "Password or app password" : "Password (empty = keep the old one)", text: $password)
                if let w = Presets.warning(a.email) { Text(w).font(.caption).foregroundStyle(.red) }
                else if !Presets.guess(a.email).note.isEmpty { Text(Presets.guess(a.email).note).font(.caption).foregroundStyle(Dg.soft) }
            }
            Section {
                DisclosureGroup("Server settings", isExpanded: $advanced) {
                    TextField("Incoming (IMAP) server", text: $a.imapHost).textInputAutocapitalization(.never).autocorrectionDisabled()
                    TextField("IMAP port", value: $a.imapPort, format: .number.grouping(.never)).keyboardType(.numberPad)
                    TextField("Outgoing (SMTP) server", text: $a.smtpHost).textInputAutocapitalization(.never).autocorrectionDisabled()
                    TextField("SMTP port", value: $a.smtpPort, format: .number.grouping(.never)).keyboardType(.numberPad)
                    Picker("SMTP security", selection: $a.smtpSecurity) { Text("SSL/TLS").tag("ssl"); Text("STARTTLS").tag("starttls") }
                    TextField("User name (if not the address)", text: $a.user).textInputAutocapitalization(.never).autocorrectionDisabled()
                }
            }
            if let error { Section { Text(error).foregroundStyle(.red) } }
            Section {
                Button { Task { await save() } } label: {
                    HStack { Spacer(); if busy { ProgressView() } else { Text("Check and save").bold() }; Spacer() }
                }.disabled(busy || !a.email.contains("@") || (acc == nil && password.isEmpty))
                if acc != nil { Button("Remove this account", role: .destructive) { askRemove = true } }
            }
        }
        .navigationTitle(acc == nil ? "Add a mail account" : "Account")
        .toolbar { if !first { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } } } }
        .onAppear { if let acc { a = acc } }
        .confirmationDialog("Remove \(a.email) from this phone?", isPresented: $askRemove, titleVisibility: .visible) {
            Button("Remove", role: .destructive) { AccountStore.remove(a.id); box.reload(); dismiss() }
        }
    }

    private func fill(_ email: String) {
        guard email.contains("@") else { return }
        let p = Presets.guess(email)
        a.imapHost = p.imap; a.imapPort = p.imapPort; a.smtpHost = p.smtp; a.smtpPort = p.smtpPort; a.smtpSecurity = p.sec
    }

    private func save() async {
        busy = true; defer { busy = false }
        a.email = a.email.trimmingCharacters(in: .whitespaces)
        if a.imapHost.isEmpty { fill(a.email) }
        let pw = password.isEmpty ? AccountStore.password(a.id) : password
        do {
            let test = Imap(a, pw)
            try await test.test()
            await test.close()
            AccountStore.save(a, password: password.isEmpty ? nil : password)
            box.reload()
            if box.current == nil || first { box.choose(a) }
            if !first { dismiss() }
        } catch let e { error = e.localizedDescription; advanced = true }
    }
}

struct SharedFile: Identifiable { let url: URL; var id: String { url.path } }

struct ShareSheet: UIViewControllerRepresentable {
    let items: [Any]
    func makeUIViewController(context: Context) -> UIActivityViewController { UIActivityViewController(activityItems: items, applicationActivities: nil) }
    func updateUIViewController(_ vc: UIActivityViewController, context: Context) {}
}
