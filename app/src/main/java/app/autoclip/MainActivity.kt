package app.autoclip

import android.Manifest
import android.annotation.SuppressLint
import android.app.PictureInPictureParams
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.graphics.Bitmap
import android.media.MediaMetadataRetriever
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.provider.MediaStore
import android.util.Rational
import android.view.WindowManager
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

private val Ink = Color(0xFF101114)
private val Panel = Color(0xFF1C1E23)
private val Line = Color(0xFF383B43)
private val Paper = Color(0xFFF4F1EA)
private val Quiet = Color(0xFFA9ABB3)
private val Marker = Color(0xFFFFE500)
private val Round = RoundedCornerShape(14.dp)

class MainActivity : ComponentActivity() {
    private val picked = mutableStateOf<Source?>(null)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (savedInstanceState == null) take(intent)
        else savedInstanceState.getString("video")?.let { picked.value = describe(this, Uri.parse(it)) }
        setContent {
            MaterialTheme(colorScheme = darkColorScheme(primary = Marker, onPrimary = Ink, background = Ink,
                onBackground = Paper, surface = Panel, onSurface = Paper, onSurfaceVariant = Quiet, outline = Line)) {
                Surface(Modifier.fillMaxSize(), color = Ink, contentColor = Paper) {
                    if (small.value) Floating() else Screen(picked)
                }
            }
        }
        lifecycleScope.launch {
            var was = false
            Work.status.collect {
                if (Work.busy != was) {
                    was = Work.busy
                    if (was) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                    else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                    if (floats && Build.VERSION.SDK_INT >= 31) try { setPictureInPictureParams(shape(was)) } catch (_: Exception) { }
                }
            }
        }
    }

    // Phones may freeze an app that can't be seen. While it works, leaving it turns it into a small window.
    private val small = mutableStateOf(false)
    private val floats by lazy { packageManager.hasSystemFeature(PackageManager.FEATURE_PICTURE_IN_PICTURE) }

    private fun shape(auto: Boolean) = PictureInPictureParams.Builder().setAspectRatio(Rational(16, 9)).apply {
        if (Build.VERSION.SDK_INT >= 31) setAutoEnterEnabled(auto).setSeamlessResizeEnabled(false)
    }.build()

    override fun onUserLeaveHint() {
        super.onUserLeaveHint()
        if (floats && Work.busy && !isInPictureInPictureMode) try { enterPictureInPictureMode(shape(true)) } catch (_: Exception) { }
    }

    override fun onPictureInPictureModeChanged(on: Boolean, config: Configuration) {
        super.onPictureInPictureModeChanged(on, config)
        small.value = on
    }

    override fun onNewIntent(intent: Intent) { super.onNewIntent(intent); take(intent) }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        picked.value?.let { outState.putString("video", it.uri.toString()) }
    }

    @Suppress("DEPRECATION")
    private fun take(i: Intent?) {
        if (i?.action == Intent.ACTION_SEND)
            i.getParcelableExtra<Uri>(Intent.EXTRA_STREAM)?.let { picked.value = describe(this, it) }
    }
}

/** What the small window shows while another app is open. */
@Composable
private fun Floating() {
    val status by Work.status.collectAsStateWithLifecycle()
    Column(Modifier.fillMaxSize().padding(12.dp), Arrangement.Center) {
        val (text, f) = when (val s = status) {
            is Status.Working -> "${s.step}/5 ${steps[s.step - 1]}" to s.fraction
            is Status.Downloading -> "Downloading" to s.done.toFloat() / s.total
            is Status.Finished -> "Clips ready: ${s.count}" to 1f
            is Status.Failed -> "It stopped. Tap to open" to 0f
            Status.Idle -> "AutoClip" to 0f
        }
        Text(text, fontSize = 13.sp, lineHeight = 16.sp, fontWeight = FontWeight.Medium, maxLines = 2)
        Text("${(f * 100).toInt()}%", fontSize = 26.sp, lineHeight = 32.sp, fontWeight = FontWeight.Bold, color = Marker)
        Spacer(Modifier.height(4.dp))
        Bar(f)
    }
}

