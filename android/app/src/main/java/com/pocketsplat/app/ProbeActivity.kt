package com.pocketsplat.app

import android.app.Activity
import android.os.Build
import android.os.Bundle
import android.util.Log
import android.view.WindowManager
import android.widget.TextView
import java.io.File
import java.io.FileOutputStream
import org.json.JSONObject

/**
 * Cross-vendor conformance probe (Phase 12): runs [SplatEngine.nativeRunProbe] once and finishes.
 *
 * Started three ways, all without the viewer:
 * - Firebase Test Lab's Game Loop (action com.google.intent.action.TEST_LOOP): the report goes to
 *   the result file the lab passes as the intent's data.
 * - `adb shell am start -n com.pocketsplat.app/.ProbeActivity` (any phone with adb, e.g. Samsung
 *   Remote Test Lab).
 * - Either way, the report and the PNGs land in the app's external files dir under probe/
 *   (/sdcard/Android/data/com.pocketsplat.app/files/probe, pullable by adb and Test Lab), and the
 *   report is logged in chunks ("conformance-json i/n: ...", tag PocketSplat).
 *
 * The real scene is the bundled sample (assets/samples/hornedlizard.spz, MIT).
 */
class ProbeActivity : Activity() {
    private lateinit var status: TextView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        status = TextView(this).apply {
            text = "PocketSplat conformance probe running..."
            setPadding(48, 96, 48, 48)
            textSize = 16f
        }
        setContentView(status)
        // A screen that times out sends the probe to the background, where Android's app freezer
        // stops it (seen on a lab phone, 2026-12-03): keep the display on while this screen shows.
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        if (savedInstanceState != null) return  // a configuration change: the first run continues
        Thread({ run() }, "conformance-probe").start()
    }

    private fun run() {
        val outDir = File(getExternalFilesDir(null) ?: filesDir, "probe").apply {
            mkdirs()
            listFiles()?.forEach { it.delete() }
        }
        val scene = stageScene()
        val version = try {
            packageManager.getPackageInfo(packageName, 0).versionName ?: "?"
        } catch (e: Exception) {
            "?"
        }
        val host = "android ${Build.VERSION.RELEASE} (API ${Build.VERSION.SDK_INT}) / " +
            "${Build.MANUFACTURER} ${Build.MODEL} / soc ${socName()} / hw ${Build.HARDWARE} / app $version"
        Log.i(kTag, "conformance: start ($host)")
        val json = SplatEngine.nativeRunProbe(scene?.absolutePath ?: "", outDir.absolutePath, host)
        File(outDir, "report.json").writeText(json)
        logChunks(json)
        writeGameLoopResult(json)
        val passed = try {
            JSONObject(json).optBoolean("all_passed", false)
        } catch (e: Exception) {
            false
        }
        Log.i(kTag, "conformance: done, all_passed=$passed, files in ${outDir.absolutePath}")
        runOnUiThread {
            status.text = (if (passed) "ALL PASS" else "FAILURES") + "\n\nreport: " + outDir.absolutePath
            // The Game Loop ends when the activity closes; started by hand, the verdict stays up.
            if (intent?.action == kGameLoopAction) status.postDelayed({ finish() }, 1500)
        }
    }

    /** Copies the bundled sample scene to the cache (null when this build has none). */
    private fun stageScene(): File? {
        val copy = File(cacheDir, "probe-scene.spz")
        return try {
            assets.open(kSampleAsset).use { input -> copy.outputStream().use { input.copyTo(it) } }
            copy
        } catch (e: Exception) {
            Log.w(kTag, "conformance: no sample scene in this build: ${e.message}")
            null
        }
    }

    /** Game Loop: the lab passes a result file as the intent data; the report goes there. */
    private fun writeGameLoopResult(json: String) {
        if (intent?.action != kGameLoopAction) return
        val uri = intent?.data ?: return
        try {
            contentResolver.openAssetFileDescriptor(uri, "w")?.use { descriptor ->
                FileOutputStream(descriptor.fileDescriptor).use { it.write(json.toByteArray()) }
            }
        } catch (e: Exception) {
            Log.e(kTag, "conformance: cannot write the Game Loop result: ${e.message}")
        }
    }

    private fun logChunks(json: String) {
        val chunks = json.chunked(3000)
        chunks.forEachIndexed { i, chunk -> Log.i(kTag, "conformance-json ${i + 1}/${chunks.size}: $chunk") }
    }

    private fun socName(): String =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) "${Build.SOC_MANUFACTURER} ${Build.SOC_MODEL}" else "?"

    private companion object {
        const val kTag = "PocketSplat"
        const val kGameLoopAction = "com.google.intent.action.TEST_LOOP"
        const val kSampleAsset = "samples/hornedlizard.spz"
    }
}
