package com.mohammil.mohammil_app

import android.Manifest
import android.app.AlertDialog
import android.content.ContentValues
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Debug
import android.os.Environment
import android.os.Handler
import android.os.Looper
import android.provider.MediaStore
import android.view.WindowManager
import android.webkit.MimeTypeMap
import com.yausername.ffmpeg.FFmpeg
import com.yausername.youtubedl_android.YoutubeDL
import com.yausername.youtubedl_android.YoutubeDLRequest
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import java.io.File
import java.security.MessageDigest
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicInteger

class MainActivity : FlutterActivity() {
    private var channel: MethodChannel? = null
    private var initialShare: String? = null
    private val ui = Handler(Looper.getMainLooper())
    private val pool: ExecutorService = Executors.newFixedThreadPool(4)
    private val cancelled = ConcurrentHashMap.newKeySet<String>()
    private val running = AtomicInteger(0)
    @Volatile private var ready = false

    private val signatureOk: Boolean by lazy { verifySignature() }

    override fun onCreate(savedInstanceState: Bundle?) {
        window.setFlags(WindowManager.LayoutParams.FLAG_SECURE, WindowManager.LayoutParams.FLAG_SECURE)
        super.onCreate(savedInstanceState)
        checkDeviceSafety()
    }

    private fun checkDeviceSafety() {
        val reasons = mutableListOf<String>()
        if (isDeviceRooted()) reasons.add("الجهاز يبدو مفعّلاً عليه صلاحيات Root")
        if (Debug.isDebuggerConnected() || Debug.waitingForDebugger()) {
            reasons.add("يوجد أداة تحليل/تصحيح متصلة بالتطبيق الآن")
        }
        if (reasons.isNotEmpty()) {
            ui.post {
                try {
                    AlertDialog.Builder(this)
                        .setTitle("تنبيه أمني")
                        .setMessage("لاحظنا:\n• " + reasons.joinToString("\n• ") +
                            "\n\nهذا لا يمنع استخدام التطبيق لكنه يضعف حمايته.")
                        .setPositiveButton("فهمت", null)
                        .show()
                } catch (_: Throwable) {
                }
            }
        }
    }

    private fun isDeviceRooted(): Boolean {
        val paths = arrayOf(
            "/system/app/Superuser.apk", "/sbin/su", "/system/bin/su", "/system/xbin/su",
            "/data/local/xbin/su", "/data/local/bin/su", "/system/sd/xbin/su",
            "/system/bin/failsafe/su", "/data/local/su", "/su/bin/su",
            "/data/adb/magisk", "/sbin/.magisk"
        )
        if (paths.any { File(it).exists() }) return true
        val tags = Build.TAGS
        if (tags != null && tags.contains("test-keys")) return true
        return try {
            Runtime.getRuntime().exec(arrayOf("which", "su")).inputStream.bufferedReader().readLine() != null
        } catch (_: Throwable) {
            false
        }
    }

    private fun verifySignature(): Boolean {
        val expected = "SIG_SHA256_PLACEHOLDER"
        if (expected.isEmpty() || expected.contains("PLACEHOLDER")) return true
        return try {
            val pm = packageManager
            val sigBytes: ByteArray = if (Build.VERSION.SDK_INT >= 28) {
                val info = pm.getPackageInfo(packageName, PackageManager.GET_SIGNING_CERTIFICATES)
                info.signingInfo?.apkContentsSigners?.firstOrNull()?.toByteArray() ?: return false
            } else {
                @Suppress("DEPRECATION")
                val info = pm.getPackageInfo(packageName, PackageManager.GET_SIGNATURES)
                @Suppress("DEPRECATION")
                info.signatures?.firstOrNull()?.toByteArray() ?: return false
            }
            val digest = MessageDigest.getInstance("SHA-256").digest(sigBytes)
            val hex = digest.joinToString("") { "%02x".format(it) }
            hex == expected
        } catch (_: Throwable) {
            true
        }
    }

