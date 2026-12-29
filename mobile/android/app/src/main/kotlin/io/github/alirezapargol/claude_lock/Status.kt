package io.github.alirezapargol.claude_lock

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.BroadcastReceiver
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.service.quicksettings.Tile
import android.service.quicksettings.TileService
import android.text.format.DateFormat
import android.view.View
import android.widget.RemoteViews
import org.json.JSONObject
import java.util.Date
import kotlin.concurrent.thread

private val COLORS = mapOf("ok" to 0xFF2EC27E, "bad" to 0xFFE01B24, "warn" to 0xFFE5A50A, "busy" to 0xFF3584E4)

fun levelColor(level: String): Int = (COLORS[level] ?: 0xFF77767B).toInt()

/** A computer's status, cut down to what fits in a widget. */
fun summary(computer: Computer, s: JSONObject): JSONObject {
    val h = s.optJSONObject("health") ?: JSONObject()
    val profile = s.optJSONObject("profile")
    return JSONObject()
        .put("id", computer.id).put("name", computer.name).put("at", System.currentTimeMillis())
        .put("level", h.optString("level", "off")).put("title", h.optString("title", "…"))
        .put("detail", h.optString("detail").ifEmpty { profile?.let { "Claude goes through ${it.optString("name")}" } ?: "" })
        // without a profile the button would have to ask which one: that needs the app
        .put("connect", if (profile == null) "" else s.optString("connect"))
}

fun unreachable(computer: Computer, why: String): JSONObject = JSONObject()
    .put("id", computer.id).put("name", computer.name).put("at", System.currentTimeMillis())
    .put("level", "off").put("title", "Not connected").put("detail", why).put("connect", "")

/** Asks once, for a widget or a tile that nobody keeps up to date. Not on the main thread. */
fun askOnce(c: Context) {
    val first = Vault.computers(c).firstOrNull() ?: return
    Vault.setState(c, try {
        summary(first, Remote(first).get("/v1/status", 8_000))
    } catch (e: Refused) {
        unreachable(first, e.message ?: "")
    } catch (e: Exception) {
        unreachable(first, "${first.name} cannot be reached from here")
    })
}

fun openApp(c: Context): PendingIntent = PendingIntent.getActivity(c, 0,
    Intent(c, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK), PendingIntent.FLAG_IMMUTABLE)

class LockWidget : AppWidgetProvider() {
    override fun onUpdate(c: Context, m: AppWidgetManager, ids: IntArray) {
        draw(c, Vault.state(c))
        if (Vault.watching(c)) return
        val done = goAsync()
        thread {
            try {
                askOnce(c)
            } finally {
                done.finish()
            }
        }
    }

    companion object {
        fun draw(c: Context, s: JSONObject?) {
            val m = AppWidgetManager.getInstance(c) ?: return
            val me = ComponentName(c, LockWidget::class.java)
            if (m.getAppWidgetIds(me).isEmpty()) return
            val v = RemoteViews(c.packageName, R.layout.lock_widget)
            v.setOnClickPendingIntent(R.id.widget, openApp(c))
            v.setInt(R.id.shield, "setColorFilter", levelColor(s?.optString("level") ?: "off"))
            v.setTextViewText(R.id.title, s?.optString("title") ?: "Claude Lock")
            v.setTextViewText(R.id.detail, s?.optString("detail") ?: "Open the app to pair with a computer")
            v.setTextViewText(R.id.at, s?.let { "${it.optString("name")} · ${DateFormat.getTimeFormat(c).format(Date(it.optLong("at")))}" } ?: "")
            val connect = s?.optString("connect") ?: ""
            v.setViewVisibility(R.id.connect, if (connect.isEmpty()) View.GONE else View.VISIBLE)
            v.setTextViewText(R.id.connect, connect)
            if (connect.isNotEmpty()) v.setOnClickPendingIntent(R.id.connect, WatchService.pending(c, "connect", s!!.optString("id")))
            m.updateAppWidget(me, v)
        }
    }
}

class LockTile : TileService() {
    override fun onStartListening() {
        live = this
        show()
        if (!Vault.watching(this)) thread { askOnce(applicationContext) }
    }

    override fun onStopListening() {
        live = null
    }

    private fun show() {
        val t = qsTile ?: return
        val s = Vault.state(this)
        t.label = "Claude Lock"
        t.state = if (s?.optString("level") == "ok") Tile.STATE_ACTIVE else Tile.STATE_INACTIVE
        val words = s?.optString("connect").orEmpty().ifEmpty { s?.optString("title") ?: "Not paired" }
        if (Build.VERSION.SDK_INT >= 29) t.subtitle = words else t.label = "Claude Lock: $words"
        t.updateTile()
    }

    override fun onClick() {
        val s = Vault.state(this)
        if (!s?.optString("connect").isNullOrEmpty()) {
            WatchService.start(this, "connect", s.optString("id"))
            qsTile?.apply { if (Build.VERSION.SDK_INT >= 29) subtitle = "Connecting…" }?.updateTile()
        } else if (Build.VERSION.SDK_INT >= 34) {
            startActivityAndCollapse(openApp(this))
        } else {
            @Suppress("DEPRECATION", "StartActivityAndCollapseDeprecated")
            startActivityAndCollapse(Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        }
    }

    companion object {
        @Volatile
        private var live: LockTile? = null // while the quick settings are open

        fun refresh(c: Context) {
            live?.let { t ->
                Handler(Looper.getMainLooper()).post { if (live === t) t.show() }
                return
            }
            runCatching { requestListeningState(c, ComponentName(c, LockTile::class.java)) } // Android then starts us
        }
    }
}

/** After a restart of the phone, or an update of the app. */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(c: Context, i: Intent) {
        if (i.action in listOf(Intent.ACTION_BOOT_COMPLETED, Intent.ACTION_MY_PACKAGE_REPLACED) && Vault.watching(c)) {
            WatchService.start(c, "watch")
        }
    }
}
