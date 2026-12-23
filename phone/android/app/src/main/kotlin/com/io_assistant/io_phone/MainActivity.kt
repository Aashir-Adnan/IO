package com.io_assistant.io_phone

import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.core.content.FileProvider
import java.io.File
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

/**
 * Hands `io-pair:` links (the desktop's "Pair now" button) to Dart. The link is
 * only passed on as a string; Dart parses and asks for a confirming tap.
 */
class MainActivity : FlutterActivity() {
    private var channel: MethodChannel? = null
    private var initial: String? = null

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        initial = pairLink(intent)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "io/updater")
            .setMethodCallHandler { call, result -> updater(call.method, call.argument<String>("path"), result) }
        channel = MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "io/pair_link").also { c ->
            c.setMethodCallHandler { call, result ->
                if (call.method == "initialLink") {
                    result.success(initial)
                    initial = null
                } else {
                    result.notImplemented()
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        pairLink(intent)?.let { channel?.invokeMethod("link", it) }
    }

    private fun pairLink(i: Intent?): String? =
        if (i?.action == Intent.ACTION_VIEW && i.data?.scheme == "io-pair") i.dataString else null

    /**
     * The phone's self-update, native half (lib/core/phone_update.dart). Nothing
     * here touches the network: it reports our own version, names the one cache
     * folder the update may live in, and hands a finished, checksum-verified APK
     * to Android's package installer, where the user taps Install. Android only
     * accepts it if it is signed with the same key and has a higher versionCode.
     */
    private fun updater(method: String, path: String?, result: MethodChannel.Result) {
        when (method) {
            "version" -> {
                val p = packageManager.getPackageInfo(packageName, 0)
                val code = if (Build.VERSION.SDK_INT >= 28) p.longVersionCode else @Suppress("DEPRECATION") p.versionCode.toLong()
                result.success(mapOf("name" to (p.versionName ?: ""), "code" to code))
            }
            "updateDir" -> result.success(File(cacheDir, "updates").apply { mkdirs() }.path)
            "canInstall" ->
                result.success(Build.VERSION.SDK_INT < 26 || packageManager.canRequestPackageInstalls())
            "openInstallSettings" -> {
                if (Build.VERSION.SDK_INT >= 26) {
                    startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:$packageName")))
                }
                result.success(null)
            }
            "install" -> {
                val dir = File(cacheDir, "updates").canonicalFile
                val f = path?.let { File(it).canonicalFile }
                if (f == null || f.parentFile != dir || !f.isFile || !f.name.endsWith(".apk")) {
                    result.error("bad_path", "That isn't a downloaded update.", null)
                    return
                }
                val uri = FileProvider.getUriForFile(this, "$packageName.updates", f)
                val i = Intent(Intent.ACTION_VIEW)
                    .setDataAndType(uri, "application/vnd.android.package-archive")
                    .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                try {
                    startActivity(i)
                    result.success(null)
                } catch (e: Exception) {
                    result.error("no_installer", "Android didn't open the installer.", null)
                }
            }
            else -> result.notImplemented()
        }
    }
}
