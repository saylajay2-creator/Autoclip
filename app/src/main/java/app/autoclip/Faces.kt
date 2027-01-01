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
        val finder = FaceDetection.getClient(FaceDetectorOptions.Builder()
            .setPerformanceMode(FaceDetectorOptions.PERFORMANCE_MODE_ACCURATE).setMinFaceSize(0.06f).build())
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

    /** Looks closely at every corner of 16 pictures: the face in a streamer's camera picture is very small. */
    fun corners(folder: File): JSONArray {
        val files = folder.listFiles { f -> f.name.endsWith(".jpg") }.orEmpty().sortedBy { it.name }
        val finder = FaceDetection.getClient(FaceDetectorOptions.Builder()
            .setPerformanceMode(FaceDetectorOptions.PERFORMANCE_MODE_ACCURATE).setMinFaceSize(0.05f).build())
        try {
            val all = JSONArray()
            val step = maxOf(1.0, files.size / 16.0)
            for (n in 0 until minOf(16, files.size)) {
                val faces = JSONArray()
                val b = BitmapFactory.decodeFile(files[(n * step).toInt()].path) ?: continue
                val w = b.width / 2
                val h = b.height / 2
                for (x in listOf(0, b.width - w)) for (y in listOf(0, (b.height - h) / 2, b.height - h)) {
                    val part = Bitmap.createScaledBitmap(Bitmap.createBitmap(b, x, y, w, h), w * 2, h * 2, true)
                    for (f in Tasks.await(finder.process(InputImage.fromBitmap(part, 0)), 20, TimeUnit.SECONDS)) {
                        val r = f.boundingBox
                        faces.put(JSONArray(listOf((x + r.left / 2.0) / b.width, (y + r.top / 2.0) / b.height,
                            r.width() / 2.0 / b.width, r.height() / 2.0 / b.height)))
                    }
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
