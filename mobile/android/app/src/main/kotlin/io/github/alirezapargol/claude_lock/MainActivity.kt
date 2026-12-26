package io.github.alirezapargol.claude_lock

import android.content.Intent
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.provider.Settings
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

class MainActivity : FlutterActivity() {
    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "claudelock/system").setMethodCallHandler { call, result ->
            when (call.method) {
                // Android's own kill-switch lives here: Always-on VPN + Block connections without VPN
                "openVpnSettings" -> {
                    startActivity(Intent(Settings.ACTION_VPN_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                    result.success(true)
                }
                "vpnActive" -> result.success(networks().any { it.hasTransport(NetworkCapabilities.TRANSPORT_VPN) })
                "hasNetwork" -> result.success(networks().any {
                    !it.hasTransport(NetworkCapabilities.TRANSPORT_VPN) && it.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
                })
                else -> result.notImplemented()
            }
        }
    }

    @Suppress("DEPRECATION") // allNetworks: the only way to see them all at once, without a callback
    private fun networks(): List<NetworkCapabilities> {
        val cm = getSystemService(ConnectivityManager::class.java)
        return cm.allNetworks.mapNotNull { cm.getNetworkCapabilities(it) }
    }
}
