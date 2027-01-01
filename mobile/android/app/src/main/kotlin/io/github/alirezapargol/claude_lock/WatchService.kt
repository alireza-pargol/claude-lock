package io.github.alirezapargol.claude_lock

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.ServiceInfo
import android.net.ConnectivityManager
import android.net.LinkProperties
import android.net.Network
import android.net.NetworkCapabilities
import android.net.Uri
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import org.json.JSONObject
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledFuture
import java.util.concurrent.TimeUnit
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
        registerReceiver(onScreen, IntentFilter(Intent.ACTION_SCREEN_ON).apply { addAction(Intent.ACTION_SCREEN_OFF) })
    }

    /** Another network: what waits on the old one would wait for nothing. */
    private val onNetwork = object : ConnectivityManager.NetworkCallback() {
        private var now: Network? = null
        private var first = true
        private var works = false
        private var all = false

        /** Android itself noticed that nothing answers there any more. */
        override fun onCapabilitiesChanged(n: Network, c: NetworkCapabilities) {
            val now = c.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)
            if (now != works) lifeline.soon()
            works = now
        }

        /** The exit node was chosen or left, in Tailscale or here. */
        override fun onLinkPropertiesChanged(n: Network, l: LinkProperties) {
            val now = Way.carriesAll(l)
            if (now != all) lifeline.soon()
            all = now
        }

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
        lifeline.soon()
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
        unregisterReceiver(onScreen)
        lifeline.end()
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
                "own" -> ownWay(c)
                "back" -> backThrough(c)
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

    // ---------- the phone's own way out ----------
    private val onScreen = object : BroadcastReceiver() {
        override fun onReceive(c: Context, i: Intent) = if (i.action == Intent.ACTION_SCREEN_ON) lifeline.soon() else Unit
    }
    private val lifeline = Lifeline()

    /** Says so when the phone goes out through a computer that is gone. It looks when something hints at it (the watch
     * breaks off, Android doubts the network, the screen goes on) and now and then while the screen is on. */
    private inner class Lifeline {
        private val pool = Executors.newSingleThreadScheduledExecutor()
        private var next: ScheduledFuture<*>? = null
        private var bad = 0

        @Volatile
        private var told = false

        @Volatile
        private var turn = 0 // how often the user chose another way

        fun end() = pool.shutdownNow()

        private fun looking() = getSystemService(PowerManager::class.java).isInteractive

        @Synchronized
        fun soon(ms: Long = 0) {
            if (pool.isShutdown) return
            next?.cancel(false)
            next = pool.schedule({ runCatching(::look) }, ms, TimeUnit.MILLISECONDS)
        }

        /** The user went another way: what is on the screen now is the answer to that. */
        fun answered() {
            turn++
            told = false
            bad = 0
        }

        private fun look() {
            if (!Vault.watching(this@WatchService)) return
            val then = turn
            val found = Way.look(this@WatchService)
            if (then != turn) return soon() // that was about the way before
            when (found) {
                Way.Look.GONE -> {
                    if (++bad >= 2 && !told) {
                        told = true
                        tellGone()
                    }
                    soon(if (bad == 1) sure else if (looking()) 5_000 else minOf(10_000L * bad, 120_000L))
                }
                Way.Look.OFFLINE -> {
                    bad = 0
                    soon(30_000)
                }
                Way.Look.OWN -> settled(false)
                Way.Look.FINE -> settled(true)
            }
        }

        private fun settled(through: Boolean) {
            bad = 0
            if (told || through) notes.cancel("way:phone", 2)
            if (told) watchers.forEach { it.again() }
            told = false
            if (through) {
                Vault.left(this@WatchService, "")
                if (looking()) soon(15_000)
            }
        }

        private fun tellGone() {
            val c = exit() ?: return
            val there = c.hosts.any { h -> runCatching { java.net.Socket().use { it.connect(java.net.InetSocketAddress(h, c.port), 3_000) } }.isSuccess }
            val title = if (there) "No internet through ${c.name}" else "No internet: ${c.name} is gone"
            val why = if (there) "${c.name} answers, but its own route does not get anywhere." else "This phone goes out through ${c.name}, and that does not answer."
            way("alerts", title, "$why With your own internet, Claude on this phone is no longer behind ${c.name}'s route.", c,
                "own" to "Use my own internet")
        }
    }

    /** The computer this phone goes out through. */
    private fun exit(): Computer? = Vault.computers(this).let { l ->
        val via = Vault.via(this)
        l.firstOrNull { via.isNotEmpty() && Vault.node(this, it.id) == via } ?: l.firstOrNull { Vault.node(this, it.id).isNotEmpty() } ?: l.firstOrNull()
    }

    /** With several computers a title says which one it is about. */
    private fun of(c: Computer, title: String) = if (Vault.computers(this).size > 1) "${c.name}: $title" else title

    /** One notification about the way out, always the latest. */
    private fun way(channel: String, title: String, text: String, c: Computer, button: Pair<String, String>?) {
        // some phones hide the buttons of a folded notification: a tap opens the screen that has them too
        val b = build(channel, title, text, openApp(this, c.id, THIS_PHONE))
        if (button != null) b.addAction(Notification.Action.Builder(null, button.second, pending(this, button.first, c.id)).apply {
            if (Build.VERSION.SDK_INT >= 31) setAuthenticationRequired(true) // not from a locked phone
        }.build())
        packageManager.getLaunchIntentForPackage(Way.TAILSCALE)?.let {
            val open = PendingIntent.getActivity(this, 0, it, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
            b.addAction(Notification.Action.Builder(null, "Open Tailscale", open).build())
        }
        notes.notify("way:phone", 2, b.setShowWhen(true).setGroup("way").build())
    }

    private fun ownWay(c: Computer) {
        if (!Way.switch(this, "")) {
            return way("alerts", "Tailscale did not switch", "Open Tailscale and choose Exit node → None, or switch on your own VPN app.", c, null)
        }
        Vault.left(this, c.id)
        lifeline.answered()
        way("news", "Online without ${c.name}", "Claude on this phone no longer goes out through it: use your own VPN app for Claude until ${c.name} is back.",
            c, "back" to "Go through ${c.name}")
    }

    private fun backThrough(c: Computer) {
        val node = Vault.node(this, c.id)
        if (node.isEmpty() || !Way.switch(this, node)) {
            return way("alerts", "Tailscale did not switch", "Open Tailscale and choose Exit node → ${node.ifEmpty { c.name }}.", c, null)
        }
        Vault.left(this, "")
        lifeline.answered()
        way("news", "Through ${c.name} again", "This phone uses its route.", c, null)
        // Tailscale needs a moment; if nothing answers there, this one is replaced by the alert
        lifeline.soon(8_000)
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
                    if (!knowsExit) learnExit()
                    if (Vault.left(this@WatchService) == c.id && s.optJSONObject("health")?.optString("level") == "ok") {
                        Vault.left(this@WatchService, "")
                        way("alerts", "${c.name} is back", "Its route works again. This phone still uses its own.", c, "back" to "Go through ${c.name}")
                    }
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
                    lifeline.soon()
                    if (++fails == 2 && first) Vault.setState(this@WatchService, unreachable(c, "${c.name} cannot be reached from here"))
                    if (awake.isHeld) awake.release()
                    rest(minOf(5_000L shl minOf(fails, 6), 300_000L))
                }
            }
        }

        private var knowsExit = false

        /** Whether the phone can go out through this computer, and what Tailscale calls it. */
        private fun learnExit() = try {
            val t = remote.get("/v1/tailscale")
            Vault.node(this@WatchService, c.id, if (t.optBoolean("exit") && t.optBoolean("offered")) t.optString("name") else "")
            knowsExit = true
        } catch (e: Refused) { // a computer before 1.7.0
            knowsExit = true
        } catch (e: java.io.IOException) {
            // the next round asks again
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
            var text = a.optString("body")
            if (kind == "down" && Way.through(this@WatchService) && exit()?.id == c.id) {
                lifeline.soon()
                text += "\n\nThis phone goes out through ${c.name}: Claude stays blocked here too, and other sites get only what ${c.name}'s own internet lets through."
            }
            note(tag, c.id, if (a.optBoolean("urgent")) "alerts" else "news", of(c, a.optString("title")), text.trim(),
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
                val b = build("alerts", of(c, "${p.optString("label")} $title"), p.optString("question"), openApp(this@WatchService, c.id, p.optString("session")))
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
        internal var sure = 2_000L // until the second look, before anything is said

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