@Composable
private fun Screen(picked: MutableState<Source?>) {
    val c = LocalContext.current
    val status by Work.status.collectAsStateWithLifecycle()
    val ready by Work.ready.collectAsStateWithLifecycle()
    val clips by Clips.all.collectAsStateWithLifecycle()
    var tab by remember { mutableIntStateOf(0) }
    val askNotes = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { }
    LaunchedEffect(status) {
        if (status is Status.Finished) { tab = 1 }
    }
    var report by remember { mutableStateOf(false) }
    val rows by Report.rows.collectAsStateWithLifecycle()
    BackHandler(tab == 1) { tab = 0 }
    if (report) {
        BackHandler { report = false }
        ReportPage(rows) { report = false }
        return
    }
    Column(Modifier.fillMaxSize().systemBarsPadding()) {
        Box(Modifier.weight(1f)) {
            val s = status
            when {
                tab == 1 -> ClipList(clips, rows.isNotEmpty()) { report = true }
                s is Status.Downloading -> Downloading(s)
                s is Status.Working -> Working(s)
                !ready -> Setup(s) {
                    if (Build.VERSION.SDK_INT >= 33) askNotes.launch(Manifest.permission.POST_NOTIFICATIONS)
                    ClipService.download(c)
                }
                else -> Make(picked, s) { report = true }
            }
        }
        HorizontalDivider(color = Line)
        Row(Modifier.fillMaxWidth()) {
            Tab("Make", tab == 0, Modifier.weight(1f)) { tab = 0 }
            Tab(if (clips.isEmpty()) "Clips" else "Clips (${clips.size})", tab == 1, Modifier.weight(1f)) {
                tab = 1
                if (Work.status.value is Status.Finished) Work.status.value = Status.Idle
            }
        }
    }
}

@Composable
private fun Tab(text: String, on: Boolean, m: Modifier, go: () -> Unit) {
    Box(m.height(56.dp).selectable(on, role = Role.Tab, onClick = go), Alignment.Center) {
        Text(text, fontSize = 16.sp, fontWeight = FontWeight.Medium, color = if (on) Marker else Quiet)
    }
}

/** Headings look like the captions the app makes: heavy letters, one word marked. */
@Composable
private fun Headline(before: String, marked: String, after: String = "") {
    val c = LocalContext.current
    val anton = remember { FontFamily(Font("Anton-Regular.ttf", c.assets)) }
    val style = TextStyle(fontFamily = anton, fontSize = 34.sp, lineHeight = 44.sp)
    @OptIn(ExperimentalLayoutApi::class)
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.Center) {
        before.split(" ").filter { it.isNotEmpty() }.forEach { Text(it, style = style) }
        Text(marked, style = style, color = Ink, modifier = Modifier.background(Marker).padding(horizontal = 8.dp))
        after.split(" ").filter { it.isNotEmpty() }.forEach { Text(it, style = style) }
    }
}

@Composable
private fun Body(text: String, m: Modifier = Modifier, color: Color = Quiet) =
    Text(text, m, color = color, fontSize = 15.sp, lineHeight = 22.sp)

@Composable
private fun Big(text: String, enabled: Boolean = true, go: () -> Unit) {
    Button(go, Modifier.fillMaxWidth().height(56.dp), enabled = enabled, shape = Round,
        colors = ButtonDefaults.buttonColors(containerColor = Marker, contentColor = Ink,
            disabledContainerColor = Panel, disabledContentColor = Quiet)) {
        Text(text, fontSize = 17.sp, fontWeight = FontWeight.Bold)
    }
}

@Composable
private fun Problem(text: String) {
    Column(Modifier.fillMaxWidth().clip(Round).background(Color(0xFF3A1D1D)).padding(16.dp)) {
        Text("It stopped", fontWeight = FontWeight.Bold, fontSize = 16.sp)
        Spacer(Modifier.height(4.dp))
        Body(text, color = Paper)
    }
}

@Composable
private fun Page(content: @Composable ColumnScope.() -> Unit) = Column(
    Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(20.dp),
    verticalArrangement = Arrangement.spacedBy(20.dp), content = content)

// ------------------------------------------------------------------ first start
@Composable
private fun Setup(s: Status, go: () -> Unit) = Page {
    Spacer(Modifier.height(24.dp))
    Headline("Long video in, short", "clips", "out")
    Body("AutoClip finds the best moments, adds word-by-word subtitles and a title, and saves vertical clips to your gallery.")
    Body("First it needs its AI: one download of about 1.4 GB, best on Wi-Fi. After that it works with no internet, and your videos never leave this phone.")
    if (s is Status.Failed) Problem(s.message)
    Big("Download the AI", go = go)
}

