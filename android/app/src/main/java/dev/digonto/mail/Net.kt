package dev.digonto.mail

import com.sun.mail.imap.IMAPFolder
import java.io.File
import java.text.DateFormat
import java.util.Date
import java.util.Properties
import javax.activation.DataHandler
import javax.activation.FileDataSource
import javax.mail.Address
import javax.mail.FetchProfile
import javax.mail.Flags
import javax.mail.Folder
import javax.mail.Message
import javax.mail.Multipart
import javax.mail.Part
import javax.mail.Session
import javax.mail.Store
import javax.mail.Transport
import javax.mail.UIDFolder
import javax.mail.internet.InternetAddress
import javax.mail.internet.MimeBodyPart
import javax.mail.internet.MimeMessage
import javax.mail.internet.MimeMultipart
import javax.mail.internet.MimeUtility
import javax.mail.search.BodyTerm
import javax.mail.search.FromStringTerm
import javax.mail.search.OrTerm
import javax.mail.search.SubjectTerm

data class Header(val uid: Long, val from: String, val subject: String, val date: Date?, val seen: Boolean, val flagged: Boolean, val attach: Boolean)
data class Attachment(val name: String, val size: Int, val index: Int)
data class Opened(val uid: Long, val from: String, val to: String, val cc: String, val subject: String, val date: Date?, val text: String, val html: String?,
                  val attachments: List<Attachment>, val messageId: String?, val replyTo: String)

/** message text helpers (plain Kotlin: unit-tested) */
object Text {
    fun who(a: Array<Address>?): String = a?.joinToString(", ") { (it as? InternetAddress)?.let { x -> x.personal?.takeIf { p -> p.isNotBlank() } ?: x.address } ?: it.toString() } ?: ""
    fun full(a: Array<Address>?): String = a?.joinToString(", ") { it.toString() } ?: ""

    fun quote(o: Opened): String {
        val head = "On ${o.date?.let { DateFormat.getDateTimeInstance(DateFormat.MEDIUM, DateFormat.SHORT).format(it) } ?: ""}, ${o.from} wrote:"
        return "\n\n$head\n" + o.text.trimEnd().lines().joinToString("\n") { "> $it" }
    }

    fun re(subject: String) = if (subject.trim().lowercase().let { it.startsWith("re:") || it.startsWith("aw:") }) subject else "Re: $subject"
    fun fwd(subject: String) = if (subject.trim().lowercase().startsWith("fwd:")) subject else "Fwd: $subject"

    fun htmlToText(h: String): String = h.replace(Regex("(?is)<(script|style)[^>]*>.*?</\\1>"), "")
        .replace(Regex("(?i)<br\\s*/?>|</p>|</div>|</tr>|</h[1-6]>|</li>"), "\n").replace(Regex("<[^>]+>"), "")
        .replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", "\"").replace("&#39;", "'")
        .replace(Regex("[ \\t]+\n"), "\n").replace(Regex("\n{3,}"), "\n\n").trim()

    /** remote pictures and scripts off: an e-mail can't tell the sender you opened it */
    fun safeHtml(h: String, images: Boolean): String {
        var s = h.replace(Regex("(?is)<script[^>]*>.*?</script>"), "").replace(Regex("(?i)\\son[a-z]+\\s*=\\s*(\"[^\"]*\"|'[^']*'|[^\\s>]+)"), "")
        if (!images) s = s.replace(Regex("(?i)(<img[^>]*?\\s)src\\s*=\\s*(\"https?:[^\"]*\"|'https?:[^']*')"), "$1data-blocked=$2")
            .replace(Regex("(?i)url\\(\\s*['\"]?https?:[^)]*\\)"), "none")
        return s
    }

    fun hasRemoteImages(h: String) = Regex("(?i)<img[^>]+src\\s*=\\s*[\"']https?:").containsMatchIn(h) || Regex("(?i)url\\(\\s*['\"]?https?:").containsMatchIn(h)
}

