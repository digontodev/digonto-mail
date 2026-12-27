package dev.digonto.mail

import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.text.format.DateUtils
import android.view.Gravity
import android.view.View
import androidx.activity.OnBackPressedCallback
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
    private lateinit var avatar: TextView
    private lateinit var scrim: View
    private lateinit var drawer: ScrollView
    private lateinit var drawerBody: LinearLayout
    private var search: String? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setBackgroundColor(Dg.PAPER) }
        bar = header(tr("Digonto Mail"), "", null)
        subtitle = ((bar.getChildAt(1) as LinearLayout).getChildAt(1) as TextView)
        // top left: the account picture, like Outlook - tap it for accounts, folders and settings
        bar.removeViewAt(0)
        avatar = TextView(this).apply {
            textSize = 18f; setTypeface(typeface, Typeface.BOLD); setTextColor(Color.WHITE); gravity = Gravity.CENTER
            background = GradientDrawable(GradientDrawable.Orientation.TL_BR, intArrayOf(Dg.ROSE, Dg.AMBER)).apply { shape = GradientDrawable.OVAL; setStroke(dp(2), 0x66FFFFFF) }
            contentDescription = tr("Accounts and folders")
            setOnClickListener { openDrawer() }
        }
        bar.addView(avatar, 0, LinearLayout.LayoutParams(dp(42), dp(42)).apply { marginEnd = dp(12) })
        bar.getChildAt(1).setOnClickListener { openDrawer() }
        headerAction(bar, "🔍") { askSearch() }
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
        // the side panel that slides in from the left
        val whole = FrameLayout(this)
        whole.addView(root)
        scrim = View(this).apply { setBackgroundColor(0x88000000.toInt()); visibility = View.GONE; setOnClickListener { closeDrawer() } }
        whole.addView(scrim, FrameLayout.LayoutParams(MATCH, MATCH))
        drawerBody = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(0, 0, 0, dp(24)) }
        drawer = ScrollView(this).apply { setBackgroundColor(Dg.CARD); elevation = dpf(12f); visibility = View.GONE; addView(drawerBody) }
        whole.addView(drawer, FrameLayout.LayoutParams((resources.displayMetrics.widthPixels * 0.82f).toInt().coerceAtMost(dp(360)), MATCH, Gravity.START))
        setContentView(whole)
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() { if (drawer.visibility == View.VISIBLE) closeDrawer() else { isEnabled = false; onBackPressedDispatcher.onBackPressed() } }
        })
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
        avatar.text = (acc?.email?.firstOrNull() ?: '+').uppercaseChar().toString()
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

    private fun closeDrawer() {
        drawer.animate().translationX(-drawer.width.toFloat()).setDuration(180).withEndAction { drawer.visibility = View.GONE }.start()
        scrim.animate().alpha(0f).setDuration(180).withEndAction { scrim.visibility = View.GONE }.start()
    }

    private fun openDrawer() {
        fillDrawer(null)
        drawer.visibility = View.VISIBLE; scrim.visibility = View.VISIBLE; scrim.alpha = 0f
        drawer.post { drawer.translationX = -drawer.width.toFloat(); drawer.animate().translationX(0f).setDuration(200).start() }
        scrim.animate().alpha(1f).setDuration(200).start()
        val acc = account() ?: return
        lifecycleScope.launch {
            val r = withContext(Dispatchers.IO) { runCatching { Conns.get(this@MainActivity, acc).folders() } }
            if (drawer.visibility == View.VISIBLE) fillDrawer(r.getOrElse { listOf("INBOX") })
        }
    }

    private fun section(t: String) = TextView(this).apply {
        text = t.uppercase(); textSize = 12f; setTypeface(typeface, Typeface.BOLD); setTextColor(Dg.SOFT); letterSpacing = 0.08f
        setPadding(dp(20), dp(18), dp(20), dp(6))
    }

    private fun item(icon: String, label: String, selected: Boolean = false, go: () -> Unit) = LinearLayout(this).apply {
        orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
        setPadding(dp(20), dp(12), dp(20), dp(12))
        if (selected) background = GradientDrawable().apply { setColor(if (Dg.dark) 0x33FF6F8E else 0x1AC2395C) }
        addView(TextView(this@MainActivity).apply { text = icon; textSize = 17f; setTextColor(Dg.WINE); gravity = Gravity.CENTER }, LinearLayout.LayoutParams(dp(30), WRAP))
        addView(TextView(this@MainActivity).apply {
            text = label; textSize = 15f; setTextColor(Dg.INK); maxLines = 1; ellipsize = android.text.TextUtils.TruncateAt.END
            if (selected) setTypeface(typeface, Typeface.BOLD)
        }, LinearLayout.LayoutParams(0, WRAP, 1f).apply { marginStart = dp(10) })
        setOnClickListener { go() }
    }

    private fun accountRow(a: Account, current: Boolean) = LinearLayout(this).apply {
        orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
        setPadding(dp(16), dp(10), dp(16), dp(10))
        if (current) background = GradientDrawable().apply { setColor(if (Dg.dark) 0x33FF6F8E else 0x1AC2395C) }
        addView(TextView(this@MainActivity).apply {
            text = (a.email.firstOrNull() ?: '?').uppercaseChar().toString(); textSize = 16f; setTypeface(typeface, Typeface.BOLD); setTextColor(Color.WHITE); gravity = Gravity.CENTER
            background = GradientDrawable(GradientDrawable.Orientation.TL_BR, intArrayOf(Dg.ROSE, Dg.AMBER)).apply { shape = GradientDrawable.OVAL }
        }, LinearLayout.LayoutParams(dp(38), dp(38)))
        val texts = LinearLayout(this@MainActivity).apply { orientation = LinearLayout.VERTICAL }
        texts.addView(TextView(this@MainActivity).apply { text = a.name.ifBlank { a.email.substringBefore('@') }; textSize = 15f; setTextColor(Dg.INK); maxLines = 1; if (current) setTypeface(typeface, Typeface.BOLD) })
        texts.addView(TextView(this@MainActivity).apply { text = a.email; textSize = 12f; setTextColor(Dg.SOFT); maxLines = 1; ellipsize = android.text.TextUtils.TruncateAt.END })
        addView(texts, LinearLayout.LayoutParams(0, WRAP, 1f).apply { marginStart = dp(12) })
        if (current) addView(TextView(this@MainActivity).apply { text = "✓"; textSize = 18f; setTextColor(Dg.WINE) })
        setOnClickListener {
            closeDrawer()
            if (!current) { Conns.accountId = a.id; Conns.folder = "INBOX"; search = null; load() }
        }
    }

    /** the side panel: accounts (switch / add), the folders of this account, settings */
    private fun fillDrawer(folders: List<String>?) {
        drawerBody.removeAllViews()
        val acc = account()
        drawerBody.addView(LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(20), dp(28), dp(20), dp(18))
            background = GradientDrawable(GradientDrawable.Orientation.TL_BR, intArrayOf(Dg.NIGHT, Dg.PLUM, Dg.WINE_FIXED))
            addView(TextView(this@MainActivity).apply { text = tr("Digonto Mail"); textSize = 20f; setTypeface(typeface, Typeface.BOLD); setTextColor(Color.WHITE) })
            addView(TextView(this@MainActivity).apply { text = acc?.email ?: tr("No account yet"); textSize = 13f; setTextColor(0xFFE9D5EE.toInt()) })
        })
        drawerBody.addView(section(tr("Accounts")))
        AccountStore.all(this).forEach { a -> drawerBody.addView(accountRow(a, a.id == acc?.id)) }
        drawerBody.addView(item("＋", tr("Add an account")) { closeDrawer(); startActivity(Intent(this, AccountActivity::class.java)) })
        if (acc != null) {
            drawerBody.addView(section(tr("Folders")))
            val list = folders ?: listOf(Conns.folder)
            list.forEach { f ->
                val icon = when { f.equals("INBOX", true) -> "📥"; f.contains("sent", true) || f.contains("gesendet", true) -> "📤"; f.contains("draft", true) || f.contains("entw", true) -> "📝"
                    f.contains("trash", true) || f.contains("papierkorb", true) || f.contains("bin", true) -> "🗑"; f.contains("spam", true) || f.contains("junk", true) -> "⚠"; else -> "📁" }
                drawerBody.addView(item(icon, pretty(f), f == Conns.folder) { closeDrawer(); Conns.folder = f; search = null; load() })
            }
            if (folders == null) drawerBody.addView(TextView(this).apply { text = tr("Loading…"); textSize = 13f; setTextColor(Dg.SOFT); setPadding(dp(60), dp(4), 0, dp(4)) })
            drawerBody.addView(View(this).apply { setBackgroundColor(Dg.LINE) }, LinearLayout.LayoutParams(MATCH, dp(1)).apply { topMargin = dp(12); bottomMargin = dp(4) })
            drawerBody.addView(item("⚙", tr("Settings of this account")) { closeDrawer(); startActivity(Intent(this, AccountActivity::class.java).putExtra("account", acc.id)) })
        }
    }
}