@Composable
private fun Downloading(s: Status.Downloading) = Page {
    Spacer(Modifier.height(24.dp))
    Headline("Getting the", "AI", "ready")
    Bar(s.done.toFloat() / s.total)
    Body("%.2f of %.2f GB".format(s.done / 1e9, s.total / 1e9))
    Body("You can use other apps. If the internet drops, it continues where it stopped.")
    Ghost("Stop") { ClipService.stop() }
}

@Composable
private fun Bar(f: Float) = LinearProgressIndicator({ f }, Modifier.fillMaxWidth().height(10.dp).clip(Round),
    color = Marker, trackColor = Panel, gapSize = 0.dp, drawStopIndicator = {})

@Composable
private fun Ghost(text: String, m: Modifier = Modifier.fillMaxWidth(), go: () -> Unit) =
    OutlinedButton(go, m.heightIn(min = 48.dp), shape = Round, border = androidx.compose.foundation.BorderStroke(1.dp, Line),
        contentPadding = PaddingValues(horizontal = 12.dp),
        colors = ButtonDefaults.outlinedButtonColors(contentColor = Paper)) { Text(text, fontSize = 15.sp, maxLines = 1) }

// ------------------------------------------------------------------ make
@Composable
private fun Make(picked: MutableState<Source?>, status: Status, report: () -> Unit) {
    val c = LocalContext.current
    var set by remember { mutableStateOf(Settings.load(c)) }
    fun change(n: Settings) { set = n; n.save(c) }
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) {
            try { c.contentResolver.takePersistableUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION) } catch (_: SecurityException) { }
            picked.value = describe(c, uri)
            if (Work.status.value is Status.Failed) Work.status.value = Status.Idle
        }
    }
    val video = picked.value
    Column(Modifier.fillMaxSize()) {
        Column(Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(20.dp),
            verticalArrangement = Arrangement.spacedBy(22.dp)) {
            Headline("Make", "clips")
            val left by Pending.left.collectAsStateWithLifecycle()
            left?.let { old ->
                Card {
                    Text("Your phone closed AutoClip", fontWeight = FontWeight.Bold, fontSize = 16.sp)
                    Body("${old.name} isn't finished. The parts that were done are saved.", color = Paper)
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Ghost("Not now", Modifier.weight(1f)) { Pending.end(c) }
                        Button({ ClipService.clip(c, old, set) }, Modifier.weight(1f).heightIn(min = 48.dp), shape = Round) {
                            Text("Continue", fontSize = 15.sp, fontWeight = FontWeight.Bold)
                        }
                    }
                }
                Huawei()
            }
            if (status is Status.Failed) {
                Problem(status.message)
                Ghost("Show report", go = report)
            }
            VideoBox(video) { pick.launch(arrayOf("video/*")) }
            Choice("Language in the video", listOf("en" to "English", "tl" to "Tagalog / Taglish"), set.lang) { change(set.copy(lang = it)) }
            if (!Models.ready(c, set.lang)) Card {
                Body("Tagalog needs one more download of about 630 MB, best on Wi-Fi. After that it works offline too. It is slower than English.", color = Paper)
                Ghost("Download Tagalog") { ClipService.download(c, "tl") }
            }
            Choice("Kind of video", listOf(false to "Talking", true to "Gaming"), set.game) {
                change(set.copy(game = it, style = if (it) "split" else if (set.style == "split") "center" else set.style))
            }
            if (set.game) Body("Looks for screams, shouting and loud game moments, and starts a few seconds before them. Works offline.")
            Choice("How many clips", listOf(3 to "3", 5 to "5", 8 to "8", 12 to "12"), set.clips) { change(set.copy(clips = it)) }
            Choice("Clip length", listOf(15 to "15-30 s", 25 to "25-60 s", 45 to "45-90 s"), set.shortest) {
                change(set.copy(shortest = it, longest = mapOf(15 to 30, 25 to 60, 45 to 90)[it]!!))
            }
            Looks(set) { change(set.copy(style = it)) }
            if (set.style == "split") Body("The streamer's face on top, the game below. If a clip has no small camera picture, it follows faces instead.")
            if (set.style == "center") Body("Fills the screen and keeps the person in the picture. Parts with no face, or with people far apart, show the whole picture.")
            Choice("Speed", listOf(true to "Fast", false to "Best quality"), set.fast) { change(set.copy(fast = it)) }
            Body(if (set.fast) "Much quicker. Titles are real lines from the video. Subtitles get more words wrong, most of all in Tagalog."
                else "Listens twice and lets the AI rate moments and write titles. Takes several times longer.")
            Choice("Editing", listOf(false to "Simple", true to "Hype"), set.hype) { change(set.copy(hype = it)) }
            if (set.hype) Body("Adds punch zooms, flashes and sound effects on strong words and loud moments. Good with Neon glow or One big word.")
            Choice("Title on the video", listOf("start" to "First 3 s", "all" to "Whole clip", "off" to "Off"), set.title) { change(set.copy(title = it)) }
            Captions(set.look) { change(set.copy(look = it)) }
            Places(set) { change(it) }
            Column {
                Switchy("Faster, smaller clips", "720p instead of 1080p", set.small) { change(set.copy(small = it)) }
                Switchy("Quick test", "Only use the first 5 minutes", set.test) { change(set.copy(test = it)) }
            }
        }
        Box(Modifier.padding(20.dp, 12.dp)) {
            val able = Models.ready(c, set.lang)
            Big(if (video == null) "Choose a video first" else if (!able) "Download Tagalog first" else "Make clips", video != null && able) {
                video?.let { ClipService.clip(c, it, set) }
            }
        }
    }
}

