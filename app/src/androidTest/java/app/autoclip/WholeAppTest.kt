package app.autoclip

import android.content.ContentValues
import android.content.Intent
import android.net.Uri
import android.provider.MediaStore
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import androidx.test.uiautomator.By
import androidx.test.uiautomator.UiDevice
import androidx.test.uiautomator.Until
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import org.junit.runner.RunWith
import java.io.File

/** Uses the app like a person: downloads the AI, picks a video, makes clips, looks at them. */
@RunWith(AndroidJUnit4::class)
class WholeAppTest {
    private val inst = InstrumentationRegistry.getInstrumentation()
    private val device = UiDevice.getInstance(inst)
    private val app = inst.targetContext
    private val out = File(app.getExternalFilesDir(null), "test").apply { mkdirs() }

    private fun shot(name: String) { Thread.sleep(700); device.takeScreenshot(File(out, "$name.png")) }

    private fun open(video: Uri?) {
        val i = Intent(app, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        if (video != null) i.setAction(Intent.ACTION_SEND).setType("video/mp4").putExtra(Intent.EXTRA_STREAM, video)
        app.startActivity(i)
        device.wait(Until.hasObject(By.pkg(app.packageName)), 20_000)
    }

    private fun tap(text: String) {
        val o = device.wait(Until.findObject(By.text(text)), 15_000) ?: run { shot("missing"); throw AssertionError("no '$text'") }
        o.click()
    }

    /** Choosing Tagalog asks for its download, and makes the app ready for it. */
    @Test fun choosesTagalog() {
        open(null)
        tap("Make")
        tap("Tagalog / Taglish")
        shot("a-tagalog")
        tap("Download Tagalog")
        val end = System.currentTimeMillis() + 10 * 60_000
        while (!Models.ready(app, "tl")) {
            (Work.status.value as? Status.Failed)?.let { fail(it.message) }
            assertTrue("download too slow", System.currentTimeMillis() < end)
            Thread.sleep(1000)
        }
        Thread.sleep(2000)
        shot("b-tagalog-ready")
        device.swipe(500, 1500, 500, 300, 40)
        shot("c-styles")
        device.swipe(500, 1500, 500, 300, 40)
        shot("d-more")
        Settings().save(app)
    }

    /** Starts a job and ends in the middle of it, which kills the app, as some phones do. */
    @Test fun leavesInTheMiddle() {
        val uri = add("Second talk.mp4")
        open(uri)
        Thread.sleep(2500)
        tap("Make clips")
        val end = System.currentTimeMillis() + 120_000
        while ((Work.status.value as? Status.Working)?.step != 2 && System.currentTimeMillis() < end) Thread.sleep(100)
        Thread.sleep(3000)
        assertTrue(Work.busy)
    }

    private fun add(name: String, from: String = "talk.mp4"): Uri {
        val values = ContentValues().apply {
            put(MediaStore.Video.Media.DISPLAY_NAME, name)
            put(MediaStore.Video.Media.MIME_TYPE, "video/mp4")
        }
        val uri = app.contentResolver.insert(MediaStore.Video.Media.EXTERNAL_CONTENT_URI, values)!!
        app.contentResolver.openOutputStream(uri)!!.use { o -> inst.context.assets.open(from).use { it.copyTo(o) } }
        return uri
    }

    /** The example pictures, and a game video with a small camera picture and two loud moments. */
    @Test fun makesGameClips() {
        open(null)
        tap("Make")
        tap("Gaming")
        for (n in 1..3) { shot("g$n-options"); device.swipe(500, 1500, 500, 700, 40) }
        for ((n, text) in listOf("High (on the line)", "Low").withIndex()) {
            var tries = 0
            while (!device.hasObject(By.text(text)) && tries++ < 8) device.swipe(500, 1400, 500, 1000, 40)
            tap(text); shot("g${4 + n}-height")
        }
        Settings(clips = 3, shortest = 15, longest = 30, style = "split", game = true, look = "box", place = "high", title = "all").save(app)
        device.pressBack(); Thread.sleep(1000)
        Work.status.value = Status.Idle
        val s = Settings.load(app)
        ClipService.clip(app, Source(add("Game.mp4", "game.mp4"), "Game.mp4", 1), s)
        val end = System.currentTimeMillis() + 15 * 60_000
        while (Work.status.value !is Status.Finished) {
            (Work.status.value as? Status.Failed)?.let { fail(it.message) }
            assertTrue("took too long", System.currentTimeMillis() < end)
            Thread.sleep(500)
        }
        val made = Clips.all.value.filter { it.video == "Game.mp4" }
        File(out, "game.txt").writeText(Report.rows.value.joinToString("\n") { "${it.first}: ${it.second}" } +
            made.joinToString("") { "\n${it.start} ${it.duration} ${it.title}" })
        made.forEachIndexed { n, c ->
            val r = android.media.MediaMetadataRetriever()
            r.setDataSource(app, Uri.parse(c.uri))
            r.getFrameAtTime(3_000_000)?.let { b -> File(out, "game$n.jpg").outputStream().use { b.compress(android.graphics.Bitmap.CompressFormat.JPEG, 85, it) } }
            r.release()
        }
        assertTrue("moments", listOf(41.0, 76.0).all { t -> made.any { it.start < t && t < it.start + it.duration } })
        assertTrue("camera " + Report.rows.value.first { it.first == "Facecam" }.second, Report.rows.value.first { it.first == "Facecam" }.second.startsWith("found in ${made.size} "))
        Settings().save(app)
    }

    @Test fun makesClips() {
        Settings(clips = 3, shortest = 15, longest = 30, look = "neon", fast = false, hype = true, style = "center").save(app)
        open(null)
        shot("1-first-start")
        if (!Work.ready.value) {
            tap("Download the AI")
            device.wait(Until.findObject(By.text("Allow")), 4_000)?.click()
            Thread.sleep(4_000)
            shot("2-download")
            val end = System.currentTimeMillis() + 15 * 60_000
            while (!Work.ready.value) {
                (Work.status.value as? Status.Failed)?.let { fail(it.message) }
                assertTrue("download too slow", System.currentTimeMillis() < end)
                Thread.sleep(1000)
            }
        }
        shot("3-ready")
        val uri = add("Test talk.mp4")
        open(uri)
        Thread.sleep(2500)
        shot("4-chosen")
        tap("Make clips")
        val seen = mutableSetOf<Int>()
        val log = StringBuilder()
        val t0 = System.currentTimeMillis()
        while (true) {
            val s = Work.status.value
            if (s is Status.Failed) { shot("failed"); File(out, "log.txt").writeText("$log\nFAILED ${s.message}"); fail(s.message) }
            if (s is Status.Finished) break
            if (s is Status.Working && seen.add(s.step)) {
                log.append("${(System.currentTimeMillis() - t0) / 1000}s step ${s.step}\n")
                shot("5-step${s.step}")
            }
            assertTrue("took over 40 minutes", System.currentTimeMillis() - t0 < 40 * 60_000)
            Thread.sleep(300)
        }
        log.append("${(System.currentTimeMillis() - t0) / 1000}s finished\n")
        Thread.sleep(2500)
        shot("6-clips")
        tap("Show report")
        shot("7-report")
        assertTrue(Report.rows.value.any { it.first == "1-hour video" && it.second.startsWith("about") })
        val faces = Report.rows.value.first { it.first == "Following faces" }.second
        assertTrue(faces, Regex("^([5-9]\\d|100)%").containsMatchIn(faces))
        Report.rows.value.forEach { log.append("${it.first}: ${it.second}\n") }
        assertTrue(Clips.all.value.isNotEmpty())
        assertTrue("too short", Clips.all.value.all { it.duration > 14.5 && it.duration < 31 })
        Clips.all.value.forEachIndexed { n, c ->
            log.append("\n${c.start} ${c.duration}\n${c.title}\n${c.post}\n")
            app.contentResolver.openInputStream(Uri.parse(c.uri))!!.use { i -> File(out, "clip$n.mp4").outputStream().use { i.copyTo(it) } }
        }
        File(app.filesDir, "work").walk().filter { it.name.startsWith("rough") || it.name.startsWith("words") || it.name == "ratings.json" || it.name == "ai.log" }
            .forEach { it.copyTo(File(out, it.name), true) }
        File(out, "log.txt").writeText(log.toString())
    }
}