/** IMAP + SMTP for one account (blocking: call from a background thread) */
class Mail(private val acc: Account, private val password: String) {
    private var store: Store? = null
    private val props = Properties().apply {
        put("mail.imaps.host", acc.imapHost); put("mail.imaps.port", acc.imapPort.toString())
        put("mail.imaps.connectiontimeout", "15000"); put("mail.imaps.timeout", "30000"); put("mail.imaps.ssl.checkserveridentity", "true")
        put("mail.smtp.host", acc.smtpHost); put("mail.smtp.port", acc.smtpPort.toString()); put("mail.smtp.auth", "true")
        put("mail.smtp.connectiontimeout", "15000"); put("mail.smtp.timeout", "30000"); put("mail.smtp.ssl.checkserveridentity", "true")
        if (acc.smtpSecurity == "ssl") put("mail.smtp.ssl.enable", "true") else { put("mail.smtp.starttls.enable", "true"); put("mail.smtp.starttls.required", "true") }
        put("mail.mime.address.strict", "false")
    }
    private val session: Session = Session.getInstance(props)

    private fun store(): Store {
        store?.let { if (it.isConnected) return it }
        val s = session.getStore("imaps")
        s.connect(acc.imapHost, acc.imapPort, acc.login, password)
        store = s
        return s
    }

    fun test() { store(); session.getTransport("smtp").use { it.connect(acc.smtpHost, acc.smtpPort, acc.login, password) } }

    fun close() { runCatching { store?.close() } }

    /** folder full names, the inbox first, then the usual ones */
    fun folders(): List<String> {
        val all = store().defaultFolder.list("*").filter { it.type and Folder.HOLDS_MESSAGES != 0 }.map { it.fullName }
        val order = listOf("inbox", "sent", "drafts", "archive", "spam", "junk", "trash")
        return all.sortedWith(compareBy({ n -> order.indexOfFirst { n.lowercase().contains(it) }.let { if (it < 0) 99 else it } }, { it.lowercase() }))
    }

    private fun open(name: String, write: Boolean = false): IMAPFolder {
        val f = store().getFolder(name) as IMAPFolder
        if (!f.isOpen) f.open(if (write) Folder.READ_WRITE else Folder.READ_ONLY)
        else if (write && f.mode != Folder.READ_WRITE) { f.close(false); f.open(Folder.READ_WRITE) }
        return f
    }

    fun list(folder: String, count: Int = 50, search: String? = null): List<Header> {
        val f = open(folder)
        val msgs: Array<Message> = if (!search.isNullOrBlank()) f.search(OrTerm(arrayOf(SubjectTerm(search), FromStringTerm(search), BodyTerm(search))))
            else { val n = f.messageCount; if (n == 0) emptyArray() else f.getMessages(maxOf(1, n - count + 1), n) }
        val fp = FetchProfile().apply { add(FetchProfile.Item.ENVELOPE); add(FetchProfile.Item.FLAGS); add(UIDFolder.FetchProfileItem.UID); add(FetchProfile.Item.CONTENT_INFO) }
        f.fetch(msgs, fp)
        return msgs.reversed().take(if (search.isNullOrBlank()) count else 100).map { m ->
            Header(f.getUID(m), Text.who(m.from), m.subject ?: "(no subject)", m.receivedDate ?: m.sentDate, m.isSet(Flags.Flag.SEEN), m.isSet(Flags.Flag.FLAGGED),
                runCatching { m.isMimeType("multipart/mixed") }.getOrDefault(false))
        }
    }

    fun read(folder: String, uid: Long, markSeen: Boolean = true): Opened {
        val f = open(folder, write = markSeen)
        val m = f.getMessageByUID(uid) ?: throw IllegalStateException("The message is gone.")
        if (markSeen) runCatching { m.setFlag(Flags.Flag.SEEN, true) }
        var text: String? = null; var html: String? = null
        val atts = ArrayList<Attachment>(); var idx = 0
        fun walk(p: Part) {
            val disp = runCatching { p.disposition }.getOrNull()
            when {
                p.isMimeType("multipart/*") -> { val mp = p.content as Multipart; for (i in 0 until mp.count) walk(mp.getBodyPart(i)) }
                disp.equals(Part.ATTACHMENT, true) || (p.fileName != null && !p.isMimeType("text/*")) -> {
                    atts.add(Attachment(runCatching { MimeUtility.decodeText(p.fileName) }.getOrDefault(p.fileName ?: "attachment"), p.size, idx))
                }
                p.isMimeType("text/plain") && text == null -> text = p.content.toString()
                p.isMimeType("text/html") && html == null -> html = p.content.toString()
            }
            idx++
        }
        walk(m)
        val mm = m as MimeMessage
        return Opened(uid, Text.full(m.from), Text.full(m.getRecipients(Message.RecipientType.TO)), Text.full(m.getRecipients(Message.RecipientType.CC)),
            m.subject ?: "(no subject)", m.receivedDate ?: m.sentDate, text ?: html?.let { Text.htmlToText(it) } ?: "", html, atts, mm.messageID,
            Text.full(m.replyTo ?: m.from))
    }