@Composable
private fun VideoBox(video: Source?, go: () -> Unit) {
    val c = LocalContext.current
    val look by produceState<Pair<Bitmap?, String>>(null to "", video) {
        value = if (video == null) null to "" else withContext(Dispatchers.IO) { peek(c, video.uri) }
    }
    Column(Modifier.fillMaxWidth().clip(Round).background(Panel).clickable(role = Role.Button, onClick = go)) {
        if (video == null) {
            Column(Modifier.fillMaxWidth().padding(vertical = 40.dp, horizontal = 20.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                Image(painterResource(R.drawable.ic_front), null, Modifier.size(96.dp))
                Text("Choose a video", fontSize = 18.sp, fontWeight = FontWeight.Bold)
                Spacer(Modifier.height(4.dp))
                Body("Podcasts, interviews, vlogs, talks and game streams")
            }
        } else {
            look.first?.let { Image(it.asImageBitmap(), null, Modifier.fillMaxWidth().aspectRatio(16f / 9), contentScale = ContentScale.Crop) }
            Row(Modifier.padding(16.dp), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(video.name, fontSize = 16.sp, fontWeight = FontWeight.Medium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    if (look.second.isNotEmpty()) Body(look.second)
                }
                Text("Change", color = Marker, fontSize = 15.sp, modifier = Modifier.padding(start = 12.dp))
            }
        }
    }
}

private fun peek(c: Context, uri: Uri): Pair<Bitmap?, String> {
    val r = MediaMetadataRetriever()
    return try {
        r.setDataSource(c, uri)
        val ms = r.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION)?.toLongOrNull() ?: 0
        r.getScaledFrameAtTime(ms * 200, MediaMetadataRetriever.OPTION_CLOSEST_SYNC, 720, 720) to clock(ms / 1000.0)
    } catch (_: Exception) { null to "" } finally { r.release() }
}

@Composable
private fun <T> Choice(label: String, options: List<Pair<T, String>>, now: T, set: (T) -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Text(label, fontSize = 16.sp, fontWeight = FontWeight.Medium)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            options.forEach { (v, text) ->
                val on = v == now
                Box(Modifier.weight(1f).height(48.dp).clip(Round).background(if (on) Paper else Panel)
                    .selectable(on, role = Role.RadioButton) { set(v) }, Alignment.Center) {
                    Text(text, color = if (on) Ink else Paper, fontSize = 15.sp, fontWeight = FontWeight.Medium)
                }
            }
        }
    }
}

