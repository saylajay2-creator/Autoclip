package app.autoclip

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import com.google.android.gms.tasks.Tasks
import com.google.mlkit.vision.common.InputImage
import com.google.mlkit.vision.face.FaceDetection
import com.google.mlkit.vision.face.FaceDetectorOptions
import org.json.JSONArray
import java.io.File
import java.util.concurrent.TimeUnit

/** Finds where the people are in small pictures of the video. It only looks for faces, it does not know who they are. */
object Faces {
    /** One list for every picture: [left, top, width, height] of each face, all from 0 to 1. */
    fun find(folder: File): JSONArray {
        val first = folder.listFiles { f -> f.name.endsWith(".jpg") }?.firstOrNull()
        val look = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        first?.let { BitmapFactory.decodeFile(it.path, look) }
        val least = if (look.outWidth > 1000) 0.03f else 0.06f      // larger looks are made to find a small camera picture
        val finder = FaceDetection.getClient(FaceDetectorOptions.Builder()
            .setPerformanceMode(FaceDetectorOptions.PERFORMANCE_MODE_ACCURATE).setMinFaceSize(least).build())
        try {
            val all = JSONArray()
            for (f in folder.listFiles { f -> f.name.endsWith(".jpg") }.orEmpty().sortedBy { it.name }) {
                val faces = JSONArray()
                BitmapFactory.decodeFile(f.path)?.let { b ->
                    for (x in Tasks.await(finder.process(InputImage.fromBitmap(b, 0)), 20, TimeUnit.SECONDS)) {
                        val r = x.boundingBox
                        faces.put(JSONArray(listOf(r.left / b.width.toDouble(), r.top / b.height.toDouble(),
                            r.width() / b.width.toDouble(), r.height() / b.height.toDouble())))
                    }
                    b.recycle()
                }
                all.put(faces)
            }
            return all
        } finally { finder.close() }
    }

    /** All looks laid over each other, as rows of grey. What moves blurs away, what stands still is left. */
    fun average(folder: File): JSONArray {
        val wide = 320
        val high = 180
        val sum = FloatArray(wide * high)
        val line = IntArray(wide * high)
        var n = 0
        for (f in folder.listFiles { f -> f.name.endsWith(".jpg") }.orEmpty()) {
            val b = BitmapFactory.decodeFile(f.path, BitmapFactory.Options().apply { inSampleSize = 2 }) ?: continue
            val s = Bitmap.createScaledBitmap(b, wide, high, true)
            s.getPixels(line, 0, wide, 0, 0, wide, high)
            for (i in line.indices) {
                val p = line[i]
                sum[i] += 0.299f * (p shr 16 and 255) + 0.587f * (p shr 8 and 255) + 0.114f * (p and 255)
            }
            n++
            if (s !== b) s.recycle()
            b.recycle()
        }
        val rows = JSONArray()
        for (y in 0 until high) rows.put(JSONArray().also { r -> for (x in 0 until wide) r.put((sum[y * wide + x] / maxOf(1, n)).toInt()) })
        return rows
    }
}
