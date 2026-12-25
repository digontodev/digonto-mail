package dev.digonto.mail

import android.content.Intent
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Bundle
import android.provider.OpenableColumns
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File

/** write a new message (also opened by other apps' Share and mailto: links) */
class ComposeActivity : AppCompatActivity() {

    private val files = ArrayList<Pair<Uri, String>>()
    private lateinit var attachList: LinearLayout
    private var sending = false

    private val attach = registerForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris -> uris.forEach { addFile(it) } }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val accounts = AccountStore.all(this)
        var acc = intent.getStringExtra("account")?.let { AccountStore.get(this, it) } ?: accounts.firstOrNull()
        if (acc == null) { Toast.makeText(this, tr("Add an e-mail account first"), Toast.LENGTH_LONG).show(); startActivity(Intent(this, AccountActivity::class.java)); finish(); return }
        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setBackgroundColor(Dg.PAPER) }
        val bar = header(tr("New message"), acc.email, null)
        val subtitle = ((bar.getChildAt(1) as LinearLayout).getChildAt(1) as TextView)
        if (accounts.size > 1) subtitle.setOnClickListener {
            AlertDialog.Builder(this).setItems(accounts.map { it.email }.toTypedArray()) { _, w -> acc = accounts[w]; subtitle.text = accounts[w].email }.show()
        }
        headerAction(bar, "📎") { attach.launch(arrayOf("*/*")) }
        val sendBtn = headerAction(bar, tr("Send")) {}
        root.addView(bar)
        val scroll = ScrollView(this)
        val body = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(14), dp(8), dp(14), dp(24)) }
        scroll.addView(body)
        root.addView(scroll, LinearLayout.LayoutParams(MATCH, 0, 1f))

        // what we were given: reply/forward extras, a mailto: link, or another app's Share
        val data = intent.data
        val mailto = if (data?.scheme == "mailto") data else null
        val to = field(tr("To"), intent.getStringExtra("to") ?: mailto?.schemeSpecificPart?.substringBefore('?') ?: intent.getStringArrayExtra(Intent.EXTRA_EMAIL)?.joinToString(", ") ?: "")
            .apply { inputType = android.text.InputType.TYPE_CLASS_TEXT or android.text.InputType.TYPE_TEXT_VARIATION_EMAIL_ADDRESS }
        val cc = field(tr("Cc"), intent.getStringExtra("cc") ?: "")
        val bcc = field(tr("Bcc"), "")
        val subject = field(tr("Subject"), intent.getStringExtra("subject") ?: intent.getStringExtra(Intent.EXTRA_SUBJECT) ?: mailto?.getQueryParameter("subject") ?: "")
        val text = field(tr("Message"), intent.getStringExtra("body") ?: intent.getStringExtra(Intent.EXTRA_TEXT) ?: mailto?.getQueryParameter("body") ?: "").apply {
            inputType = android.text.InputType.TYPE_CLASS_TEXT or android.text.InputType.TYPE_TEXT_FLAG_MULTI_LINE or android.text.InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
            minLines = 10; gravity = android.view.Gravity.TOP
        }
        for (f in listOf(to, cc, bcc, subject)) { body.addView(f, LinearLayout.LayoutParams(MATCH, WRAP).apply { bottomMargin = dp(6) }) }
        attachList = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        body.addView(attachList)
        body.addView(text, LinearLayout.LayoutParams(MATCH, WRAP).apply { topMargin = dp(4) })
        setContentView(root)
        when (intent.action) {
            Intent.ACTION_SEND -> (if (android.os.Build.VERSION.SDK_INT >= 33) intent.getParcelableExtra(Intent.EXTRA_STREAM, Uri::class.java) else @Suppress("DEPRECATION") intent.getParcelableExtra(Intent.EXTRA_STREAM))?.let { addFile(it) }
            Intent.ACTION_SEND_MULTIPLE -> (if (android.os.Build.VERSION.SDK_INT >= 33) intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM, Uri::class.java) else @Suppress("DEPRECATION") intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM))?.forEach { addFile(it) }
        }
        if (to.text.isEmpty()) to.requestFocus() else text.requestFocus()

        sendBtn.setOnClickListener {
            if (sending) return@setOnClickListener
            if (!to.text.contains('@')) { to.error = "Who is it for?"; return@setOnClickListener }
            if (subject.text.isBlank()) {
                AlertDialog.Builder(this).setMessage(tr("Send without a subject?")).setPositiveButton(tr("Send")) { _, _ -> send(acc!!, to.text.toString(), cc.text.toString(), bcc.text.toString(), subject.text.toString(), text.text.toString()) }
                    .setNegativeButton(tr("Cancel"), null).show()
            } else send(acc!!, to.text.toString(), cc.text.toString(), bcc.text.toString(), subject.text.toString(), text.text.toString())
        }
    }

    private fun addFile(u: Uri) {
        val name = runCatching { contentResolver.query(u, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { if (it.moveToFirst()) it.getString(0) else null } }.getOrNull() ?: "attachment"
        files.add(u to name)
        attachList.addView(TextView(this).apply {
            text = "📎  $name   ✕"; textSize = 14f; setTextColor(Dg.INK); setPadding(dp(12), dp(8), dp(12), dp(8))
            background = GradientDrawable().apply { cornerRadius = dpf(10f); setColor(Dg.CARD); setStroke(dp(1), Dg.LINE) }
            setOnClickListener { files.removeAll { it.first == u }; attachList.removeView(this) }
        }, LinearLayout.LayoutParams(MATCH, WRAP).apply { bottomMargin = dp(6) })
    }

    private fun send(acc: Account, to: String, cc: String, bcc: String, subject: String, body: String) {
        sending = true
        Toast.makeText(this, tr("Sending…"), Toast.LENGTH_SHORT).show()
        lifecycleScope.launch {
            val r = withContext(Dispatchers.IO) {
                runCatching {
                    val dir = File(cacheDir, "out").apply { mkdirs(); listFiles()?.forEach { it.delete() } }
                    val local = files.mapIndexed { i, (u, n) -> File(dir, "$i-$n").also { f -> contentResolver.openInputStream(u)?.use { s -> f.outputStream().use { s.copyTo(it) } } } to n }
                    Conns.get(this@ComposeActivity, acc).send(to, cc, bcc, subject, body, local, intent.getStringExtra("inReplyTo"))
                    dir.listFiles()?.forEach { it.delete() }
                }
            }
            sending = false
            r.onSuccess { Toast.makeText(this@ComposeActivity, tr("Sent"), Toast.LENGTH_SHORT).show(); finish() }
             .onFailure { AlertDialog.Builder(this@ComposeActivity).setTitle(tr("Not sent")).setMessage(friendly(it)).setPositiveButton(tr("OK"), null).show() }
        }
    }
}
