package io.github.alirezapargol.claude_lock

import android.content.Context
import android.content.Intent
import android.net.ConnectivityManager
import android.net.LinkProperties
import android.net.Network
import android.net.NetworkCapabilities
import android.os.PowerManager
import java.net.InetSocketAddress
import java.net.Socket
import java.util.concurrent.Callable
import java.util.concurrent.ExecutorCompletionService
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/** This phone's way out while Tailscale takes everything to an exit node, the paired computer. When that one is gone
 * Tailscale lets nothing out, so the phone has no internet, whatever its own Wi-Fi or mobile network can do. */
object Way {
    const val TAILSCALE = "com.tailscale.ipn"

    enum class Look {
        OWN,       // not through an exit node: none of our business
        FINE,
        GONE,      // nothing answers through it, and the phone's own network works
        OFFLINE,   // the phone itself has no internet: the exit node is not to blame
    }

    internal var look: (Context) -> Look = ::lookNow // tests have no networks
    internal var choose: (Context, String, Boolean) -> Unit = ::tellTailscale
    internal var on: (Context) -> Boolean = { c -> tailscale(c) != null }
    internal var connect: (Context) -> Unit = ::startTailscale
    internal var through: (Context) -> Boolean = { c -> tailscale(c)?.let(::carriesAll) == true }

    private fun cm(c: Context) = c.getSystemService(ConnectivityManager::class.java)

    @Suppress("DEPRECATION") // allNetworks: the only way to see them all at once, without a callback
    fun vpns(c: Context): List<LinkProperties> = cm(c).allNetworks
        .filter { cm(c).getNetworkCapabilities(it)?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) == true }
        .mapNotNull { cm(c).getLinkProperties(it) }

    fun carriesAll(l: LinkProperties) = l.routes.any { it.isDefaultRoute }

    /** Any VPN app may be on: Tailscale is the one with an address in 100.64.0.0/10. */
    private fun tailscale(c: Context) = vpns(c).firstOrNull { l -> l.linkAddresses.any { isTailscale(it.address.address) } }

    internal fun isTailscale(a: ByteArray) = a.size == 4 && a[0].toInt() == 100 && (a[1].toInt() and 0xC0) == 64

    /** "Allow LAN access" in Tailscale: private networks then have a route of their own. */
    fun lan(c: Context): Boolean? = tailscale(c)?.routes?.any { r -> !r.isDefaultRoute && r.destination.address.isSiteLocalAddress }

    private fun lookNow(c: Context): Look {
        if (!through(c)) return Look.OWN
        val fine = answers(null)
        if (!through(c)) return Look.OWN // changed meanwhile: the answer came another way
        if (fine) return Look.FINE
        @Suppress("DEPRECATION")
        val own = cm(c).allNetworks.filter {
            val n = cm(c).getNetworkCapabilities(it)
            n != null && !n.hasTransport(NetworkCapabilities.TRANSPORT_VPN) && n.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
        }
        // asleep, Android keeps every app off the network: that says nothing about the computer
        if (c.getSystemService(PowerManager::class.java).isDeviceIdleMode) return Look.OFFLINE
        val works = own.any {
            if (mayUse(it)) answers(it)
            // the VPN app does not let us try: then what Android found out about that network has to do
            else cm(c).getNetworkCapabilities(it)?.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED) == true
        }
        return if (works) Look.GONE else Look.OFFLINE
    }

    private fun mayUse(n: Network) = runCatching { Socket().use(n::bindSocket) }.isSuccess

    /** By address and by name; one answer is enough. A connection alone proves nothing: Throne takes it before it
     * knows whether it gets anywhere. */
    internal var places = listOf("1.1.1.1" to 80, "1.0.0.1" to 80, "connectivitycheck.gstatic.com" to 80, "www.msftconnecttest.com" to 80)

    internal fun answers(own: Network?, wait: Int = 4_000): Boolean {
        val pool = Executors.newFixedThreadPool(places.size)
        try {
            val done = ExecutorCompletionService<Boolean>(pool)
            for ((host, port) in places) done.submit(Callable {
                runCatching {
                    (own?.socketFactory?.createSocket() ?: Socket()).use { s ->
                        val at = if (own != null) own.getByName(host) else java.net.InetAddress.getByName(host)
                        s.soTimeout = wait
                        s.connect(InetSocketAddress(at, port), wait)
                        s.getOutputStream().write("HEAD / HTTP/1.1\r\nHost: $host\r\nConnection: close\r\n\r\n".toByteArray())
                        s.getInputStream().read() >= 0
                    }
                }.getOrDefault(false)
            })
            val end = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(wait + 1_000L)
            repeat(places.size) {
                val f = done.poll(end - System.nanoTime(), TimeUnit.NANOSECONDS) ?: return false
                if (f.get()) return true
            }
            return false
        } finally {
            pool.shutdownNow()
        }
    }

    /** Tailscale's own switch for other apps. "" is Exit node → None. It says nothing back: look with [switched]. */
    private fun tellTailscale(c: Context, node: String, lan: Boolean) = c.sendBroadcast(
        Intent("com.tailscale.ipn.USE_EXIT_NODE").setClassName(TAILSCALE, "$TAILSCALE.IPNReceiver")
            .addFlags(Intent.FLAG_RECEIVER_FOREGROUND).putExtra("exitNode", node).putExtra("allowLanAccess", lan))

    internal var patience = 20_000L

    /** Changes the way and waits until it is changed. Not on the main thread. */
    fun switch(c: Context, node: String): Boolean {
        val all = node.isNotEmpty()
        val end = System.currentTimeMillis() + patience
        if (!on(c)) { // the phone's own VPN app is on, or none: Tailscale takes over
            connect(c)
            while (!on(c)) {
                if (System.currentTimeMillis() > end) return false
                Thread.sleep(300)
            }
        }
        if (!all) lan(c)?.let { Vault.lan(c, it) }
        val other = all && through(c) // from one computer to another: the routes look the same before and after
        choose(c, node, Vault.lan(c))
        if (other) Thread.sleep(minOf(2_000, patience))
        var again = System.currentTimeMillis() + 5_000
        while (System.currentTimeMillis() < end) {
            if (on(c) && through(c) == all) {
                if (all) Vault.via(c, node)
                return true
            }
            if (System.currentTimeMillis() > again) { // just started, it may have missed the first one
                choose(c, node, Vault.lan(c))
                again += 5_000
            }
            Thread.sleep(300)
        }
        return false
    }

    private fun startTailscale(c: Context) = c.sendBroadcast(
        Intent("com.tailscale.ipn.CONNECT_VPN").setClassName(TAILSCALE, "$TAILSCALE.IPNReceiver").addFlags(Intent.FLAG_RECEIVER_FOREGROUND))

    /** Throne for Android has a door for shortcuts that only ever switches it on. */
    private const val THRONE_ON = "io.nekohasekai.sagernet.ui.QuickEnableShortcut"

    /** The phone's own VPN app takes over. "on", "opened": the user has to connect in there, or "": it did not.
     * Called with the app on screen, not on the main thread. */
    fun own(c: Context, app: String): String {
        val door = Intent().setClassName(app, THRONE_ON).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        if (c.packageManager.resolveActivity(door, 0)?.activityInfo?.exported != true) {
            val open = c.packageManager.getLaunchIntentForPackage(app) ?: return ""
            c.startActivity(open.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            return "opened"
        }
        c.startActivity(door)
        val end = System.currentTimeMillis() + patience
        while (System.currentTimeMillis() < end) {
            if (!on(c) && vpns(c).any(::carriesAll)) return "on"
            Thread.sleep(300)
        }
        return ""
    }
}
