package app.autoclip

import android.app.ActivityManager
import android.app.Application
import android.content.Context
import android.net.Uri
import android.os.Build
import android.provider.OpenableColumns
import kotlinx.coroutines.flow.MutableStateFlow
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.io.RandomAccessFile
import java.net.HttpURLConnection
import java.net.URL

class App : Application() {
    override fun onCreate() {
        super.onCreate()
        Clips.load(this)
        Report.load(this)
        Pending.load(this)
        Work.ready.value = Models.ready(this)
    }
}

data class Settings(
    val clips: Int = 5, val shortest: Int = 25, val longest: Int = 60, val style: String = "blur",
    val title: String = "start", val fast: Boolean = true, val hype: Boolean = false, val small: Boolean = false, val test: Boolean = false,
    val place: String = "normal", val lang: String = "en", val look: String = "marker", val letters: String = "medium",
    val game: Boolean = false,
) {
    fun save(c: Context) = prefs(c).edit().putInt("clips", clips).putInt("shortest", shortest)
        .putInt("longest", longest).putString("style", style).putString("titles", title).putBoolean("fast", fast).putBoolean("hype", hype)
        .putBoolean("small", small).putBoolean("test", test)
        .putString("place", place).putString("lang", lang).putString("look", look).putString("letters", letters).putBoolean("game", game).apply()

    companion object {
        private fun prefs(c: Context) = c.getSharedPreferences("settings", Context.MODE_PRIVATE)
        fun load(c: Context) = prefs(c).run {
            Settings(getInt("clips", 5), getInt("shortest", 25), getInt("longest", 60),
                getString("style", "blur")!!, getString("titles", "start")!!, getBoolean("fast", true), getBoolean("hype", false), getBoolean("small", false),
                getBoolean("test", false), getString("place", "normal")!!,
                getString("lang", "en")!!, getString("look", "marker")!!, getString("letters", "medium")!!, getBoolean("game", false))
        }
    }
}

data class Clip(
    val uri: String, val title: String, val caption: String, val hashtags: String,
    val start: Double, val duration: Double, val video: String,
) {
    val post get() = listOf(caption, hashtags).filter { it.isNotBlank() }.joinToString("\n\n")
}

/** The video being worked on, remembered so that it can go on after the phone has closed the app. */
object Pending {
    val left = MutableStateFlow<Source?>(null)      // set only when a run was cut off
    private fun prefs(c: Context) = c.getSharedPreferences("pending", Context.MODE_PRIVATE)
    fun closed(c: Context) = prefs(c).getInt("closed", 0)
    fun why(c: Context) = prefs(c).getString("why", "") ?: ""

    fun begin(c: Context, s: Source) {
        left.value = null
        prefs(c).run {
            val same = getString("uri", null) == s.uri.toString()
            edit().putString("uri", s.uri.toString()).putString("name", s.name).putLong("size", s.size)
                .putInt("closed", if (same) getInt("closed", 0) else 0)
                .putString("why", if (same) getString("why", "") else "").commit()
        }
    }

    fun end(c: Context) {
        left.value = null
        prefs(c).edit().clear().commit()
    }

    /** A remembered video at app start means that the phone closed the app in the middle. */
    fun load(c: Context) {
        val uri = prefs(c).getString("uri", null) ?: return
        val why = if (Build.VERSION.SDK_INT >= 30) try {
            c.getSystemService(ActivityManager::class.java).getHistoricalProcessExitReasons(null, 0, 1).firstOrNull()
                ?.let { "code ${it.reason}.${it.status} ${it.description ?: ""}".trim().take(90) } ?: ""
        } catch (_: Exception) { "" } else ""
        prefs(c).edit().putInt("closed", closed(c) + 1).putString("why", why).commit()
        left.value = Source(Uri.parse(uri), prefs(c).getString("name", "video")!!, prefs(c).getLong("size", 0))
    }
}

/** What the app is doing right now. The service writes it, the screen reads it. */
sealed interface Status {
    data object Idle : Status
    data class Downloading(val done: Long, val total: Long) : Status
    data class Working(val video: String, val step: Int, val fraction: Float, val note: String) : Status
    data class Finished(val count: Int) : Status
    data class Failed(val message: String) : Status
}

object Work {
    val status = MutableStateFlow<Status>(Status.Idle)
    val ready = MutableStateFlow(false)
    val busy get() = status.value is Status.Working || status.value is Status.Downloading
}

/** Facts about the last run, made to fit in one screenshot. */
object Report {
    val rows = MutableStateFlow<List<Pair<String, String>>>(emptyList())
    private fun file(c: Context) = File(c.filesDir, "report.json")