/** Every style shown the way it will look, on a small piece of picture. */
@Composable
private fun Captions(now: String, set: (String) -> Unit) {
    val c = LocalContext.current
    val anton = remember { FontFamily(Font("Anton-Regular.ttf", c.assets)) }
    val poppins = remember { FontFamily(Font("Poppins-Bold.ttf", c.assets)) }
    val white = Color.White
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Text("Subtitle style", fontSize = 16.sp, fontWeight = FontWeight.Medium)
        listOf("marker" to "Yellow word", "green" to "Green word", "fill" to "Fill pink", "neon" to "Neon glow", "box" to "Yellow box", "pop" to "One big word", "clean" to "Clean", "none" to "No subtitles")
            .chunked(2).forEach { pair ->
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    pair.forEach { (id, name) ->
                        val on = id == now
                        Column(Modifier.weight(1f).clip(Round).background(Panel).border(2.dp, if (on) Marker else Color.Transparent, Round)
                            .selectable(on, role = Role.RadioButton) { set(id) }.padding(8.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                            Row(Modifier.fillMaxWidth().height(58.dp).clip(RoundedCornerShape(8.dp)).background(Color(0xFF4A5563)),
                                Arrangement.Center, Alignment.CenterVertically) {
                                val a = TextStyle(fontFamily = anton, fontSize = 20.sp, color = white)
                                when (id) {
                                    "pop" -> Text("WOW", style = a.copy(fontSize = 30.sp))
                                    "none" -> Text("Video already has them", style = a.copy(fontFamily = poppins, fontSize = 11.sp, color = Color(0xFFC9CDD3)))
                                    "neon" -> Text("LIKE THIS", style = a.copy(fontFamily = poppins, fontSize = 17.sp, color = Color(0xFF00F0FF),
                                        shadow = androidx.compose.ui.graphics.Shadow(Color(0xFF00F0FF), blurRadius = 24f)))
                                    "clean" -> Text("Like this one", style = a.copy(fontFamily = poppins, fontSize = 14.sp))
                                    else -> {
                                        Text("LIKE ", style = a.copy(color = if (id == "fill") Color(0xFFFF5CB4) else white))
                                        Text("THIS", style = a.copy(color = when (id) { "marker" -> Marker; "green" -> Color(0xFF39FF4D)
                                            "fill" -> Color(0xFFFF5CB4); else -> Ink }),
                                            modifier = if (id == "box") Modifier.background(Marker, RoundedCornerShape(5.dp)).padding(horizontal = 5.dp) else Modifier)
                                        Text(" ONE", style = a)
                                    }
                                }
                            }
                            Text(name, Modifier.padding(top = 6.dp), fontSize = 13.sp, color = if (on) Paper else Quiet)
                        }
                    if (pair.size == 1) Spacer(Modifier.weight(1f))
                    }
                }
            }
    }
}

/** Every look as a small example of the finished clip, with the title and subtitles where they will be. */
@Composable
private fun Looks(now: Settings, set: (String) -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Text("Look", fontSize = 16.sp, fontWeight = FontWeight.Medium)
        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            for ((id, name) in listOf("split" to "Game split", "center" to "Follow faces", "blur" to "Blurred edges", "full" to "Whole picture", "meme" to "White meme")) {
                val on = id == now.style
                Column(Modifier.clip(Round).background(Panel).border(2.dp, if (on) Marker else Color.Transparent, Round)
                    .selectable(on, role = Role.RadioButton) { set(id) }.padding(8.dp),
                    horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Preview(now.copy(style = id), 100.dp)
                    Text(name, fontSize = 13.sp, color = if (on) Paper else Quiet, textAlign = TextAlign.Center)
                }
            }
        }
    }
}

/** The places of the title and subtitles, next to a picture that changes with every tap. */
@Composable
private fun Places(s: Settings, change: (Settings) -> Unit) {
    Row(horizontalArrangement = Arrangement.spacedBy(14.dp)) {
        Preview(s, 176.dp, buttons = true)
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Stack("Subtitle height", listOf("high" to if (s.style == "split") "High (on the line)" else "High", "normal" to "Normal", "low" to "Low"), s.place) { change(s.copy(place = it)) }
            Spacer(Modifier.height(6.dp))
            Stack("Subtitle size", listOf("small" to "Small", "medium" to "Medium", "large" to "Large"), s.letters) { change(s.copy(letters = it)) }
        }
    }
    Body("Example of your finished clip. The white marks show where TikTok puts its buttons and text." +
        (if (s.place == "low") " Low can touch that text." else ""))
}

@Composable
private fun Stack(label: String, options: List<Pair<String, String>>, now: String, set: (String) -> Unit) {
    Text(label, fontSize = 15.sp, fontWeight = FontWeight.Medium)
    options.forEach { (v, text) ->
        val on = v == now
        Box(Modifier.fillMaxWidth().heightIn(min = 40.dp).clip(Round).background(if (on) Paper else Panel)
            .selectable(on, role = Role.RadioButton) { set(v) }.padding(horizontal = 6.dp), Alignment.Center) {
            Text(text, color = if (on) Ink else Paper, fontSize = 14.sp, fontWeight = FontWeight.Medium, textAlign = TextAlign.Center)
        }
    }
}

