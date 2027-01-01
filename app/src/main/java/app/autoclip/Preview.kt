package app.autoclip

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Shadow
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.clipRect
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp

private val Yellow = Color(0xFFFFE500)
private val Dark = Color(0xFF101010)
private const val SEAM = 760f               // the line between face and game; the real one depends on the video

/** A wide example video, 1600 by 900: a person talking, or a game with the streamer in the corner. */
private fun DrawScope.scene(at: Rect, game: Boolean, dim: Boolean = false) {
    val u = at.width / 1600f
    fun o(x: Float, y: Float) = Offset(at.left + x * u, at.top + y * u)
    fun person(x: Float, y: Float, s: Float) {
        drawCircle(Color(0xFF2B1D16), 118 * s * u, o(x, y - 20 * s))
        drawCircle(Color(0xFFB9805C), 102 * s * u, o(x, y + 8 * s))
        drawCircle(Dark, 11 * s * u, o(x - 36 * s, y)); drawCircle(Dark, 11 * s * u, o(x + 36 * s, y))
        drawArc(Dark, 20f, 140f, false, o(x - 40 * s, y + 5 * s), Size(80 * s * u, 60 * s * u), style = androidx.compose.ui.graphics.drawscope.Stroke(8 * s * u))
        drawRoundRect(Color(0xFFD8433B), o(x - 215 * s, y + 125 * s), Size(430 * s * u, 560 * s * u), CornerRadius(150 * s * u))
    }
    if (game) {
        drawRect(Brush.verticalGradient(listOf(Color(0xFF6FB7E8), Color(0xFFCDE8F5)), at.top, at.top + 430 * u), at.topLeft, Size(at.width, 430 * u))
        drawRect(Color(0xFF5E9E4B), o(0f, 430f), Size(at.width, 470 * u))
        for ((x, w, h) in listOf(Triple(480f, 150f, 210f), Triple(1010f, 190f, 290f), Triple(1330f, 140f, 180f)))
            drawRect(Color(0xFF8A6F55), o(x, 430 - h), Size(w * u, (h + 50) * u))
        drawRoundRect(Color(0xFF2E4B7A), o(725f, 470f), Size(150 * u, 250 * u), CornerRadius(50 * u))
        drawCircle(Color(0xFFE0B48F), 62 * u, o(800f, 425f))
        drawCircle(Color(0xFFFF4040), 34 * u, o(1100f, 330f), style = androidx.compose.ui.graphics.drawscope.Stroke(9 * u))
        clipRect(at.left + 30 * u, at.top + 30 * u, at.left + 430 * u, at.top + 310 * u) {
            drawRect(Color(0xFF3B2F5C), o(30f, 30f), Size(400 * u, 280 * u))
            person(230f, 140f, .72f)
        }
    } else {
        drawRect(Brush.horizontalGradient(listOf(Color(0xFF31455C), Color(0xFF6C7F93)), at.left, at.right), at.topLeft, at.size)
        drawRect(Color(0xFF8C6A45), o(0f, 730f), Size(at.width, 170 * u))
        drawRoundRect(Color(0xFFF0D9A0), o(190f, 190f), Size(230 * u, 300 * u), CornerRadius(20 * u))
        person(1000f, 330f, 1.05f)
    }
    if (dim) drawRect(Color(0xB3181A20), at.topLeft, at.size)
}