    fun load(c: Context) {
        rows.value = try {
            val a = JSONArray(file(c).readText())
            List(a.length()) { a.getJSONArray(it).run { getString(0) to getString(1) } }
        } catch (_: Exception) { emptyList() }
    }

    fun save(c: Context, list: List<Pair<String, String>>) {
        rows.value = list
        val a = JSONArray()
        list.forEach { a.put(JSONArray().put(it.first).put(it.second)) }
        file(c).writeText(a.toString())
    }

    fun span(seconds: Double): String {
        val t = Math.round(seconds)
        return when {
            t >= 3600 -> "${t / 3600} h ${t % 3600 / 60} min"
            t >= 60 -> "${t / 60} min ${t % 60} s"
            else -> "$t s"
        }
    }

    /** Listening grows with the video. The rest depends on how many clips are made. */
    fun hour(times: DoubleArray, length: Double, heard: Double, checked: Int, made: Int, wanted: Int, quick: Boolean): Double? {
        if (length < 60 || heard < length * 0.9 || checked < 1 || made < 1) return null
        val listen = if (quick || length > 1200) times[1] else times[1] * 0.55      // an hour gets the quick scan
        return (times[0] + listen) * 3600 / length + times[2] * maxOf(1.0, wanted * 2.0 / checked) +
            (times[3] + times[4]) * maxOf(1.0, wanted.toDouble() / made)
    }
}

/** The finished clips, newest first. The videos themselves live in the phone's gallery. */
object Clips {
    val all = MutableStateFlow<List<Clip>>(emptyList())
    private fun file(c: Context) = File(c.filesDir, "clips.json")

    fun load(c: Context) {
        all.value = try {
            val a = JSONArray(file(c).readText())
            List(a.length()) { i -> a.getJSONObject(i).run {
                Clip(getString("uri"), getString("title"), getString("caption"), getString("hashtags"),
                    getDouble("start"), getDouble("duration"), getString("video"))
            } }
        } catch (_: Exception) { emptyList() }
    }

    fun add(c: Context, clip: Clip) = save(c, listOf(clip) + all.value)
    fun forget(c: Context, clip: Clip) = save(c, all.value - clip)

    @Synchronized private fun save(c: Context, list: List<Clip>) {
        all.value = list
        val a = JSONArray()
        list.forEach { a.put(JSONObject().put("uri", it.uri).put("title", it.title).put("caption", it.caption)
            .put("hashtags", it.hashtags).put("start", it.start).put("duration", it.duration).put("video", it.video)) }
        val tmp = File(c.filesDir, "clips.tmp")
        tmp.writeText(a.toString())
        tmp.renameTo(file(c))
    }
}

/** The AI models: downloaded once, then everything works offline. */
object Models {
    private class Model(val name: String, val url: String, val leastMb: Int)

    private const val OWN = "https://github.com/saylajay2-creator/Autoclip/releases/download/tagalog-models"
    private const val HF = "https://huggingface.co"
    private val list = listOf(
        Model("ggml-base.en-q5_1.bin", "$HF/ggerganov/whisper.cpp/resolve/main/ggml-base.en-q5_1.bin", 50),
        Model("ggml-small.en-q5_1.bin", "$HF/ggerganov/whisper.cpp/resolve/main/ggml-small.en-q5_1.bin", 170),
        Model("qwen2.5-1.5b-instruct-q4_k_m.gguf",
            "$HF/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf", 1000),
    )
    /** Only to notice which language a video is in. */
    private val ear = Model("ggml-tiny-q5_1.bin", "$HF/ggerganov/whisper.cpp/resolve/main/ggml-tiny-q5_1.bin", 28)
    private val extras = mapOf(
        "en" to listOf(Model("ggml-tiny.en-q5_1.bin", "$HF/ggerganov/whisper.cpp/resolve/main/ggml-tiny.en-q5_1.bin", 28),
            Model("ggml-base.en-q8_0.bin", "$HF/ggerganov/whisper.cpp/resolve/main/ggml-base.en-q8_0.bin", 75)),
        "tl" to listOf(Model("ggml-base-tl-q8_0.bin", "$OWN/ggml-base-tl-q8_0.bin", 75)),
    )

    /** Small extras (about 80-110 MB) that make listening quicker. Without internet the app works as before. */
    fun quicker(c: Context, lang: String, stopped: () -> Boolean) {
        for (m in listOf(ear) + extras[lang].orEmpty()) {
            val target = File(folder(c), m.name)
            if (!target.exists() && !stopped()) try { fetch(m, target, stopped, 1) { } } catch (_: IOException) { return }
        }
    }