    /** write attachment number `index` (as counted by read) into a file */
    fun saveAttachment(folder: String, uid: Long, index: Int, out: java.io.OutputStream) {
        val m = open(folder).getMessageByUID(uid) ?: throw IllegalStateException("The message is gone.")
        var i = 0
        fun walk(p: Part): Boolean {
            if (p.isMimeType("multipart/*")) { val mp = p.content as Multipart; for (k in 0 until mp.count) if (walk(mp.getBodyPart(k))) return true; i++; return false }
            if (i == index) { p.inputStream.use { it.copyTo(out) }; return true }
            i++; return false
        }
        if (!walk(m)) throw IllegalStateException("Attachment not found.")
    }

    fun setFlag(folder: String, uid: Long, flag: Flags.Flag, on: Boolean) { open(folder, true).getMessageByUID(uid)?.setFlag(flag, on) }

    /** to the Trash folder (or deleted, if there is none / we are in it) */
    fun delete(folder: String, uid: Long) {
        val f = open(folder, true)
        val m = f.getMessageByUID(uid) ?: return
        val trash = runCatching { folders().firstOrNull { it.lowercase().contains("trash") || it.lowercase().contains("papierkorb") || it.lowercase().contains("bin") } }.getOrNull()
        if (trash != null && trash != folder) f.copyMessages(arrayOf(m), store().getFolder(trash))
        m.setFlag(Flags.Flag.DELETED, true)
        f.expunge()
    }

    fun send(to: String, cc: String, bcc: String, subject: String, body: String, files: List<Pair<File, String>>, inReplyTo: String?) {
        val msg = MimeMessage(session)
        msg.setFrom(InternetAddress(acc.email, acc.name.ifBlank { null }, "UTF-8"))
        msg.setRecipients(Message.RecipientType.TO, InternetAddress.parse(to, false))
        if (cc.isNotBlank()) msg.setRecipients(Message.RecipientType.CC, InternetAddress.parse(cc, false))
        if (bcc.isNotBlank()) msg.setRecipients(Message.RecipientType.BCC, InternetAddress.parse(bcc, false))
        msg.setSubject(subject, "UTF-8")
        msg.sentDate = Date()
        if (inReplyTo != null) { msg.setHeader("In-Reply-To", inReplyTo); msg.setHeader("References", inReplyTo) }
        msg.setHeader("X-Mailer", "Digonto Mail")
        if (files.isEmpty()) msg.setText(body, "UTF-8")
        else {
            val mp = MimeMultipart()
            mp.addBodyPart(MimeBodyPart().apply { setText(body, "UTF-8") })
            for ((f, name) in files) mp.addBodyPart(MimeBodyPart().apply { dataHandler = DataHandler(FileDataSource(f)); fileName = MimeUtility.encodeText(name, "UTF-8", null) })
            msg.setContent(mp)
        }
        msg.saveChanges()
        Transport.send(msg, acc.login, password)
        // keep a copy in Sent (Gmail does this by itself)
        if (!acc.imapHost.contains("gmail")) runCatching {
            val sent = folders().firstOrNull { it.lowercase().contains("sent") || it.lowercase().contains("gesendet") } ?: return
            val f = store().getFolder(sent); f.open(Folder.READ_WRITE); msg.setFlag(Flags.Flag.SEEN, true); f.appendMessages(arrayOf(msg)); f.close(false)
        }
    }
}
