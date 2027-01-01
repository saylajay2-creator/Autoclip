package app.autoclip

import android.app.ActivityManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.Uri
import android.os.BatteryManager
import android.os.Build
import android.os.Environment
import android.os.IBinder
import android.os.PowerManager
import android.os.SystemClock
import android.provider.MediaStore
import android.system.Os
import android.system.OsConstants
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import org.json.JSONObject
import java.io.File
import java.io.IOException
import kotlin.concurrent.thread

/** Does the long work, so it goes on with the screen off or another app open. */
class ClipService : Service() {
    companion object {
        private const val WORK = 1
        private const val DONE = 2
        @Volatile private var stopped = false

        fun download(c: Context, lang: String = "en") = c.startForegroundService(
            Intent(c, ClipService::class.java).setAction("download").putExtra("lang", lang))
        fun clip(c: Context, video: Source, s: Settings) = c.startForegroundService(
            Intent(c, ClipService::class.java).setAction("clip").setData(video.uri)
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                .putExtra("name", video.name).putExtra("size", video.size)
                .putExtra("clips", s.clips).putExtra("shortest", s.shortest).putExtra("longest", s.longest)
                .putExtra("style", s.style).putExtra("title", s.title).putExtra("fast", s.fast).putExtra("hype", s.hype).putExtra("small", s.small).putExtra("test", s.test)
                .putExtra("place", s.place).putExtra("lang", s.lang).putExtra("look", s.look).putExtra("letters", s.letters).putExtra("game", s.game))

        fun stop() {
            stopped = true
            thread { if (Python.isStarted()) Python.getInstance().getModule("clipper").callAttr("cancel") }
        }
    }

