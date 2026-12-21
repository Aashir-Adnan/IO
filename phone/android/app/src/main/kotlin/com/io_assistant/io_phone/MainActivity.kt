package com.io_assistant.io_phone

import android.content.Intent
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
}
