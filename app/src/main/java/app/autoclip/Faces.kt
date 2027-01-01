package app.autoclip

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
}