@Composable
private fun Switchy(text: String, more: String?, on: Boolean, set: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth().toggleable(on, role = Role.Switch, onValueChange = set).padding(vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(text, fontSize = 16.sp)
            if (more != null) Body(more)
        }
        Switch(on, null, colors = SwitchDefaults.colors(checkedTrackColor = Marker, checkedThumbColor = Ink,
            uncheckedTrackColor = Panel, uncheckedBorderColor = Line, uncheckedThumbColor = Quiet))
    }
}

// ------------------------------------------------------------------ working
@Composable
private fun Working(s: Status.Working) = Page {
    val c = LocalContext.current
    Headline("Working on your", "clips")
    Text(s.video, color = Quiet, fontSize = 15.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
    Column(verticalArrangement = Arrangement.spacedBy(18.dp)) {
        steps.forEachIndexed { i, name ->
            val n = i + 1
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Row {
                    Text(name, Modifier.weight(1f), fontSize = 17.sp, color = if (n == s.step) Paper else Quiet,
                        fontWeight = if (n == s.step) FontWeight.Bold else FontWeight.Normal)
                    Text(if (n < s.step) "Done" else if (n == s.step) "${(s.fraction * 100).toInt()}%" else "",
                        fontSize = 15.sp, color = if (n == s.step) Marker else Quiet)
                }
                if (n == s.step) {
                    Bar(s.fraction)
                    if (s.note.isNotEmpty()) Body(s.note.replaceFirstChar { it.uppercase() })
                }
            }
        }
    }
    Body("You can use other apps: AutoClip shrinks to a small window. Keep that window open, because some phones freeze apps that can't be seen. Keep the phone charging.")
    if (!allowed(c)) {
        Card {
            Body("This phone may close AutoClip to save battery. Let it run in the background so long videos can finish.", color = Paper)
            Ghost("Allow background running") { askBattery(c) }
        }
    } else Huawei()
    Ghost("Stop") { ClipService.stop() }
    Body("If you stop, the finished parts are kept. Start the same video again to continue.")
}

@Composable
private fun Card(content: @Composable ColumnScope.() -> Unit) = Column(
    Modifier.fillMaxWidth().clip(Round).background(Panel).padding(16.dp),
    verticalArrangement = Arrangement.spacedBy(12.dp), content = content)

/** Huawei and Honor phones close apps unless a second setting is changed too. */
@Composable
private fun Huawei() {
    val c = LocalContext.current
    val store = remember { c.getSharedPreferences("settings", Context.MODE_PRIVATE) }
    var done by remember { mutableStateOf(store.getBoolean("huawei", false)) }
    if (done || Build.MANUFACTURER.lowercase() !in listOf("huawei", "honor")) return
    Card {
        Text("Keep it running when you leave", fontWeight = FontWeight.Bold, fontSize = 16.sp)
        Body("Huawei closes apps in the background. In App launch, find AutoClip, turn off Manage automatically, and leave all three switches on.", color = Paper)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Ghost("Open setting", Modifier.weight(1f)) { appLaunch(c) }
            Ghost("I did it", Modifier.weight(1f)) { store.edit().putBoolean("huawei", true).apply(); done = true }
        }
    }
}

private fun appLaunch(c: Context) {
    val p = "com.huawei.systemmanager"
    val tries = listOf("$p.startupmgr.ui.StartupNormalAppListActivity", "$p.appcontrol.activity.StartupAppControlActivity")
        .map { Intent().setClassName(p, it) } +
        Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:${c.packageName}"))
    for (i in tries) try { c.startActivity(i); return } catch (_: Exception) { }
}

private fun allowed(c: Context) = c.getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(c.packageName)

