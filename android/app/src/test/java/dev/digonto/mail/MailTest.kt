package dev.digonto.mail

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test

class MailTest {
    @Test fun presets() {
        assertEquals("imap.gmail.com", Presets.guess("me@Gmail.com").imap)
        assertEquals("starttls", Presets.guess("x@web.de").sec)
        assertEquals("imap.example.org", Presets.guess("x@example.org").imap)
        assertNotNull(Presets.warning("x@outlook.com"))
        assertNotNull(Presets.warning("x@proton.me"))
    }

    @Test fun replyText() {
        assertEquals("Re: Hi", Text.re("Hi")); assertEquals("AW: Hi", Text.re("AW: Hi")); assertEquals("Fwd: Hi", Text.fwd("Hi"))
        val o = Opened(1, "Ann <a@b.c>", "", "", "Hi", null, "line 1\nline 2", null, emptyList(), null, "a@b.c")
        assertTrue(Text.quote(o).endsWith("> line 1\n> line 2"))
    }

    @Test fun htmlToText() {
        assertEquals("Hello\nWorld & more", Text.htmlToText("<p>Hello</p><div>World &amp; more</div><script>x()</script>"))
    }

    @Test fun remotePicturesBlocked() {
        val h = "<p onclick=\"evil()\">x</p><img src=\"https://tracker.example/p.gif\"><img src=\"data:image/png;base64,AA\">"
        assertTrue(Text.hasRemoteImages(h))
        val s = Text.safeHtml(h, images = false)
        assertFalse(s.contains("src=\"https://"))
        assertFalse(s.contains("onclick"))
        assertTrue(s.contains("data:image/png"))
        assertTrue(Text.safeHtml(h, images = true).contains("src=\"https://tracker"))
    }
}