    private fun describe(t: Throwable): String {
        val sb = StringBuilder()
        var c: Throwable? = t
        var n = 0
        while (c != null && n < 4) {
            sb.append(c.javaClass.simpleName).append(": ").append(c.message ?: "")
            val st = c.stackTrace.firstOrNull()
            if (st != null) {
                sb.append(" @").append(st.className.substringAfterLast('.')).append(".")
                    .append(st.methodName).append(":").append(st.lineNumber)
            }
            sb.append(" || ")
            c = c.cause
            n++
        }
        return sb.toString()
    }

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        initialShare = extractShare(intent)
        val ch = MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "mohammil/native")
        channel = ch
        ch.setMethodCallHandler { call, result ->
            if (!signatureOk && (call.method == "analyze" || call.method == "download")) {
                result.error("tamper", "هذه نسخة غير أصلية من التطبيق، حمّل النسخة الرسمية من المصدر", null)
                return@setMethodCallHandler
            }
            when (call.method) {
                "getInitial" -> {
                    result.success(initialShare)
                    initialShare = null
                }
                "analyze" -> analyze(
                    call.argument<String>("url") ?: "",
                    call.argument<Boolean>("playlist") ?: false,
                    result
                )
                "download" -> download(call, result)
                "cancel" -> {
                    val id = call.argument<String>("id") ?: ""
                    cancelled.add(id)
                    try {
                        YoutubeDL.getInstance().destroyProcessById(id)
                    } catch (_: Throwable) {
                    }
                    result.success(true)
                }
                "open" -> {
                    openFile(call.argument<String>("uri") ?: "", call.argument<String>("mime") ?: "*/*")
                    result.success(true)
                }
                else -> result.notImplemented()
            }
        }
        if (Build.VERSION.SDK_INT >= 33) {
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 1)
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        extractShare(intent)?.let { channel?.invokeMethod("onShare", it) }
    }

    private fun extractShare(i: Intent?): String? {
        if (i?.action == Intent.ACTION_SEND && i.type?.startsWith("text/") == true) {
            return i.getStringExtra(Intent.EXTRA_TEXT)
        }
        return null
    }

    @Synchronized
    private fun ensureReady() {
        if (ready) return
        YoutubeDL.getInstance().init(applicationContext)
        FFmpeg.getInstance().init(applicationContext)
        try { YoutubeDL.getInstance().updateYoutubeDL(applicationContext, YoutubeDL.UpdateChannel.NIGHTLY) } catch (_: Throwable) {}
        ready = true
    }

    private fun emit(method: String, args: Map<String, Any?>) {
        ui.post { channel?.invokeMethod(method, args) }
    }

    private fun analyze(url: String, playlist: Boolean, result: MethodChannel.Result) {
        pool.execute {
            try {
                ensureReady()
                val req = YoutubeDLRequest(url)
                req.addOption("--dump-single-json")
                if (playlist) {
                    req.addOption("--flat-playlist")
                    req.addOption("--playlist-end", "100")
                } else {
                    req.addOption("--no-playlist")
                }
                req.addOption("--no-warnings")
                val out = YoutubeDL.getInstance().execute(req).out
                ui.post { result.success(out) }
            } catch (t: Throwable) {
                val d = describe(t)
                ui.post { result.error("analyze", d, null) }
            }
        }
    }

    private fun download(call: MethodCall, result: MethodChannel.Result) {
        val id = call.argument<String>("id")
        val url = call.argument<String>("url")
        if (id == null || url == null) {
            result.error("arg", "missing id or url", null)
            return
        }
        val args = call.argument<List<List<String>>>("args") ?: emptyList()
        result.success(true)
        cancelled.remove(id)
        if (running.getAndIncrement() == 0) startSvc()
        pool.execute {
            try {
                ensureReady()
                if (cancelled.contains(id)) throw IllegalStateException("cancelled")
                val dir = File(filesDir, "dl/$id")
                dir.mkdirs()
                val req = YoutubeDLRequest(url)
                for (a in args) {
                    if (a.size == 1) req.addOption(a[0]) else if (a.size >= 2) req.addOption(a[0], a[1])
                }
                req.addOption("-o", dir.absolutePath + "/%(title).80s [%(id)s].%(ext)s")
                YoutubeDL.getInstance().execute(req, id) { progress: Float, eta: Long, _: String ->
                    emit("progress", mapOf("id" to id, "progress" to progress.toDouble(), "eta" to eta))
                }
                val file = dir.listFiles()
                    ?.filter { it.isFile && !it.name.endsWith(".part") && !it.name.endsWith(".ytdl") }
                    ?.maxByOrNull { it.length() }
                    ?: throw IllegalStateException("No output file was produced")
                val size = file.length()
                val name = file.name
                val published = publish(file)
                dir.deleteRecursively()
                emit("done", mapOf("id" to id, "uri" to published.first, "mime" to published.second,
                    "name" to name, "size" to size))
            } catch (t: Throwable) {
                if (cancelled.contains(id)) {
                    File(filesDir, "dl/$id").deleteRecursively()
                    emit("cancelled", mapOf("id" to id))
                } else {
                    emit("failed", mapOf("id" to id, "error" to describe(t)))
                }
            } finally {
                cancelled.remove(id)
                if (running.decrementAndGet() == 0) stopSvc()
            }
        }
    }

    private fun publish(file: File): Pair<String, String> {
        val ext = file.extension.lowercase()
        val mime = MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext) ?: when (ext) {
            "mkv" -> "video/x-matroska"
            "m4a" -> "audio/mp4"
            "opus" -> "audio/ogg"
            else -> "application/octet-stream"
        }
        if (Build.VERSION.SDK_INT >= 29) {
            val values = ContentValues().apply {
                put(MediaStore.Downloads.DISPLAY_NAME, file.name)
                put(MediaStore.Downloads.MIME_TYPE, mime)
                put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/Mohammil")
                put(MediaStore.Downloads.IS_PENDING, 1)
            }
            val uri = contentResolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)
                ?: throw IllegalStateException("Could not create file in Downloads")
            contentResolver.openOutputStream(uri)!!.use { out ->
                file.inputStream().use { it.copyTo(out) }
            }
            values.clear()
            values.put(MediaStore.Downloads.IS_PENDING, 0)
            contentResolver.update(uri, values, null, null)
            return Pair(uri.toString(), mime)
        }
        val dest = File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS), "Mohammil")
        dest.mkdirs()
        val target = File(dest, file.name)
        file.copyTo(target, overwrite = true)
        return Pair(Uri.fromFile(target).toString(), mime)
    }

    private fun openFile(uri: String, mime: String) {
        val i = Intent(Intent.ACTION_VIEW)
            .setDataAndType(Uri.parse(uri), mime)
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        try {
            startActivity(i)
        } catch (_: Throwable) {
        }
    }

    private fun startSvc() {
        val i = Intent(this, DownloadService::class.java)
        if (Build.VERSION.SDK_INT >= 26) startForegroundService(i) else startService(i)
    }

    private fun stopSvc() {
        ui.post { stopService(Intent(this, DownloadService::class.java)) }
    }
}
