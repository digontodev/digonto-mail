package dev.digonto.mail

import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.text.format.DateUtils
import android.view.Gravity
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import javax.mail.AuthenticationFailedException

/** one open IMAP connection per account, shared by the screens */
object Conns {
    private val open = HashMap<String, Mail>()
    @Synchronized fun get(ctx: Context, acc: Account): Mail = open.getOrPut(acc.id) { Mail(acc, AccountStore.password(ctx, acc.id)) }
    @Synchronized fun drop(id: String) { open.remove(id)?.close() }
    var folder = "INBOX"
    var accountId: String? = null
}

fun friendly(e: Throwable): String = when {
    e is AuthenticationFailedException -> "The server did not accept the e-mail or password. Many providers need an app password - see the account settings."
    e is java.net.UnknownHostException || e.cause is java.net.UnknownHostException -> "No internet, or the server name is wrong."
    else -> e.message ?: e.javaClass.simpleName
}

/** the message list of one folder, with the account / folder switcher */
class MainActivity : AppCompatActivity() {

    private lateinit var body: LinearLayout
    private lateinit var bar: LinearLayout
    private lateinit var subtitle: TextView
    private var search: String? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setBackgroundColor(Dg.PAPER) }
        bar = header(tr("Digonto Mail"), "", null)
        subtitle = ((bar.getChildAt(1) as LinearLayout).getChildAt(1) as TextView)
        headerAction(bar, "🔍") { askSearch() }
        headerAction(bar, tr("Folders")) { pickFolder() }
        root.addView(bar)
        val scroll = ScrollView(this)
        body = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(10), dp(8), dp(10), dp(90)) }
        scroll.addView(body)
        val frame = FrameLayout(this)
        frame.addView(scroll)
        frame.addView(TextView(this).apply {
            text = tr("✎  Write"); textSize = 16f; setTypeface(typeface, Typeface.BOLD); setTextColor(Color.WHITE); gravity = Gravity.CENTER
            setPadding(dp(22), dp(14), dp(22), dp(14))
            background = GradientDrawable(GradientDrawable.Orientation.LEFT_RIGHT, intArrayOf(Dg.ROSE, Dg.AMBER)).apply { cornerRadius = dpf(28f) }
            elevation = dpf(6f)
            setOnClickListener { account()?.let { startActivity(Intent(this@MainActivity, ComposeActivity::class.java).putExtra("account", it.id)) } }
        }, FrameLayout.LayoutParams(FrameLayout.LayoutParams.WRAP_CONTENT, FrameLayout.LayoutParams.WRAP_CONTENT, Gravity.BOTTOM or Gravity.END).apply { setMargins(0, 0, dp(18), dp(18)) })
        root.addView(frame, LinearLayout.LayoutParams(MATCH, 0, 1f))
        setContentView(root)
        if (savedInstanceState == null) Splash.show(this, tr("Digonto Mail"))
    }

    private fun account(): Account? {
        val all = AccountStore.all(this)
        return all.firstOrNull { it.id == Conns.accountId } ?: all.firstOrNull()?.also { Conns.accountId = it.id }
    }

    override fun onResume() { super.onResume(); load() }

    private fun load() {
        body.removeAllViews()
        val acc = account()
        if (acc == null) { welcome(); return }
        subtitle.text = acc.email + " · " + pretty(Conns.folder) + (search?.let { " · \"$it\"" } ?: "")
        val status = TextView(this).apply { text = tr("Loading…"); textSize = 14f; setTextColor(Dg.SOFT); setPadding(dp(8), dp(12), 0, dp(12)) }
        body.addView(status)
        lifecycleScope.launch {
            val r = withContext(Dispatchers.IO) { runCatching { Conns.get(this@MainActivity, acc).list(Conns.folder, 60, search) } }
            body.removeAllViews()
            r.onSuccess { list ->
                if (search != null) body.addView(chip("✕  Search: $search") { search = null; load() })
                if (list.isEmpty()) body.addView(TextView(this@MainActivity).apply { text = tr("No messages."); textSize = 14f; setTextColor(Dg.SOFT); setPadding(dp(8), dp(12), 0, 0) })
                list.forEach { h -> body.addView(row(acc, h), LinearLayout.LayoutParams(MATCH, WRAP).apply { bottomMargin = dp(6) }) }
                body.addView(TextView(this@MainActivity).apply { text = tr("↻ Refresh"); textSize = 14f; setTextColor(Dg.WINE); gravity = Gravity.CENTER; setPadding(0, dp(14), 0, dp(14)); setOnClickListener { load() } })
            }.onFailure { e ->
                Conns.drop(acc.id)
                body.addView(TextView(this@MainActivity).apply { text = friendly(e); textSize = 14f; setTextColor(Dg.ACCENT); setPadding(dp(8), dp(12), dp(8), dp(12)) })
                body.addView(plainButton(tr("Try again")) { load() })
                body.addView(plainButton(tr("Account settings")) { startActivity(Intent(this@MainActivity, AccountActivity::class.java).putExtra("account", acc.id)) }
                    .lp(MATCH, WRAP).also { (it.layoutParams as LinearLayout.LayoutParams).topMargin = dp(8) })
            }
        }
    }

    private fun pretty(f: String) = if (f.equals("INBOX", true)) "Inbox" else f.substringAfterLast('/').substringAfterLast('.').removePrefix("[Gmail]/")

    private fun row(acc: Account, h: Header) = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(dp(14), dp(10), dp(14), dp(10))
        background = GradientDrawable().apply { cornerRadius = dpf(12f); setColor(Dg.CARD); setStroke(dp(1), if (h.seen) Dg.LINE else Dg.ROSE) }
        val top = LinearLayout(this@MainActivity).apply { orientation = LinearLayout.HORIZONTAL }
        top.addView(TextView(this@MainActivity).apply {
            text = (if (h.flagged) "★ " else "") + h.from; textSize = 15f; setTextColor(Dg.INK); maxLines = 1; ellipsize = android.text.TextUtils.TruncateAt.END
            if (!h.seen) setTypeface(typeface, Typeface.BOLD)
        }, LinearLayout.LayoutParams(0, WRAP, 1f))
        top.addView(TextView(this@MainActivity).apply {
            text = (if (h.attach) "📎 " else "") + (h.date?.let { DateUtils.getRelativeTimeSpanString(it.time, System.currentTimeMillis(), DateUtils.MINUTE_IN_MILLIS, DateUtils.FORMAT_ABBREV_RELATIVE) } ?: "")
            textSize = 12f; setTextColor(Dg.SOFT)
        })
        addView(top)
        addView(TextView(this@MainActivity).apply { text = h.subject; textSize = 14f; setTextColor(if (h.seen) Dg.SOFT else Dg.INK); maxLines = 2; ellipsize = android.text.TextUtils.TruncateAt.END })
        setOnClickListener { startActivity(Intent(this@MainActivity, ReadActivity::class.java).putExtra("account", acc.id).putExtra("folder", Conns.folder).putExtra("uid", h.uid)) }
    }

    private fun chip(t: String, go: () -> Unit) = TextView(this).apply {
        text = t; textSize = 13f; setTextColor(Dg.DEEP); setPadding(dp(12), dp(6), dp(12), dp(6))
        background = GradientDrawable().apply { cornerRadius = dpf(14f); setColor(0xFFFFE1C2.toInt()) }
        setOnClickListener { go() }
    }

    private fun welcome() {
        subtitle.text = tr("E-mail on your phone - no account with us")
        body.setPadding(dp(16), dp(16), dp(16), dp(16))
        body.addView(TextView(this).apply {
            text = tr("Add your e-mail account. Digonto Mail talks straight to your provider (IMAP / SMTP); nothing goes through us. ") +
                "The password is kept encrypted on this phone."
            textSize = 14f; setTextColor(Dg.INK); setLineSpacing(0f, 1.15f)
        })
        body.addView(mainButton(tr("Add an account")) { startActivity(Intent(this, AccountActivity::class.java)) }.lp(MATCH, WRAP).also { (it.layoutParams as LinearLayout.LayoutParams).topMargin = dp(16) })
    }

    private fun askSearch() {
        if (account() == null) return
        val f = field(tr("Words in subject, sender or text"), search ?: "")
        AlertDialog.Builder(this).setTitle("Search ${pretty(Conns.folder)}").setView(FrameLayout(this).apply { setPadding(dp(20), 0, dp(20), 0); addView(f) })
            .setPositiveButton(tr("Search")) { _, _ -> search = f.text.toString().trim().ifEmpty { null }; load() }
            .setNegativeButton(tr("Cancel"), null).show()
    }

    private fun pickFolder() {
        val acc = account() ?: return
        lifecycleScope.launch {
            val r = withContext(Dispatchers.IO) { runCatching { Conns.get(this@MainActivity, acc).folders() } }
            val folders = r.getOrElse { listOf("INBOX") }
            val accounts = AccountStore.all(this@MainActivity)
            val items = folders.map { "📁  " + pretty(it) } + accounts.filter { it.id != acc.id }.map { "👤  ${it.email}" } + listOf("➕  Add an account", "⚙  Settings of ${acc.email}")
            AlertDialog.Builder(this@MainActivity).setItems(items.toTypedArray()) { _, w ->
                val others = accounts.filter { it.id != acc.id }
                when {
                    w < folders.size -> { Conns.folder = folders[w]; search = null; load() }
                    w < folders.size + others.size -> { Conns.accountId = others[w - folders.size].id; Conns.folder = "INBOX"; search = null; load() }
                    w == folders.size + others.size -> startActivity(Intent(this@MainActivity, AccountActivity::class.java))
                    else -> startActivity(Intent(this@MainActivity, AccountActivity::class.java).putExtra("account", acc.id))
                }
            }.show()
        }
    }
}