/** What a finished clip will look like, with the same places and sizes as the real one. */
@Composable
fun Preview(s: Settings, width: Dp, buttons: Boolean = false) {
    val c = LocalContext.current
    val anton = remember { FontFamily(Font("Anton-Regular.ttf", c.assets)) }
    val poppins = remember { FontFamily(Font("Poppins-Bold.ttf", c.assets)) }
    val u = width / 1080                    // one step of the real clip, which is 1080 by 1920
    val d = LocalDensity.current
    val split = s.style == "split"
    val meme = s.style == "meme"
    Box(Modifier.size(width, u * 1920).clip(RoundedCornerShape(u * 50)).background(if (meme) Color.White else Dark).clearAndSetSemantics { }) {
        Canvas(Modifier.fillMaxSize()) {
            val k = size.width / 1080f
            /** Draws the part of the wide video (in its own 1600 by 900) into a place on the screen. */
            fun put(top: Float, high: Float, from: Rect) {
                val z = 1080f / from.width
                clipRect(0f, top * k, size.width, (top + high) * k) {
                    scene(Rect(Offset(-from.left * z * k, (top - from.top * z) * k), Size(1600 * z * k, 900 * z * k)), s.game || split)
                }
            }
            val game = s.game || split
            when (s.style) {
                "split" -> {
                    put(0f, SEAM, Rect(30f, 30f, 428f, 310f))
                    put(SEAM, 1920 - SEAM, Rect(420f, 0f, 1258f, 900f))
                }
                "center" -> put(0f, 1920f, if (game) Rect(30f, 0f, 536f, 900f) else Rect(747f, 0f, 1253f, 900f))
                "meme" -> put(560f, 1080f, if (game) Rect(350f, 0f, 1250f, 900f) else Rect(350f, 0f, 1250f, 900f))
                else -> {
                    val z = 1920f / 900
                    scene(Rect(Offset(-(800 * z - 540) * k, 0f), Size(1600 * z * k, 1920 * k)), game, true)
                    if (s.style == "blur") put(555f, 810f, Rect(200f, 0f, 1400f, 900f)) else put(656f, 608f, Rect(0f, 0f, 1600f, 900f))
                }
            }
            if (buttons) {                  // where TikTok, Reels and Shorts put their own things
                val grey = Color(0x73FFFFFF)
                val under = Color(0x59000000)
                for (y in listOf(1010f, 1170f, 1330f, 1490f)) {
                    drawCircle(under, 58 * k, Offset(985 * k, y * k)); drawCircle(grey, 46 * k, Offset(985 * k, y * k))
                }
                drawRoundRect(grey, Offset(50 * k, 1700 * k), Size(420 * k, 34 * k), CornerRadius(17 * k))
                drawRoundRect(grey, Offset(50 * k, 1765 * k), Size(640 * k, 34 * k), CornerRadius(17 * k))
            }
        }

        fun style(font: FontFamily, px: Float, color: Color) = TextStyle(fontFamily = font, color = color, textAlign = TextAlign.Center,
            fontSize = with(d) { (u * (px / 1.5f)).toSp() }, lineHeight = with(d) { (u * px).toSp() })
        if (s.title != "off") {
            if (meme) Box(Modifier.fillMaxWidth().height(u * 550), Alignment.BottomCenter) { Text("Title goes here", style = style(poppins, 100f, Dark)) }
            else {
                val top = if (split) SEAM + (if (s.place == "high") 150 else 50) else if (s.style == "center") 150f else 270f
                Box(Modifier.fillMaxWidth().padding(top = u * (top - 16)), Alignment.TopCenter) {
                    Text("Title goes here", Modifier.background(Color.White).padding(horizontal = u * 16), style = style(anton, 96f, Dark))
                }
            }
        }
        if (s.look != "none") {
            val under = when {
                split && s.place == "high" -> SEAM + 60
                s.place == "low" -> 1660f
                s.place == "high" -> 1190f
                else -> 1480f
            }
            val big = mapOf("small" to .8f, "large" to 1.22f)[s.letters] ?: 1f
            Box(Modifier.fillMaxWidth().height(u * under), Alignment.BottomCenter) {
                val edge = Shadow(Color.Black, blurRadius = with(d) { (u * 18).toPx() })
                val a = style(anton, 104 * big, Color.White).copy(shadow = edge)
                when (s.look) {
                    "pop" -> Text("WOW", style = style(anton, 150 * big, Color.White).copy(shadow = edge))
                    "clean" -> Text("Subtitles go here", style = style(poppins, 66 * big, Color.White).copy(shadow = edge))
                    "neon" -> Text("SUBTITLES HERE", style = style(poppins, 108 * big, Color(0xFF00F0FF)).copy(shadow = Shadow(Color(0xFF0090B0), blurRadius = with(d) { (u * 30).toPx() })))
                    else -> Row {
                        val pink = Color(0xFFFF5CB4)
                        Text("SUBTITLES ", style = if (s.look == "fill") a.copy(color = pink) else a)
                        Text("HERE", if (s.look == "box") Modifier.background(Yellow, RoundedCornerShape(u * 15)).padding(horizontal = u * 15) else Modifier,
                            style = a.copy(color = when (s.look) { "marker" -> Yellow; "green" -> Color(0xFF39FF4D); "fill" -> pink; else -> Dark },
                                shadow = if (s.look == "box") null else edge))
                    }
                }
            }
        }
    }
}
