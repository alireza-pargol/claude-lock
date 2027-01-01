package io.github.alirezapargol.claude_lock

import android.Manifest
import android.annotation.SuppressLint
import android.app.NotificationManager
import android.app.StatusBarManager
import android.appwidget.AppWidgetManager
import android.content.ComponentName
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.drawable.Icon
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.Uri
import android.net.VpnService
import android.os.Build
import android.os.PowerManager
import android.provider.Settings
import io.flutter.embedding.android.FlutterFragmentActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel
import kotlin.concurrent.thread

/** A FragmentActivity: the fingerprint dialog needs one. */
class MainActivity : FlutterFragmentActivity() {
    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        dictation = Dictation(this, flutterEngine.dartExecutor.binaryMessenger)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "claudelock/system").setMethodCallHandler { call, result ->
            when (call.method) {
                // Android's own kill-switch lives here: Always-on VPN + Block connections without VPN
                "openVpnSettings" -> {
                    startActivity(Intent(Settings.ACTION_VPN_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                    result.success(true)
                }
                "vpnApps" -> result.success(vpnApps())
                "hasApp" -> result.success(packageManager.getLaunchIntentForPackage(call.arguments as String) != null)
                "openApp" -> {
                    val open = packageManager.getLaunchIntentForPackage(call.arguments as String)
                    if (open == null) {
                        result.error("gone", "That app cannot be opened", null)
                    } else {
                        startActivity(open.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                        result.success(true)
                    }
                }
                "vpnActive" -> result.success(networks().any { it.hasTransport(NetworkCapabilities.TRANSPORT_VPN) })
                "vpnCarriesAll" -> result.success(vpnCarriesAll())
                "exitNode" -> { // "" is the phone's own internet
                    val node = call.arguments as String
                    thread {
                        val done = Way.switch(applicationContext, node)
                        if (done) Vault.left(applicationContext, "") // done here, in front of the user: nothing to tell later
                        runOnUiThread { result.success(done) }
                    }
                }
                "way" -> result.success(mapOf("vpn" to Way.vpns(this).isNotEmpty(), "tailscale" to Way.on(this), "all" to Way.through(this), "via" to Vault.via(this)))
                "ownVpn" -> {
                    val app = call.arguments as String
                    thread {
                        val r = runCatching { Way.own(this, app) }.getOrDefault("")
                        runOnUiThread { result.success(r) }
                    }
                }
                "hasNetwork" -> result.success(networks().any {
                    !it.hasTransport(NetworkCapabilities.TRANSPORT_VPN) && it.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
                })
                else -> result.notImplemented()
            }
        }
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "claudelock/background").setMethodCallHandler { call, result ->
            when (call.method) {
                "computers" -> {
                    Vault.save(this, call.arguments as String)
                    if (Vault.watching(this)) WatchService.start(this, "watch")
                    else if (Vault.state(this) == null) thread { askOnce(applicationContext) } // a widget that is already there
                    result.success(null)
                }
                "tapped" -> { // which notification opened the app; said once
                    val old = (intent?.flags ?: 0) and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY != 0 // reopened from the recent apps
                    val session = intent?.getStringExtra("session")
                    val computer = if (old) null else intent?.getStringExtra("computer")
                    intent?.removeExtra("session")
                    intent?.removeExtra("computer")
                    result.success(if (computer == null) null else mapOf("computer" to computer, "session" to (session ?: "")))
                }
                "state" -> result.success(background())
                "watch" -> {
                    val on = call.arguments as Boolean
                    if (on && Build.VERSION.SDK_INT >= 33 && !mayNotify()) {
                        asking?.success(background())
                        asking = result
                        requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 71)
                    } else {
                        watch(on)
                        result.success(background())
                    }
                }
                "notifications" -> {
                    startActivity(if (Build.VERSION.SDK_INT >= 26) Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                        .putExtra(Settings.EXTRA_APP_PACKAGE, packageName)
                    else Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName")))
                    result.success(null)
                }
                "battery" -> {
                    @SuppressLint("BatteryLife") // its whole job is to tell you at once
                    val i = Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName"))
                    startActivity(i)
                    result.success(null)
                }
                "widget" -> {
                    if (Build.VERSION.SDK_INT >= 26) {
                        AppWidgetManager.getInstance(this).requestPinAppWidget(ComponentName(this, LockWidget::class.java), null, null)
                    }
                    result.success(null)
                }
                "tile" -> {
                    if (Build.VERSION.SDK_INT >= 33) {
                        getSystemService(StatusBarManager::class.java).requestAddTileService(
                            ComponentName(this, LockTile::class.java), "Claude Lock", Icon.createWithResource(this, R.drawable.ic_shield), mainExecutor) {}
                    }
                    result.success(null)
                }
                else -> result.notImplemented()
            }
        }
    }

    /** The app was open already: the new intent is the one to look at. */
    override fun onNewIntent(i: Intent) {
        super.onNewIntent(i)
        setIntent(i)
    }

    private var asking: MethodChannel.Result? = null
    private var dictation: Dictation? = null

    override fun onDestroy() {
        dictation?.close()
        super.onDestroy()
    }

    override fun onRequestPermissionsResult(code: Int, permissions: Array<String>, results: IntArray) {
        super.onRequestPermissionsResult(code, permissions, results)
        if (code == Dictation.CODE) dictation?.permission(results.firstOrNull() == PackageManager.PERMISSION_GRANTED)
        if (code != 71) return
        if (mayNotify()) watch(true) // refused: nothing could be told, so nothing is watched
        asking?.success(background())
        asking = null
    }

    private fun watch(on: Boolean) {
        Vault.watch(this, on)
        if (on) WatchService.start(this, "watch") else stopService(Intent(this, WatchService::class.java))
    }

    private fun mayNotify() = getSystemService(NotificationManager::class.java).areNotificationsEnabled()

    private fun background(): Map<String, Boolean> = mapOf(
        "watching" to Vault.watching(this),
        "notifications" to mayNotify(),
        "battery" to getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(packageName),
        "widget" to (Build.VERSION.SDK_INT >= 26 && AppWidgetManager.getInstance(this).isRequestPinAppWidgetSupported),
        "tile" to (Build.VERSION.SDK_INT >= 33),
    )

    /** Installed apps with a VPN service and a screen to open (visible to us through <queries>). */
    private fun vpnApps(): List<Map<String, String>> =
        packageManager.queryIntentServices(Intent(VpnService.SERVICE_INTERFACE), 0)
            .map { it.serviceInfo.applicationInfo }
            .distinctBy { it.packageName }
            .filter { it.packageName != packageName && packageManager.getLaunchIntentForPackage(it.packageName) != null }
            .map { mapOf("name" to packageManager.getApplicationLabel(it).toString(), "package" to it.packageName) }
            .sortedBy { it["name"]!!.lowercase() }

    /** Tailscale without an exit node carries only its own network. Null: no VPN is on. */
    private fun vpnCarriesAll(): Boolean? = Way.vpns(this).let { if (it.isEmpty()) null else it.any(Way::carriesAll) }

    @Suppress("DEPRECATION") // allNetworks: the only way to see them all at once, without a callback
    private fun networks(): List<NetworkCapabilities> {
        val cm = getSystemService(ConnectivityManager::class.java)
        return cm.allNetworks.mapNotNull { cm.getNetworkCapabilities(it) }
    }
}
