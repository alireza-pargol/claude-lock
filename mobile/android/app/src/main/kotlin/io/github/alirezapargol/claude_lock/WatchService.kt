package io.github.alirezapargol.claude_lock

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.ConnectivityManager
import android.net.Network
import android.net.Uri
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import org.json.JSONObject
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicInteger

/** Watches the paired computers while the app is closed, and carries out what a notification, the widget or the
 * tile asks for. One open question per computer (/v1/wait): the computer answers when something happens, so
 * the phone can sleep in between. */
class WatchService : Service() {
    private val notes by lazy { getSystemService(NotificationManager::class.java) }
    private val network by lazy { getSystemService(ConnectivityManager::class.java) }
    private val awake by lazy {
        getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "claude-lock:watch").apply {
            setReferenceCounted(false)
        }
    }
    private val jobs = Executors.newSingleThreadExecutor()
    private val running = AtomicInteger()
    private var watchers = listOf<Watcher>()

    override fun onBind(i: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        if (Build.VERSION.SDK_INT >= 26) {
            for ((id, name, level) in listOf(
                Triple("watch", "Watching in the background", NotificationManager.IMPORTANCE_MIN),
                Triple("alerts", "Drops, questions and approvals", NotificationManager.IMPORTANCE_HIGH),
                Triple("news", "Back again, reports, results", NotificationManager.IMPORTANCE_DEFAULT),
            )) notes.createNotificationChannel(NotificationChannel(id, name, level))
        }
        network.registerDefaultNetworkCallback(onNetwork)
    }

    /** Another network: what waits on the old one would wait for nothing. */
    private val onNetwork = object : ConnectivityManager.NetworkCallback() {
        private var now: Network? = null
        private var first = true
        override fun onAvailable(n: Network) {
            if (!first && n != now) watchers.forEach { it.again() }
            now = n
            first = false
        }

        override fun onLost(n: Network) {
            now = null
        }
    }

    override fun onStartCommand(i: Intent?, flags: Int, startId: Int): Int {
        val what = i?.action ?: "watch"
        try {
            foreground(if (what == "connect") "Connecting…" else "Watching")
        } catch (e: Exception) { // Android does not allow it right now; opening the app starts it again
            stopSelf()
            return START_NOT_STICKY
        }
        when (what) {
            "watch" -> watch()
            else -> {
                running.incrementAndGet()
                jobs.execute {
                    try {
                        carryOut(what, i!!)
                    } finally {
                        running.decrementAndGet()
                        endIfIdle()
                    }
                }
            }
        }
        endIfIdle()
        return if (Vault.watching(this)) START_STICKY else START_NOT_STICKY
    }

    /** Also after the list of computers changed. */
    @Synchronized
    private fun watch() {
        watchers.forEach { it.end() }
        watchers = if (!Vault.watching(this)) listOf() else
            Vault.computers(this).mapIndexed { n, c -> Watcher(c, n == 0).apply { start() } }
        if (watchers.isEmpty()) Vault.watch(this, false)
    }

    @Synchronized
    private fun endIfIdle() {
        if (running.get() == 0 && !Vault.watching(this)) stopSelf()
        else if (running.get() == 0) foreground("Watching")
        // started by a button while watching was on but Android had ended the service: take it up again
        if (Vault.watching(this) && watchers.isEmpty()) watch()
    }

    override fun onDestroy() {
        watchers.forEach { it.end() }
        network.unregisterNetworkCallback(onNetwork)
        jobs.shutdown()
        if (awake.isHeld) awake.release()
        super.onDestroy()
    }

    // ---------- what a button asks for ----------
    private fun carryOut(what: String, i: Intent) {
        val c = Vault.computers(this).firstOrNull { it.id == i.getStringExtra("computer") } ?: return
        awake.acquire(130_000)
        try {
            val remote = Remote(c)
            when (what) {
                "connect" -> {
                    val said = remote.act("lock", JSONObject().put("on", true))
                    note("result", c.id, "news", c.name, said)
                }
                "approve", "deny" -> {
                    remote.act("approve", JSONObject().put("id", i.getStringExtra("prompt")).put("yes", what == "approve"))
                    notes.cancel("prompt:${c.id}:${i.getStringExtra("key")}", 2)
                }
            }
        } catch (e: Exception) {
            val why = if (e is Refused) e.message else if (e is java.net.SocketTimeoutException) "It is still working on it" else "${c.name} cannot be reached from here"
            note("result", c.id, "alerts", if (what == "connect") "Could not connect ${c.name}" else "Your answer did not arrive", why ?: "")
        }
        val s = try {
            summary(c, Remote(c).get("/v1/status"))
        } catch (e: Exception) {
            null
        }
        if (s != null && c.id == Vault.computers(this).firstOrNull()?.id) Vault.setState(this, s)
        if (awake.isHeld) awake.release()
    }

    // ---------- watching ----------
    private inner class Watcher(val c: Computer, val first: Boolean) : Thread("watch ${c.name}") {
        private val remote = Remote(c)
        @Suppress("PLATFORM_CLASS_MAPPED_TO_KOTLIN")
        private val pause = Object()

        @Volatile
        private var alive = true

        @Volatile
        private var fails = 0
        private var since = 0.0
        private var asked = mapOf<String, JSONObject>()

        fun end() {
            alive = false
            again()
        }

        fun again() {
            fails = 0
            Thread { remote.cancel() }.start() // it writes to the network: not on the main thread
            synchronized(pause) { pause.notifyAll() }
        }

        private fun rest(ms: Long) = synchronized(pause) { if (alive) pause.wait(ms) }

        override fun run() {
            while (alive) {
                try {
                    awake.acquire(30_000)
                    if (since == 0.0) since = fromNow()
                    val s = remote.get("/v1/status")
                    if (!alive) return
                    s.optJSONArray("addresses")?.strings()?.let { fresh ->
                        c.hosts = (c.hosts.filter { it in fresh } + fresh + c.hosts).distinct().take(8)
                    }
                    fails = 0
                    if (first) Vault.setState(this@WatchService, summary(c, s))
                    prompts(waiting(s))
                    if (since < 0) { // a computer before 1.5.0: no alerts from it, only its state
                        rest(30_000)
                        continue
                    }
                    if (awake.isHeld) awake.release()
                    val w = remote.get("/v1/wait?since=$since&s=120", 150_000)
                    if (!alive) return
                    awake.acquire(30_000)
                    since = w.getDouble("now")
                    w.getJSONArray("alerts").objects().filter { it.optString("kind") != "prompt" }.forEach(::alert)
                } catch (e: Refused) {
                    if (e.code == 401) {
                        note("route", c.id, "alerts", "${c.name} no longer knows this phone", "Open the app to pair it again")
                        if (first) Vault.setState(this@WatchService, unreachable(c, "Pair this phone again"))
                        return
                    }
                    rest(60_000)
                } catch (e: Exception) { // away, asleep, switched off: try again, less and less often
                    if (!alive) return
                    if (++fails == 2 && first) Vault.setState(this@WatchService, unreachable(c, "${c.name} cannot be reached from here"))
                    if (awake.isHeld) awake.release()
                    rest(minOf(5_000L shl minOf(fails, 6), 300_000L))
                }
            }
        }

        /** From now on: what happened before is in the app's activity list. */
        private fun fromNow(): Double = try {
            remote.get("/v1/wait").getDouble("now")
        } catch (e: Refused) {
            if (e.code == 404) -1.0 else throw e
        }

        private fun alert(a: JSONObject) {
            val kind = a.optString("kind")
            // a drop and its end replace each other
            val session = a.optString("session")
            val tag = if (kind in listOf("down", "up", "kill", "failover")) "route" else if (session.isNotEmpty()) "$kind-$session" else kind
            note(tag, c.id, if (a.optBoolean("urgent")) "alerts" else "news", a.optString("title"), a.optString("body"),
                (a.optDouble("t") * 1000).toLong(), session)
        }

        private fun prompts(now: List<JSONObject>) {
            val here = now.associateBy { it.getString("key") }
            for (gone in asked.keys - here.keys) notes.cancel("prompt:${c.id}:$gone", 2)
            for ((key, p) in here) if (key !in asked) {
                val kind = p.optString("kind")
                val title = when (kind) {
                    "question" -> "has a question"
                    "plan" -> "has a plan ready"
                    else -> "is waiting for your approval"
                }
                val b = build("alerts", "${p.optString("label")} $title", p.optString("question"), openApp(this@WatchService, c.id, p.optString("session")))
                // no yes here to something that cannot be seen here completely: a tap opens it
                if (kind == "approval" && !p.optBoolean("long")) for ((what, label) in listOf("deny" to "Deny", "approve" to "Approve")) {
                    val go = pending(this@WatchService, what, c.id, p.getString("id"), key)
                    b.addAction(Notification.Action.Builder(null, label, go).apply {
                        if (Build.VERSION.SDK_INT >= 31) setAuthenticationRequired(true) // not from a locked phone
                    }.build())
                }
                notes.notify("prompt:${c.id}:$key", 2, b.setGroup("prompt:$key").build())
            }
            asked = here
        }
    }

    // ---------- notifications ----------
    // each in a group of its own: Android would otherwise fold them into one, and the buttons out of sight
    private fun build(channel: String, title: String, text: String, open: PendingIntent = openApp(this)): Notification.Builder {
        @Suppress("DEPRECATION")
        val b = if (Build.VERSION.SDK_INT >= 26) Notification.Builder(this, channel) else Notification.Builder(this)
            .setPriority(if (channel == "alerts") Notification.PRIORITY_HIGH else Notification.PRIORITY_DEFAULT)
        return b.setSmallIcon(R.drawable.ic_shield).setColor(0xFFD97757.toInt()).setContentTitle(title).setContentText(text)
            .setStyle(Notification.BigTextStyle().bigText(text)).setContentIntent(open).setAutoCancel(true)
    }

    private fun note(tag: String, computer: String, channel: String, title: String, text: String, at: Long = System.currentTimeMillis(), session: String = "") =
        notes.notify("$tag:$computer", 2, build(channel, title, text, openApp(this, computer, session)).setWhen(at).setShowWhen(true).setGroup(tag).build())

    private fun foreground(text: String) {
        val n = build("watch", text, Vault.computers(this).joinToString(", ") { it.name }).setOngoing(true).setAutoCancel(false).build()
        if (Build.VERSION.SDK_INT >= 34) startForeground(1, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE) else startForeground(1, n)
    }

    companion object {
        private fun intent(c: Context, what: String, computer: String?, prompt: String? = null, key: String? = null) =
            Intent(c, WatchService::class.java).setAction(what).putExtra("computer", computer).putExtra("prompt", prompt).putExtra("key", key)
                // two pending intents that differ only in their extras would be one and the same
                .setData(Uri.Builder().scheme("claudelock").authority(what).appendPath(computer ?: "").appendPath(key ?: "").build())

        fun start(c: Context, what: String, computer: String? = null) {
            val i = intent(c, what, computer)
            try {
                if (Build.VERSION.SDK_INT >= 26) c.startForegroundService(i) else c.startService(i)
            } catch (e: IllegalStateException) {
                // not allowed from the background right now: opening the app starts it
            }
        }

        fun pending(c: Context, what: String, computer: String, prompt: String? = null, key: String? = null): PendingIntent {
            val i = intent(c, what, computer, prompt, key)
            val flags = PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
            return if (Build.VERSION.SDK_INT >= 26) PendingIntent.getForegroundService(c, 0, i, flags) else PendingIntent.getService(c, 0, i, flags)
        }
    }
}
