package dev.digonto.mail

import android.annotation.SuppressLint
import android.content.Intent
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Bundle
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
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
import java.text.DateFormat
import javax.mail.Flags

/** one message: sender, text (HTML with remote pictures off until you ask), attachments, reply / forward / delete */
class ReadActivity : AppCompatActivity() {

    private lateinit var acc: Account
    private lateinit var folder: String
    private var uid = 0L
    private var msg: Opened? = null
    private lateinit var body: LinearLayout
    private var pendingAttachment: Attachment? = null

    private val saveAtt = registerForActivityResult(ActivityResultContracts.CreateDocument("*/*")) { u ->
        val a = pendingAttachment ?: return@registerForActivityResult
        if (u != null) lifecycleScope.launch {
            val r = withContext(Dispatchers.IO) { runCatching { contentResolver.openOutputStream(u)?.use { Conns.get(this@ReadActivity, acc).saveAttachment(folder, uid, a.index, it) } } }
            Toast.makeText(this@ReadActivity, r.fold({ "Saved" }, { "Could not save: ${friendly(it)}" }), Toast.LENGTH_LONG).show()
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        acc = intent.getStringExtra("account")?.let { AccountStore.get(this, it) } ?: run { finish(); return }
        folder = intent.getStringExtra("folder") ?: "INBOX"
        uid = intent.getLongExtra("uid", 0)
        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setBackgroundColor(Dg.PAPER) }
        val bar = header(tr("Message"), null) { finish() }
        headerAction(bar, tr("Reply")) { compose("reply") }
        headerAction(bar, "⋯") { more() }
        root.addView(bar)
        val scroll = ScrollView(this)
        body = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(14), dp(12), dp(14), dp(24)) }
        scroll.addView(body)
        root.addView(scroll, LinearLayout.LayoutParams(MATCH, 0, 1f))
        setContentView(root)
        load()
    }

    private fun load() {
        body.removeAllViews()
        body.addView(TextView(this).apply { text = tr("Loading…"); setTextColor(Dg.SOFT) })
        lifecycleScope.launch {
            val r = withContext(Dispatchers.IO) { runCatching { Conns.get(this@ReadActivity, acc).read(folder, uid) } }
            r.onSuccess { msg = it; show(it, images = false) }.onFailure { body.removeAllViews(); body.addView(TextView(this@ReadActivity).apply { text = friendly(it); setTextColor(Dg.ACCENT) }) }
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun show(m: Opened, images: Boolean) {
        body.removeAllViews()
        body.addView(TextView(this).apply { text = m.subject; textSize = 19f; setTypeface(typeface, Typeface.BOLD); setTextColor(Dg.INK) })
        body.addView(TextView(this).apply {
            text = "From: ${m.from}\nTo: ${m.to}" + (if (m.cc.isNotEmpty()) "\nCc: ${m.cc}" else "") + "\n" + (m.date?.let { DateFormat.getDateTimeInstance(DateFormat.LONG, DateFormat.SHORT).format(it) } ?: "")
            textSize = 13f; setTextColor(Dg.SOFT); setPadding(0, dp(6), 0, dp(10)); setTextIsSelectable(true)
        })
        for (a in m.attachments) body.addView(TextView(this).apply {
            text = "📎  ${a.name}" + (if (a.size > 0) "  ·  ${if (a.size > 1048576) "%.1f MB".format(a.size / 1048576.0) else "${maxOf(1, a.size / 1024)} KB"}" else "")
            textSize = 14f; setTextColor(Dg.INK); setPadding(dp(12), dp(10), dp(12), dp(10))
            background = GradientDrawable().apply { cornerRadius = dpf(10f); setColor(Dg.CARD); setStroke(dp(1), Dg.LINE) }
            setOnClickListener { pendingAttachment = a; saveAtt.launch(a.name) }
        }, LinearLayout.LayoutParams(MATCH, WRAP).apply { bottomMargin = dp(6) })
        val html = m.html
        if (html != null) {
            if (!images && Text.hasRemoteImages(html)) body.addView(TextView(this).apply {
                text = tr("Pictures from the internet are off (they can tell the sender you read this).  Show them")
                textSize = 13f; setTextColor(Dg.WINE); setPadding(dp(10), dp(8), dp(10), dp(8))
                background = GradientDrawable().apply { cornerRadius = dpf(10f); setColor(0xFFFFE1C2.toInt()) }
                setOnClickListener { show(m, images = true) }
            }, LinearLayout.LayoutParams(MATCH, WRAP).apply { bottomMargin = dp(8) })
            val web = WebView(this).apply {
                settings.javaScriptEnabled = false
                settings.blockNetworkImage = !images
                settings.blockNetworkLoads = !images
                settings.allowFileAccess = false
                settings.loadWithOverviewMode = true; settings.useWideViewPort = true; settings.builtInZoomControls = true; settings.displayZoomControls = false
                webViewClient = object : WebViewClient() {
                    override fun shouldOverrideUrlLoading(view: WebView, req: WebResourceRequest): Boolean {
                        val u = req.url
                        AlertDialog.Builder(this@ReadActivity).setTitle(tr("Open this link?")).setMessage(u.toString())
                            .setPositiveButton(tr("Open")) { _, _ -> runCatching { startActivity(Intent(Intent.ACTION_VIEW, u)) } }.setNegativeButton(tr("Cancel"), null).show()
                        return true
                    }
                }
            }
            web.loadDataWithBaseURL(null, "<meta name=viewport content='width=device-width'>" + Text.safeHtml(html, images), "text/html", "utf-8", null)
            body.addView(web, LinearLayout.LayoutParams(MATCH, WRAP))
        } else {
            body.addView(TextView(this).apply { text = m.text; textSize = 15f; setTextColor(Dg.INK); setTextIsSelectable(true); setLineSpacing(0f, 1.15f)
                android.text.util.Linkify.addLinks(this, android.text.util.Linkify.WEB_URLS or android.text.util.Linkify.EMAIL_ADDRESSES) })
        }
        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; setPadding(0, dp(16), 0, 0) }
        row.addView(plainButton(tr("Reply all")) { compose("all") }, LinearLayout.LayoutParams(0, WRAP, 1f).apply { marginEnd = dp(8) })
        row.addView(plainButton(tr("Forward")) { compose("fwd") }, LinearLayout.LayoutParams(0, WRAP, 1f))
        body.addView(row)
    }

    private fun compose(kind: String) {
        val m = msg ?: return
        val i = Intent(this, ComposeActivity::class.java).putExtra("account", acc.id)
        when (kind) {
            "reply", "all" -> {
                i.putExtra("to", m.replyTo).putExtra("subject", Text.re(m.subject)).putExtra("body", Text.quote(m)).putExtra("inReplyTo", m.messageId)
                if (kind == "all") i.putExtra("cc", listOf(m.to, m.cc).filter { it.isNotBlank() }.joinToString(", ").split(", ").filter { !it.contains(acc.email, true) }.joinToString(", "))
            }
            "fwd" -> i.putExtra("subject", Text.fwd(m.subject)).putExtra("body", "\n\n---------- Forwarded message ----------\nFrom: ${m.from}\nSubject: ${m.subject}\n\n${m.text}")
        }
        startActivity(i)
    }

    private fun more() {
        AlertDialog.Builder(this).setItems(arrayOf(tr("Mark as unread"), tr("Star / unstar"), tr("Delete"))) { _, w ->
            lifecycleScope.launch {
                val r = withContext(Dispatchers.IO) {
                    runCatching {
                        val net = Conns.get(this@ReadActivity, acc)
                        when (w) {
                            0 -> net.setFlag(folder, uid, Flags.Flag.SEEN, false)
                            1 -> net.setFlag(folder, uid, Flags.Flag.FLAGGED, true)
                            else -> net.delete(folder, uid)
                        }
                    }
                }
                r.onSuccess { if (w != 1) finish() else Toast.makeText(this@ReadActivity, tr("Starred"), Toast.LENGTH_SHORT).show() }
                 .onFailure { Toast.makeText(this@ReadActivity, friendly(it), Toast.LENGTH_LONG).show() }
            }
        }.show()
    }

    @Suppress("unused") private fun unusedUri(u: Uri) = u
}
