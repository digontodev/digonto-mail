package dev.digonto.mail

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import org.json.JSONArray
import org.json.JSONObject
import java.security.KeyStore
import java.util.UUID
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** one mail account; the password is kept encrypted with a key locked in the phone's hardware key store */
data class Account(
    val id: String = UUID.randomUUID().toString().take(12),
    val email: String = "", val name: String = "",
    val imapHost: String = "", val imapPort: Int = 993,
    val smtpHost: String = "", val smtpPort: Int = 465, val smtpSecurity: String = "ssl",   // ssl | starttls
    val user: String = "",
) {
    fun toJson() = JSONObject().put("id", id).put("email", email).put("name", name).put("imapHost", imapHost).put("imapPort", imapPort)
        .put("smtpHost", smtpHost).put("smtpPort", smtpPort).put("smtpSecurity", smtpSecurity).put("user", user)

    val login get() = user.ifEmpty { email }

    companion object {
        fun fromJson(o: JSONObject) = Account(o.getString("id"), o.optString("email"), o.optString("name"), o.optString("imapHost"), o.optInt("imapPort", 993),
            o.optString("smtpHost"), o.optInt("smtpPort", 465), o.optString("smtpSecurity", "ssl"), o.optString("user"))
    }
}

/** the same provider presets as the desktop app (mailkit/accounts.py). Plain Kotlin: unit-tested. */
object Presets {
    data class P(val imap: String, val imapPort: Int, val smtp: String, val smtpPort: Int, val sec: String, val note: String)

    private val GMAIL = P("imap.gmail.com", 993, "smtp.gmail.com", 465, "ssl", "Gmail needs an app password (Google account › Security › 2-Step Verification › App passwords).")
    private val GMX = P("imap.gmx.net", 993, "mail.gmx.net", 465, "ssl", "GMX: switch on POP3/IMAP in GMX's settings first.")
    private val YAHOO = P("imap.mail.yahoo.com", 993, "smtp.mail.yahoo.com", 465, "ssl", "Yahoo needs an app password (Account security › Generate app password).")
    private val ICLOUD = P("imap.mail.me.com", 993, "smtp.mail.me.com", 587, "starttls", "iCloud needs an app-specific password (account.apple.com › Sign-in and security).")
    private val POSTEO = P("posteo.de", 993, "posteo.de", 465, "ssl", "")

    val ALL = mapOf(
        "gmail.com" to GMAIL, "googlemail.com" to GMAIL,
        "gmx.de" to GMX, "gmx.net" to GMX, "gmx.at" to GMX, "gmx.com" to GMX.copy(imap = "imap.gmx.com", smtp = "mail.gmx.com"),
        "web.de" to P("imap.web.de", 993, "smtp.web.de", 587, "starttls", "WEB.DE: switch on POP3/IMAP in WEB.DE's settings first."),
        "t-online.de" to P("secureimap.t-online.de", 993, "securesmtp.t-online.de", 465, "ssl", "Telekom: use the e-mail password (not the login password) from the Telekom e-mail centre."),
        "yahoo.com" to YAHOO, "yahoo.de" to YAHOO,
        "icloud.com" to ICLOUD, "me.com" to ICLOUD, "mac.com" to ICLOUD,
        "mailbox.org" to P("imap.mailbox.org", 993, "smtp.mailbox.org", 465, "ssl", ""),
        "posteo.de" to POSTEO, "posteo.net" to POSTEO,
    )
    val OAUTH_ONLY = setOf("outlook.com", "hotmail.com", "hotmail.de", "live.com", "live.de", "msn.com", "outlook.de")
    val PROTON = setOf("proton.me", "protonmail.com", "pm.me")

    fun domain(email: String) = email.substringAfter('@', "").trim().lowercase()

    /** the server settings for an address: a known provider, or the usual names (imap.domain / smtp.domain) */
    fun guess(email: String): P {
        val d = domain(email)
        return ALL[d] ?: P("imap.$d", 993, "smtp.$d", 465, "ssl", "")
    }

    fun warning(email: String): String? = when (domain(email)) {
        in OAUTH_ONLY -> "Outlook / Hotmail accounts only allow Microsoft's own sign-in (no app passwords). They do not work in Digonto Mail yet."
        in PROTON -> "Proton Mail only works through Proton Mail Bridge, which does not exist on phones. Use the Proton app for this address."
        else -> null
    }
}

object AccountStore {
    private const val ALIAS = "digonto-mail-passwords"

    private fun prefs(ctx: Context) = ctx.getSharedPreferences("accounts", Context.MODE_PRIVATE)

    fun all(ctx: Context): List<Account> {
        val a = JSONArray(prefs(ctx).getString("list", "[]"))
        return (0 until a.length()).map { Account.fromJson(a.getJSONObject(it)) }
    }

    fun get(ctx: Context, id: String) = all(ctx).firstOrNull { it.id == id }

    fun save(ctx: Context, acc: Account, password: String?) {
        val list = all(ctx).filter { it.id != acc.id } + acc
        val a = JSONArray(); list.forEach { a.put(it.toJson()) }
        val e = prefs(ctx).edit().putString("list", a.toString())
        if (password != null) e.putString("pw:" + acc.id, encrypt(password))
        e.apply()
    }

    fun remove(ctx: Context, id: String) {
        val a = JSONArray(); all(ctx).filter { it.id != id }.forEach { a.put(it.toJson()) }
        prefs(ctx).edit().putString("list", a.toString()).remove("pw:$id").apply()
    }

    fun password(ctx: Context, id: String): String = prefs(ctx).getString("pw:$id", null)?.let { runCatching { decrypt(it) }.getOrNull() } ?: ""

    private fun key(): SecretKey {
        val ks = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (ks.getEntry(ALIAS, null) as? KeyStore.SecretKeyEntry)?.let { return it.secretKey }
        val g = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        g.init(KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build())
        return g.generateKey()
    }

    private fun encrypt(s: String): String {
        val c = Cipher.getInstance("AES/GCM/NoPadding"); c.init(Cipher.ENCRYPT_MODE, key())
        return Base64.encodeToString(c.iv, Base64.NO_WRAP) + ":" + Base64.encodeToString(c.doFinal(s.toByteArray()), Base64.NO_WRAP)
    }

    private fun decrypt(s: String): String {
        val (iv, ct) = s.split(':')
        val c = Cipher.getInstance("AES/GCM/NoPadding"); c.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, Base64.decode(iv, Base64.NO_WRAP)))
        return String(c.doFinal(Base64.decode(ct, Base64.NO_WRAP)))
    }
}