    private val notes by lazy { getSystemService(NotificationManager::class.java) }
    private var shown = 0L

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        notes.createNotificationChannel(NotificationChannel("work", "Progress", NotificationManager.IMPORTANCE_LOW))
        notes.createNotificationChannel(NotificationChannel("done", "Clips ready", NotificationManager.IMPORTANCE_DEFAULT))
        val again = flags and START_FLAG_REDELIVERY != 0      // Android restarted us after closing the app
        if (intent == null || again && Pending.closed(this) > 8) {
            stopSelf()
            return START_NOT_STICKY
        }
        try {
            startForeground(WORK, note("Getting ready", 0), ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
        } catch (e: Exception) {        // some phones forbid restarting; the app then offers Continue
            stopSelf()
            return START_NOT_STICKY
        }
        if (Work.busy) return START_REDELIVER_INTENT
        if (intent.action == "clip") intent.data?.let {
            Pending.begin(this, Source(it, intent.getStringExtra("name") ?: "video", intent.getLongExtra("size", 0)))
        }
        stopped = false
        Work.status.value = if (intent.action == "download") Status.Downloading(0, Models.size(intent.getStringExtra("lang") ?: "en"))
            else Status.Working(intent.getStringExtra("name") ?: "", 1, 0f, "")
        val lock = getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "autoclip:work")
        lock.acquire(24 * 3600_000L)
        watch()
        thread {
            val end = try {
                if (intent.action == "download") download(intent.getStringExtra("lang") ?: "en") else clip(intent)
            } catch (e: Throwable) {
                Status.Failed(e.message ?: e.toString())
            }
            if (lock.isHeld) lock.release()
            if (intent.action == "clip") Pending.end(this)
            Work.status.value = end
            stopForeground(STOP_FOREGROUND_REMOVE)
            tell(end)
            stopSelf()
        }
        return START_REDELIVER_INTENT
    }

    private fun download(lang: String): Status {
        Models.unpack(this)
        Models.download(this, lang, { stopped }) { done, total ->
            Work.status.value = Status.Downloading(done, total)
            update("Downloading the AI", (100 * done / total).toInt())
        }
        Work.ready.value = Models.ready(this)
        return Status.Idle
    }

    private fun clip(i: Intent): Status {
        Models.unpack(this)
        Models.quicker(this, i.getStringExtra("lang") ?: "en") { stopped }
        if (!Python.isStarted()) Python.start(AndroidPlatform(this))
        val uri = i.data ?: return Status.Failed("No video was chosen.")
        val name = i.getStringExtra("name") ?: "video"
        val pfd = try {
            contentResolver.openFileDescriptor(uri, "r") ?: throw IOException()
        } catch (_: Exception) {
            return Status.Failed("Android won't let me open that video any more. Choose it again.")
        }
        var copy: File? = null
        val result = pfd.use {
            val direct = try { Os.lseek(pfd.fileDescriptor, 0, OsConstants.SEEK_SET); true } catch (_: Exception) { false }
            if (!direct) {   // a cloud file: it has to be on the phone first
                copy = File(cacheDir, "video").also { f ->
                    contentResolver.openInputStream(uri)!!.use { s -> f.outputStream().use { s.copyTo(it) } }
                }
            }
            val bin = applicationInfo.nativeLibraryDir
            val cfg = JSONObject()
                .put("home", filesDir.path).put("path", copy?.path ?: "").put("fd", if (direct) pfd.fd else -1)
                .put("name", name).put("size", i.getLongExtra("size", 0))
                .put("ffmpeg", "$bin/libffmpeg.so").put("ffprobe", "$bin/libffprobe.so")
                .put("whisper", "$bin/libwhisper.so").put("llama", "$bin/libllama.so")
                .put("clips", i.getIntExtra("clips", 5)).put("shortest", i.getIntExtra("shortest", 25))
                .put("longest", i.getIntExtra("longest", 60)).put("style", i.getStringExtra("style"))
                .put("title", i.getStringExtra("title") ?: "start").put("fast", i.getBooleanExtra("fast", true)).put("hype", i.getBooleanExtra("hype", false)).put("small", i.getBooleanExtra("small", false))
                .put("minutes", if (i.getBooleanExtra("test", false)) 5 else 0)
                .put("threads", 4).put("place", i.getStringExtra("place") ?: "normal")
                .put("lang", i.getStringExtra("lang") ?: "en").put("look", i.getStringExtra("look") ?: "marker")
                .put("letters", i.getStringExtra("letters") ?: "medium").put("game", i.getBooleanExtra("game", false))
            val answer = Python.getInstance().getModule("clipper").callAttr("main", cfg.toString(), Listener(name).also { times.fill(0.0); step = 0; tick = 0L; charge = battery() }).toString()
            JSONObject(answer).also { report(i, it) }
        }
        copy?.delete()
        return when {
            result.has("clips") -> Status.Finished(result.getJSONArray("clips").length())
            result.has("cancelled") -> Status.Idle
            else -> Status.Failed(result.optString("error", "Something went wrong."))
        }
    }

    /** Some phones freeze an app that is out of sight. A clock that should tick every 2 seconds shows it. */
    @Volatile private var frozen = 0.0
    private fun watch() = thread(isDaemon = true) {
        frozen = 0.0
        var last = SystemClock.elapsedRealtime()
        while (Work.busy) {
            try { Thread.sleep(2000) } catch (_: InterruptedException) { return@thread }
            val now = SystemClock.elapsedRealtime()
            if (now - last > 12_000) frozen += (now - last - 2000) / 1000.0
            last = now
        }
    }

    private val times = DoubleArray(5)
    private var step = 0
    private var tick = 0L
    private var charge = 0

    private fun count(next: Int) {
        val now = SystemClock.elapsedRealtime()
        if (step in 1..5) times[step - 1] += (now - tick) / 1000.0
        step = next
        tick = now
    }

    private fun battery() = getSystemService(BatteryManager::class.java).getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY)

    private fun report(i: Intent, r: JSONObject) {
        val at = step
        count(0)
        val f = r.optJSONObject("info") ?: JSONObject()
        val length = f.optDouble("length", 0.0)
        val heard = f.optDouble("heard", 0.0)
        val made = r.optJSONArray("clips")?.length() ?: 0
        val wanted = i.getIntExtra("clips", 5)
        val memory = ActivityManager.MemoryInfo().also { getSystemService(ActivityManager::class.java).getMemoryInfo(it) }
        val chip = if (Build.VERSION.SDK_INT >= 31) "${Build.SOC_MANUFACTURER} ${Build.SOC_MODEL}" else "${Build.HARDWARE} ${Build.BOARD}"
        val rows = mutableListOf(
            "Result" to when {
                made > 0 -> "$made of $wanted clips made"
                r.has("cancelled") -> "You stopped it"
                else -> "Stopped at step $at: " + r.optString("error").take(220)
            },
            "Total time" to Report.span(times.sum()),
            "Video length" to Report.span(length))
        steps.forEachIndexed { n, name -> rows += "${n + 1}. $name" to if (times[n] > 0) Report.span(times[n]) else "-" }
        rows += "1-hour video" to (Report.hour(times, length, heard, f.optInt("checked"), made, wanted,
            f.optString("scan") != "careful" || !File(Models.folder(this), "ggml-tiny.en-q5_1.bin").exists())
            ?.let { "about " + Report.span(it) } ?: if (made > 0) "can't tell, part was done earlier" else "-")
        rows += "Words heard" to f.optInt("words").toString()
        rows += "Moments" to "${f.optInt("checked")} checked, ${f.optInt("rated")} rated by AI"
        rows += "Listening" to f.optString("scan", "-")
        rows += "Mode" to if (i.getBooleanExtra("fast", true)) "fast" else "best quality"
        rows += "Editing" to if (i.getBooleanExtra("hype", false)) "hype" else "simple"
        val people = f.optDouble("on_faces", 0.0)
        val whole = f.optDouble("on_whole", 0.0)
        if (f.has("faces")) rows += "Following faces" to f.optString("faces").take(160)
        else if (people + whole > 0) rows += "Following faces" to "%.0f%% of the time, whole picture %.0f%%".format(100 * people / (people + whole), 100 * whole / (people + whole))
        if (i.getBooleanExtra("game", false)) rows += "Gaming" to "${f.optInt("loud")} loud moments found"
        if (i.getStringExtra("style") == "split") rows += "Facecam" to "found in ${f.optInt("split")} of $made clips, faces seen ${f.optJSONArray("camera")?.join(", ") ?: "-"} of 16"
        rows += "Frozen by phone" to if (frozen < 20) "no" else Report.span(frozen)
        if (f.has("language")) rows += "Language" to f.optString("language")
        rows += "Settings" to "${i.getIntExtra("shortest", 25)}-${i.getIntExtra("longest", 60)} s, ${i.getStringExtra("style")}, ${i.getStringExtra("look")}, " +
            if (i.getBooleanExtra("small", false)) "720p" else "1080p"
        rows += "Closed by phone" to Pending.closed(this).let { if (it == 0) "no" else "$it times, ${Pending.why(this)}" }
        rows += "Battery" to "$charge% to ${battery()}%"
        rows += "Phone" to "${Build.MANUFACTURER} ${Build.MODEL}, Android ${Build.VERSION.RELEASE}"
        rows += "Chip" to chip + if (f.optBoolean("quick")) " (fast version)" else " (older-chip version)"
        rows += "Memory" to "%.1f GB, %.1f GB free".format(memory.totalMem / 1e9, memory.availMem / 1e9)
        rows += "App" to (packageManager.getPackageInfo(packageName, 0).versionName ?: "")
        Report.save(this, rows)
    }

    /** Called from the Python engine. */
    inner class Listener(private val video: String) {
        fun onProgress(step: Int, fraction: Double, text: String) {
            if (step != this@ClipService.step) count(step)
            Work.status.value = Status.Working(video, step, fraction.toFloat(), text)
            update(steps[step - 1], (fraction * 100).toInt())
        }

        fun faces(folder: String): String = Faces.find(File(folder)).toString()

        fun corners(folder: String): String = Faces.corners(File(folder)).toString()

        fun average(folder: String): String = Faces.average(File(folder)).toString()

        fun onClip(json: String): String {
            val o = JSONObject(json)
            val file = File(o.getString("file"))
            val values = ContentValues().apply {
                put(MediaStore.Video.Media.DISPLAY_NAME, file.name)
                put(MediaStore.Video.Media.MIME_TYPE, "video/mp4")
                put(MediaStore.Video.Media.RELATIVE_PATH, Environment.DIRECTORY_MOVIES + "/AutoClip")
                put(MediaStore.Video.Media.IS_PENDING, 1)
            }
            val uri = contentResolver.insert(MediaStore.Video.Media.EXTERNAL_CONTENT_URI, values)
                ?: throw IOException("Couldn't save to the gallery.")
            contentResolver.openOutputStream(uri)!!.use { out -> file.inputStream().use { it.copyTo(out) } }
            contentResolver.update(uri, ContentValues().apply { put(MediaStore.Video.Media.IS_PENDING, 0) }, null, null)
            file.delete()
            Clips.add(this@ClipService, Clip(uri.toString(), o.getString("title"), o.getString("caption"),
                o.getString("hashtags"), o.getDouble("start"), o.getDouble("duration"), video))
            return uri.toString()
        }
    }

    private fun open() = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

    private fun note(text: String, percent: Int) = Notification.Builder(this, "work")
        .setSmallIcon(R.drawable.ic_note).setContentTitle(text).setOngoing(true).setOnlyAlertOnce(true)
        .setContentText("$percent%").setProgress(100, percent, false).setContentIntent(open()).build()

    private fun update(text: String, percent: Int) {
        val now = System.currentTimeMillis()
        if (now - shown < 1000) return
        shown = now
        notes.notify(WORK, note(text, percent))
    }

    private fun tell(end: Status) {
        val text = when (end) {
            is Status.Finished -> if (end.count == 1) "1 clip is ready" else "${end.count} clips are ready"
            is Status.Failed -> "AutoClip stopped. Tap to see why."
            else -> return
        }
        notes.notify(DONE, Notification.Builder(this, "done").setSmallIcon(R.drawable.ic_note)
            .setContentTitle(text).setAutoCancel(true).setContentIntent(open()).build())
    }
}

val steps = listOf("Taking out the audio", "Listening to the video", "Finding the best moments",
    "Writing titles", "Making the clips")