@SuppressLint("BatteryLife")
private fun askBattery(c: Context) {
    try {
        c.startActivity(Intent(android.provider.Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:${c.packageName}")))
    } catch (_: Exception) {
        c.startActivity(Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:${c.packageName}")))
    }
}

// ------------------------------------------------------------------ clips
@Composable
private fun ClipList(clips: List<Clip>, hasReport: Boolean, report: () -> Unit) {
    if (clips.isEmpty()) {
        Page {
            Headline("Your", "clips")
            Body("Nothing here yet. Clips you make show up here and in your gallery, in the AutoClip album.")
        }
        return
    }
    LazyColumn(contentPadding = PaddingValues(20.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
        item { Headline("Your", "clips") }
        if (hasReport) item { Ghost("Show report", go = report) }
        items(clips, key = { it.uri }) { ClipCard(it) }
    }
}

/** Everything on one screen, so one screenshot is enough. */
@Composable
private fun ReportPage(rows: List<Pair<String, String>>, close: () -> Unit) {
    Column(Modifier.fillMaxSize().systemBarsPadding().padding(horizontal = 20.dp, vertical = 12.dp)) {
        Headline("Last", "report")
        Spacer(Modifier.height(8.dp))
        Column(Modifier.weight(1f).verticalScroll(rememberScrollState())) {
            rows.forEach { (name, text) ->
                Row(Modifier.fillMaxWidth().padding(vertical = 5.dp)) {
                    Text(name, Modifier.weight(0.42f).padding(end = 10.dp), fontSize = 14.sp, lineHeight = 18.sp, color = Quiet)
                    Text(text, Modifier.weight(0.58f), fontSize = 14.sp, lineHeight = 18.sp,
                        color = if (name == "Total time" || name == "1-hour video") Marker else Paper)
                }
            }
        }
        Body("Take a screenshot of this page and send it to Claude.", Modifier.padding(vertical = 8.dp))
        Ghost("Close", go = close)
    }
}

@Composable
private fun ClipCard(clip: Clip) {
    val c = LocalContext.current
    val uri = remember(clip.uri) { Uri.parse(clip.uri) }
    val thumb by produceState<Bitmap?>(null, clip.uri) { value = withContext(Dispatchers.IO) { peek(c, uri).first } }
    Column(Modifier.fillMaxWidth().clip(Round).background(Panel).padding(14.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Row(horizontalArrangement = Arrangement.spacedBy(14.dp)) {
            Box(Modifier.size(84.dp, 149.dp).clip(RoundedCornerShape(8.dp)).background(Line)
                .clickable(onClickLabel = "Play") { play(c, uri) }) {
                thumb?.let { Image(it.asImageBitmap(), "Preview", Modifier.fillMaxSize(), contentScale = ContentScale.Crop) }
                Text(clock(clip.duration), Modifier.align(Alignment.BottomEnd).padding(4.dp).background(Ink).padding(horizontal = 5.dp), fontSize = 12.sp)
            }
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text(clip.title, fontSize = 17.sp, lineHeight = 22.sp, fontWeight = FontWeight.Bold)
                Text(clip.post, fontSize = 14.sp, lineHeight = 20.sp, color = Quiet, maxLines = 5, overflow = TextOverflow.Ellipsis)
                Text("From ${clock(clip.start)} in ${clip.video}", fontSize = 13.sp, color = Quiet, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Ghost("Play", Modifier.weight(1f)) { play(c, uri) }
            Ghost("Share", Modifier.weight(1f)) {
                val send = Intent(Intent.ACTION_SEND).setType("video/mp4").putExtra(Intent.EXTRA_STREAM, uri)
                    .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                send.clipData = ClipData.newRawUri(null, uri)
                c.startActivity(Intent.createChooser(send, null))
            }
            Ghost("Copy text", Modifier.weight(1.2f)) {
                c.getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText("Caption", clip.post))
                Toast.makeText(c, "Caption copied", Toast.LENGTH_SHORT).show()
            }
        }
    }
}

private fun play(c: Context, uri: Uri) {
    val there = try {
        c.contentResolver.query(uri, arrayOf(MediaStore.Video.Media._ID), null, null, null)?.use { it.count > 0 } ?: false
    } catch (_: Exception) { false }
    if (!there) {
        Clips.all.value.find { it.uri == uri.toString() }?.let { Clips.forget(c, it) }
        Toast.makeText(c, "That clip was deleted from the gallery", Toast.LENGTH_SHORT).show()
        return
    }
    try {
        c.startActivity(Intent(Intent.ACTION_VIEW).setDataAndType(uri, "video/mp4").addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION))
    } catch (_: Exception) {
        Toast.makeText(c, "No video player found. Open the clip from your gallery.", Toast.LENGTH_LONG).show()
    }
}