    /** Tagalog and Taglish: a quick model trained on Filipino speech, and the big Whisper for the final words. */
    private val tagalog = listOf(
        Model("ggml-base-tl-q5_1.bin", "$OWN/ggml-base-tl-q5_1.bin", 50),
        Model("ggml-large-v3-turbo-q5_0.bin", "$HF/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo-q5_0.bin", 540),
    )

    const val TOTAL = 1_370_000_000L
    const val TAGALOG = 635_000_000L
    fun size(lang: String) = if (lang == "tl") TAGALOG else TOTAL
    fun ready(c: Context, lang: String) = lang != "tl" || tagalog.all { File(folder(c), it.name).exists() }

    fun folder(c: Context) = File(c.filesDir, "models").apply { mkdirs() }
    fun ready(c: Context) = list.all { File(folder(c), it.name).exists() }

    /** The small files that come inside the app itself. */
    fun unpack(c: Context) {
        val fonts = File(c.filesDir, "fonts").apply { mkdirs() }
        for ((asset, target) in listOf("Anton-Regular.ttf" to File(fonts, "Anton-Regular.ttf"),
            "Poppins-Bold.ttf" to File(fonts, "Poppins-Bold.ttf"),
            "silero-vad.bin" to File(folder(c), "silero-vad.bin"))) {
            if (target.exists()) continue
            val tmp = File(target.path + ".part")
            c.assets.open(asset).use { i -> tmp.outputStream().use { i.copyTo(it) } }
            tmp.renameTo(target)
        }
    }

    fun download(c: Context, lang: String, stopped: () -> Boolean, progress: (Long, Long) -> Unit) {
        val dir = folder(c)
        val list = if (lang == "tl") tagalog else list
        val total = size(lang)
        val have = list.sumOf { File(dir, it.name).length() + File(dir, it.name + ".part").length() }
        if (dir.usableSpace < total - have + 1_500_000_000L)
            throw IOException("Not enough free storage. Free up about ${if (lang == "tl") 2 else 3} GB and try again.")
        var before = 0L
        for (m in list) {
            val target = File(dir, m.name)
            if (!target.exists()) fetch(m, target, stopped) { progress(before + it, total) }
            before += target.length()
            progress(before, total)
        }
    }

    private fun fetch(m: Model, target: File, stopped: () -> Boolean, most: Int = 6, progress: (Long) -> Unit) {
        val part = File(target.path + ".part")
        var tries = 0
        while (true) {
            if (stopped()) return
            val from = part.length()
            try {
                val con = URL(m.url).openConnection() as HttpURLConnection
                con.connectTimeout = 20_000
                con.readTimeout = 30_000
                if (from > 0) con.setRequestProperty("Range", "bytes=$from-")
                val code = con.responseCode
                if (code != 200 && code != 206 && code != 416) throw IOException("The download site answered $code.")
                val resume = code == 206
                val full = if (code == 416) from else con.contentLengthLong + if (resume) from else 0
                if (code != 416) con.inputStream.use { input ->
                    RandomAccessFile(part, "rw").use { out ->
                        if (resume) out.seek(from) else out.setLength(0)
                        val buf = ByteArray(1 shl 17)
                        while (true) {
                            val n = input.read(buf)
                            if (n < 0) break
                            out.write(buf, 0, n)
                            tries = 0
                            if (stopped()) return
                            progress(out.filePointer)
                        }
                    }
                }
                con.disconnect()
                if (part.length() < full) throw IOException("The connection dropped.")
                if (part.length() < m.leastMb * 1_000_000L) {
                    part.delete()
                    throw IOException("${m.name} came down incomplete.")
                }
                part.renameTo(target)
                return
            } catch (e: IOException) {
                if (++tries >= most) throw IOException("The download stopped. Check your internet and tap Download again; " +
                    "it continues where it stopped. (${e.message})")
                Thread.sleep(2000L * tries)
            }
        }
    }
}

data class Source(val uri: Uri, val name: String, val size: Long)

fun describe(c: Context, uri: Uri): Source {
    var name = "video"
    var size = 0L
    try {
        c.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use {
            if (it.moveToFirst()) {
                name = it.getString(0) ?: name
                size = it.getLong(1)
            }
        }
    } catch (_: Exception) { }
    return Source(uri, name, size)
}

fun clock(seconds: Double): String {
    val t = seconds.toLong()
    return if (t >= 3600) "%d:%02d:%02d".format(t / 3600, t % 3600 / 60, t % 60) else "%d:%02d".format(t / 60, t % 60)
}
