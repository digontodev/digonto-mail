package dev.digonto.mail

import android.os.Bundle
import android.text.Editable
import android.text.TextWatcher
import android.widget.LinearLayout
import android.widget.RadioButton
import android.widget.RadioGroup
import android.widget.ScrollView
import android.widget.TextView
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** add or change an account: e-mail + password, the servers are filled in for the known providers */
class AccountActivity : AppCompatActivity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val old = intent.getStringExtra("account")?.let { AccountStore.get(this, it) }
        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setBackgroundColor(Dg.PAPER) }
        root.addView(header(if (old != null) "Account" else "Add an account", null) { finish() })
        val scroll = ScrollView(this)
        val body = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(16), dp(6), dp(16), dp(24)) }
        scroll.addView(body)
        root.addView(scroll, LinearLayout.LayoutParams(MATCH, 0, 1f))
        fun add(l: String, f: android.widget.EditText) = f.also { body.addView(label(l)); body.addView(it) }
        val email = add("E-mail address", field(tr("you@example.com"), old?.email ?: "").apply { inputType = android.text.InputType.TYPE_CLASS_TEXT or android.text.InputType.TYPE_TEXT_VARIATION_EMAIL_ADDRESS })
        val name = add("Your name (people see it)", field("", old?.name ?: ""))
        val pw = add("Password (or app password)" + if (old != null) " - leave empty to keep" else "", field("", password = true))
        val note = TextView(this).apply { textSize = 13f; setTextColor(Dg.WINE); setPadding(dp(2), dp(8), 0, 0) }
        body.addView(note)
        body.addView(label(tr("Servers")))
        val imap = add("Incoming (IMAP) server", field(tr("imap.example.com"), old?.imapHost ?: ""))
        val imapPort = add("IMAP port", field("993", (old?.imapPort ?: 993).toString(), number = true))
        val smtp = add("Outgoing (SMTP) server", field(tr("smtp.example.com"), old?.smtpHost ?: ""))
        val smtpPort = add("SMTP port", field("465", (old?.smtpPort ?: 465).toString(), number = true))
        val sec = RadioGroup(this).apply { orientation = RadioGroup.HORIZONTAL }
        sec.addView(RadioButton(this).apply { text = tr("SSL/TLS"); id = 1 }); sec.addView(RadioButton(this).apply { text = tr("STARTTLS"); id = 2 })
        sec.check(if ((old?.smtpSecurity ?: "ssl") == "ssl") 1 else 2)
        body.addView(sec)
        val user = add("Login name (if not the e-mail address)", field("", old?.user ?: ""))
        fun fill() {
            val e = email.text.toString().trim()
            if (!e.contains('@')) return
            val p = Presets.guess(e)
            if (old == null || imap.text.isBlank()) { imap.setText(p.imap); imapPort.setText(p.imapPort.toString()); smtp.setText(p.smtp); smtpPort.setText(p.smtpPort.toString()); sec.check(if (p.sec == "ssl") 1 else 2) }
            note.text = Presets.warning(e) ?: p.note
        }
        email.addTextChangedListener(object : TextWatcher {
            override fun afterTextChanged(s: Editable?) { if (old == null) fill() }
            override fun beforeTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) {}
            override fun onTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) {}
        })
        if (old != null) note.text = Presets.warning(old.email) ?: Presets.guess(old.email).note
        val status = TextView(this).apply { textSize = 13f; setPadding(dp(2), dp(10), 0, 0) }
        body.addView(status)
        body.addView(mainButton(tr("Check and save")) {
            val acc = Account(old?.id ?: java.util.UUID.randomUUID().toString().take(12), email.text.toString().trim(), name.text.toString().trim(),
                imap.text.toString().trim(), imapPort.text.toString().toIntOrNull() ?: 993, smtp.text.toString().trim(), smtpPort.text.toString().toIntOrNull() ?: 465,
                if (sec.checkedRadioButtonId == 1) "ssl" else "starttls", user.text.toString().trim())
            val password = pw.text.toString().ifEmpty { if (old != null) AccountStore.password(this, old.id) else "" }
            if (!acc.email.contains('@') || acc.imapHost.isEmpty() || acc.smtpHost.isEmpty() || password.isEmpty()) { status.setTextColor(Dg.ACCENT); status.text = tr("Fill in the e-mail, password and servers."); return@mainButton }
            status.setTextColor(Dg.SOFT); status.text = tr("Checking the servers…")
            lifecycleScope.launch {
                val r = withContext(Dispatchers.IO) { runCatching { Mail(acc, password).also { it.test() }.close() } }
                r.onSuccess {
                    AccountStore.save(this@AccountActivity, acc, password); Conns.drop(acc.id); Conns.accountId = acc.id; Conns.folder = "INBOX"; finish()
                }.onFailure { e ->
                    status.setTextColor(Dg.ACCENT); status.text = friendly(e)
                    AlertDialog.Builder(this@AccountActivity).setMessage("The check failed: ${friendly(e)}\n\nSave anyway?")
                        .setPositiveButton(tr("Save anyway")) { _, _ -> AccountStore.save(this@AccountActivity, acc, password); Conns.drop(acc.id); Conns.accountId = acc.id; finish() }
                        .setNegativeButton(tr("Fix it"), null).show()
                }
            }
        }.lp(MATCH, WRAP).also { (it.layoutParams as LinearLayout.LayoutParams).topMargin = dp(16) })
        if (old != null) body.addView(plainButton(tr("Remove this account from the phone")) {
            AlertDialog.Builder(this).setMessage("Remove ${old.email} from Digonto Mail? Your mail stays on the server.")
                .setPositiveButton(tr("Remove")) { _, _ -> AccountStore.remove(this, old.id); Conns.drop(old.id); Conns.accountId = null; finish() }
                .setNegativeButton(tr("Cancel"), null).show()
        }.lp(MATCH, WRAP).also { (it.layoutParams as LinearLayout.LayoutParams).topMargin = dp(8) })
        setContentView(root)
    }
}
