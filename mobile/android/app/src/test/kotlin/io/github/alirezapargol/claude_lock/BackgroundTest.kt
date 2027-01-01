package io.github.alirezapargol.claude_lock

import android.app.Application
import android.app.Notification
import android.app.NotificationManager
import android.content.Context
import android.content.Intent
import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import java.io.File
import java.net.InetAddress
import java.net.Socket
import java.security.KeyStore
import java.security.MessageDigest
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference
import javax.crypto.spec.SecretKeySpec
import javax.net.ssl.KeyManagerFactory
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLServerSocket

/** The background parts against a computer that answers like the real API, over real TLS. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], application = Application::class)
class BackgroundTest {
    private val app: Context get() = RuntimeEnvironment.getApplication()
    private val notes get() = shadowOf(app.getSystemService(NotificationManager::class.java))
    private val pool = Executors.newCachedThreadPool()
    private lateinit var server: SSLServerSocket
    private lateinit var print: String
    private val asked = CopyOnWriteArrayList<String>()
    private val waits = LinkedBlockingQueue<String>()

    @Volatile
    private var status = """{"health":{"level":"ok","title":"Locked & live","detail":""},"profile":{"name":"Oslo"},"connect":"","prompts":[]}"""

    @Volatile
    private var knowsWait = true

    @Before
    fun computer() {
        val store = File.createTempFile("cert", ".p12").apply { delete() }
        val tool = File(System.getProperty("java.home"), "bin/keytool").path
        ProcessBuilder(tool, "-genkeypair", "-alias", "a", "-keyalg", "EC", "-dname", "CN=claude-lock", "-storetype", "PKCS12",
            "-keystore", store.path, "-storepass", "secret").redirectErrorStream(true).start().waitFor()
        val ks = KeyStore.getInstance("PKCS12").apply { store.inputStream().use { load(it, "secret".toCharArray()) } }
        store.delete()
        print = MessageDigest.getInstance("SHA-256").digest(ks.getCertificate("a").encoded).joinToString("") { "%02x".format(it) }
        val keys = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm()).apply { init(ks, "secret".toCharArray()) }
        val tls = SSLContext.getInstance("TLS").apply { init(keys.keyManagers, null, null) }
        server = tls.serverSocketFactory.createServerSocket(0, 50, InetAddress.getByName("127.0.0.1")) as SSLServerSocket
        pool.execute {
            while (true) {
                val s = runCatching { server.accept() }.getOrNull() ?: break
                pool.execute { runCatching { s.use(::answer) }.onFailure { it.printStackTrace() } }
            }
        }
        Vault.key = { SecretKeySpec(ByteArray(16) { 7 }, "AES") }
        Way.look = { Way.Look.OWN }
        Way.through = { false }
        Way.on = { true }
        Way.patience = 20_000
        WatchService.sure = 50
    }

    /** One request, one answer, over. */
    private fun answer(s: Socket) {
        val from = s.getInputStream().buffered()
        fun line() = buildString {
            while (true) {
                val c = from.read()
                if (c < 0 || c == '\n'.code) break
                if (c != '\r'.code) append(c.toChar())
            }
        }
        val (method, path) = line().split(" ").also { if (it.size < 2) return }
        val heads = generateSequence { line().ifEmpty { null } }.associate { it.substringBefore(":").lowercase() to it.substringAfter(": ") }
        val body = ByteArray(heads["content-length"]?.toInt() ?: 0).also { b -> for (i in b.indices) b[i] = from.read().toByte() }
        asked += "$method $path ${body.decodeToString()}".trim()
        val (code, text) = when {
            heads["authorization"] != "Bearer t" -> 401 to """{"error":"Not paired"}"""
            path == "/v1/status" -> 200 to status
            path == "/v1/tailscale" -> 200 to """{"exit":true,"offered":true,"name":"desk-node"}"""
            path.startsWith("/v1/wait") && !knowsWait -> 404 to """{"error":"unknown path"}"""
            path == "/v1/wait" -> 200 to """{"now":1000.5,"alerts":[]}"""
            path.startsWith("/v1/wait") -> 200 to (waits.poll(20, TimeUnit.SECONDS) ?: """{"now":1000.5,"alerts":[]}""")
            path == "/v1/actions/lock" -> 200 to """{"ok":true,"message":"Locked to Oslo"}"""
            path == "/v1/actions/approve" -> 200 to """{"ok":true,"message":"Approved"}"""
            else -> 409 to """{"ok":false,"message":"no"}"""
        }
        val data = text.toByteArray()
        s.getOutputStream().run {
            write("HTTP/1.1 $code X\r\nContent-Length: ${data.size}\r\nConnection: close\r\n\r\n".toByteArray() + data)
            flush()
        }
    }

    @After
    fun stop() {
        server.close()
        pool.shutdownNow()
    }

    private fun paired(token: String = "t", fingerprint: String = print, vararg hosts: String = arrayOf("127.0.0.1")) = JSONObject()
        .put("deviceId", "dev1").put("name", "desk").put("hosts", JSONArray(hosts.toList())).put("port", server.localPort)
        .put("token", token).put("fingerprint", fingerprint)

    private fun until(what: String, ok: () -> Boolean) {
        val end = System.currentTimeMillis() + 10_000
        while (!ok()) {
            if (System.currentTimeMillis() > end) throw AssertionError("$what. Asked: $asked. Shown: ${shown()}")
            shadowOf(android.os.Looper.getMainLooper()).idle()
            Thread.sleep(20)
        }
    }

    private fun shown() = notes.allNotifications.map { it.extras.getString(Notification.EXTRA_TITLE) ?: "" }

    @Test
    fun onlyThePinnedCertificate() {
        assertEquals("Oslo", Remote(Computer(paired())).get("/v1/status").getJSONObject("profile").getString("name"))
        assertTrue(runCatching { Remote(Computer(paired(fingerprint = "00".repeat(32)))).get("/v1/status") }.isFailure)
        assertEquals("the token never left for a stranger", 1, asked.size)
    }

    @Test
    fun theNextAddressWhenOneIsGone() {
        val c = Computer(paired(hosts = arrayOf("127.0.0.2", "127.0.0.1")))
        Remote(c).get("/v1/status")
        assertEquals("the one that answered comes first from now on", listOf("127.0.0.1", "127.0.0.2"), c.hosts)
        val e = runCatching { Remote(c).act("nope", JSONObject()) }.exceptionOrNull() as Refused
        assertEquals("409 no", "${e.code} ${e.message}")
        assertEquals("an action is sent once", 1, asked.count { it.startsWith("POST") })
    }

    @Test
    fun theVaultKeepsTheTokenSecret() {
        Vault.save(app, JSONArray().put(paired(token = "very-secret")).toString())
        assertEquals("very-secret", Vault.computers(app).single().token)
        assertFalse(app.getSharedPreferences("background", 0).all.values.any { "very-secret" in it.toString() })
        Vault.key = { SecretKeySpec(ByteArray(16) { 9 }, "AES") }
        assertTrue("a backup on another phone: as if never paired", Vault.computers(app).isEmpty())
    }

    @Test
    fun watchesAndTells() {
        Vault.save(app, JSONArray().put(paired()).toString())
        Vault.watch(app, true)
        val s = Robolectric.buildService(WatchService::class.java, Intent(app, WatchService::class.java).setAction("watch")).create().startCommand(0, 1)
        until("it asks and then waits") { asked.any { it.startsWith("GET /v1/wait?since=1000.5") } }
        assertEquals("ok", Vault.state(app)!!.getString("level"))
        assertEquals("Claude goes through Oslo", Vault.state(app)!!.getString("detail"))

        status = """{"health":{"level":"bad","title":"Proxy down","detail":"x"},"profile":{"name":"Oslo"},"connect":"Connect",
            "prompts":[{"id":"p1","key":"k1","label":"api","question":"Run: rm x?"}]}"""
        waits.put("""{"now":1001,"alerts":[{"t":1001,"kind":"down","title":"Claude route down","body":"why","urgent":true},
            {"t":1001,"kind":"prompt","title":"api is waiting for your approval","body":"","urgent":true}]}""")
        until("the drop and the question") { "Claude route down" in shown() && "api is waiting for your approval" in shown() }
        assertEquals("told once", 1, shown().count { "waiting" in it })
        assertEquals("Connect", Vault.state(app)!!.getString("connect"))

        val ask = notes.allNotifications.first { "waiting" in it.extras.getString(Notification.EXTRA_TITLE)!! }
        assertEquals(listOf("Deny", "Approve"), ask.actions.map { it.title })
        assertTrue("a locked phone must be unlocked first", ask.actions.all { it.isAuthenticationRequired })
        assertTrue("two buttons, two intents", ask.actions[0].actionIntent != ask.actions[1].actionIntent)
        s.withIntent(shadowOf(ask.actions[1].actionIntent).savedIntent).startCommand(0, 2)
        until("the answer goes to the computer") { asked.any { it.startsWith("POST /v1/actions/approve") } }
        assertEquals("p1 true", JSONObject(asked.first { it.startsWith("POST") }.substringAfter("approve ")).let { "${it["id"]} ${it["yes"]}" })
        until("and the question goes away") { shown().none { "waiting" in it } }

        waits.put("""{"now":1002.25,"alerts":[{"t":1002,"kind":"up","title":"Claude route is back","body":"","urgent":false}]}""")
        until("back replaces down") { "Claude route is back" in shown() && "Claude route down" !in shown() }
        until("it goes on from there") { asked.any { "since=1002.25" in it } }
        s.destroy()
    }

    @Test
    fun tailscaleTakesOverFirst() {
        val did = CopyOnWriteArrayList<String>()
        val on = AtomicBoolean(false)
        val through = AtomicBoolean(false)
        Way.on = { on.get() }
        Way.through = { through.get() }
        Way.connect = { did += "connect"; on.set(true) }
        Way.choose = { _, node, _ -> did += "node $node"; through.set(node.isNotEmpty()) }
        assertTrue(Way.switch(app, "desk-node"))
        assertEquals("on first, then the computer", listOf("connect", "node desk-node"), did.toList())
        assertEquals("desk-node", Vault.via(app))
        assertTrue(Way.switch(app, "laptop-node"))
        assertEquals("it is on already", listOf("connect", "node desk-node", "node laptop-node"), did.toList())
        assertEquals("laptop-node", Vault.via(app))
        on.set(false)
        through.set(false)
        Way.connect = { }
        Way.patience = 300
        assertFalse("it never came up", Way.switch(app, "desk-node"))
        assertEquals("laptop-node", Vault.via(app))
        assertEquals("no such app", "", Way.own(app, "not.there"))
    }

    @Test
    fun severalComputersAreToldApart() {
        status = """{"health":{"level":"ok"},"connect":"","prompts":[{"id":"p1","key":"k1","label":"api","question":"Run: rm x?"}]}"""
        Way.through = { true }
        Vault.save(app, JSONArray().put(paired()).put(paired().put("deviceId", "dev2").put("name", "laptop")).toString())
        Vault.watch(app, true)
        val s = Robolectric.buildService(WatchService::class.java, Intent().setAction("watch")).create().startCommand(0, 1)
        until("each question with its computer") {
            shown().containsAll(listOf("desk: api is waiting for your approval", "laptop: api is waiting for your approval"))
        }
        until("both are known to let the phone out") { Vault.node(app, "dev1").isNotEmpty() && Vault.node(app, "dev2").isNotEmpty() }
        Vault.node(app, "dev2", "laptop-node")
        Way.choose = { _, _, _ -> }
        assertTrue(Way.switch(app, "laptop-node"))
        Way.look = { Way.Look.GONE }
        app.sendBroadcast(Intent(Intent.ACTION_SCREEN_ON))
        until("the one the phone was sent through, not the first") { "No internet through laptop" in shown() }
        s.destroy()
    }

    @Test
    fun questionsOfSessions() {
        val big = "x".repeat(400)
        fun prompt(id: String, text: String, long: Boolean, announced: Boolean = true) =
            """{"id":"$id","key":"$id","label":"api","question":"$text","ask":true,"session":"s1","long":$long,"announced":$announced}"""
        fun ask(id: String, kind: String, session: String = "s1") =
            """{"id":"$id","kind":"$kind","label":"${if (session == "s1") "api" else "shop"}","title":"Question","questions":[{"question":"Which colour?"}],"session":"$session","announced":true}"""
        fun now(prompts: String, asks: String) = """{"health":{"level":"ok"},"connect":"","prompts":[$prompts],"remote":{"on":true,"ready":true,"asks":[$asks]}}"""
        status = now(listOf(prompt("a1", "Run: ls", false), prompt("a2", big, true), prompt("a3", "# Plan", false), prompt("a4", "Run: later", false, announced = false)).joinToString(),
            listOf(ask("a1", "approval"), ask("a2", "approval"), ask("a3", "plan"), ask("a5", "question", "s2")).joinToString())
        Vault.save(app, JSONArray().put(paired()).toString())
        Vault.watch(app, true)
        val s = Robolectric.buildService(WatchService::class.java, Intent().setAction("watch")).create().startCommand(0, 1)
        fun open() = notes.allNotifications.filter { "api " in (it.extras.getString(Notification.EXTRA_TITLE) ?: "") || "shop " in (it.extras.getString(Notification.EXTRA_TITLE) ?: "") }
        until("all but the one that was just asked") { open().size == 4 }
        fun one(text: String) = open().first { it.extras.getCharSequence(Notification.EXTRA_TEXT).toString() == text }
        assertEquals(listOf("Deny", "Approve"), one("Run: ls").actions.map { it.title })
        assertEquals("not folded into one", 4, open().map { it.group }.toSet().size)
        assertTrue("too long to judge here: only in the app", one(big).actions.isNullOrEmpty())
        assertTrue(one("# Plan").actions.isNullOrEmpty())
        assertEquals("api has a plan ready", one("# Plan").extras.getString(Notification.EXTRA_TITLE))
        val q = one("Which colour?")
        assertTrue(q.actions.isNullOrEmpty())
        assertEquals("shop has a question", q.extras.getString(Notification.EXTRA_TITLE))
        fun target(n: Notification) = shadowOf(n.contentIntent).savedIntent.let { "${it.getStringExtra("computer")} ${it.getStringExtra("session")}" }
        assertEquals("a tap opens that session", "dev1 s2", target(q))
        assertEquals("dev1 s1", target(one("Run: ls")))

        status = now("", "")
        waits.put("""{"now":1001,"alerts":[{"t":1001,"kind":"done","title":"api is done","body":"All green","urgent":false,"session":"s1"},
            {"t":1001,"kind":"done","title":"shop is done","body":"","urgent":false,"session":"s2"}]}""")
        until("answered elsewhere: gone; done: told, each session by itself") { open().map { it.extras.getString(Notification.EXTRA_TITLE) }.toSet() == setOf("api is done", "shop is done") }
        assertEquals("dev1 s1", target(one("All green")))
        s.destroy()
    }

    @Test
    fun theWayOutIsGone() {
        val look = AtomicReference(Way.Look.FINE)
        val through = AtomicBoolean(true)
        val chosen = CopyOnWriteArrayList<String>()
        Way.look = { look.get() }
        Way.through = { through.get() }
        Way.choose = { _, node, lan -> chosen += "$node $lan"; through.set(node.isNotEmpty()) }
        Vault.save(app, JSONArray().put(paired()).toString())
        Vault.watch(app, true)
        val s = Robolectric.buildService(WatchService::class.java, Intent().setAction("watch")).create().startCommand(0, 1)
        fun screenOn() = app.sendBroadcast(Intent(Intent.ACTION_SCREEN_ON))
        fun way() = notes.allNotifications.firstOrNull { it.group == "way" }
        fun title() = way()?.extras?.getString(Notification.EXTRA_TITLE)
        fun press(label: String, id: Int) = s.withIntent(shadowOf(way()!!.actions.first { it.title == label }.actionIntent).savedIntent).startCommand(0, id)
        until("it knows what Tailscale calls the computer") { Vault.node(app, "dev1") == "desk-node" }
        assertEquals("all is well: nothing to say", null, title())

        waits.put("""{"now":1001,"alerts":[{"t":1001,"kind":"down","title":"Claude route down","body":"why","urgent":true}]}""")
        until("the drop also says what it means for this phone") {
            notes.allNotifications.any { "This phone goes out through desk" in it.extras.getCharSequence(Notification.EXTRA_TEXT).toString() }
        }

        look.set(Way.Look.OFFLINE)
        screenOn()
        shadowOf(android.os.Looper.getMainLooper()).idle()
        Thread.sleep(400)
        assertEquals("no network at all is not the computer's fault", null, title())

        look.set(Way.Look.GONE)
        screenOn()
        until("the computer still answers, its route does not") { title() == "No internet through desk" }
        assertTrue("the button changes the route: not from a locked phone", way()!!.actions[0].isAuthenticationRequired)
        assertEquals("a tap opens the screen with the same buttons", THIS_PHONE, shadowOf(way()!!.contentIntent).savedIntent.getStringExtra("session"))

        // one look is on its way while the button is pressed, and gets its answer over the new way
        val slow = CountDownLatch(1)
        val under = CountDownLatch(1)
        Way.look = { if (under.count > 0) { under.countDown(); slow.await(5, TimeUnit.SECONDS); Way.Look.FINE } else look.get() }
        screenOn()
        shadowOf(android.os.Looper.getMainLooper()).idle()
        assertTrue(under.await(5, TimeUnit.SECONDS))
        press("Use my own internet", 2)
        until("the phone is online by itself") { title() == "Online without desk" }
        assertEquals(listOf(" true"), chosen.toList())
        look.set(Way.Look.OWN)
        slow.countDown()
        Thread.sleep(300)
        assertEquals("the late answer changes nothing", "Online without desk", title())
        assertEquals("dev1", Vault.left(app))
        s.get().onStartCommand(Intent().setAction("watch"), 0, 3)
        until("told when the computer's route works again") { title() == "desk is back" }
        look.set(Way.Look.FINE)
        press("Go through desk", 4)
        until("through it again") { chosen.lastOrNull() == "desk-node true" && title() in listOf("Through desk again", null) }
        assertEquals("", Vault.left(app))

        server.close()
        look.set(Way.Look.GONE)
        screenOn()
        until("switched off") { title() == "No internet: desk is gone" }
        look.set(Way.Look.FINE)
        screenOn()
        until("back by itself: the alert goes away") { way() == null }

        look.set(Way.Look.GONE)
        screenOn()
        until("gone again") { title() == "No internet: desk is gone" }
        Way.choose = { _, _, _ -> }
        Way.patience = 300
        press("Use my own internet", 5)
        until("Tailscale did nothing: said, with the way by hand") { title() == "Tailscale did not switch" }
        s.destroy()
    }

    @Test
    fun anAnswerCountsAConnectionDoesNot() {
        val mute = java.net.ServerSocket(0, 9, InetAddress.getByName("127.0.0.1"))
        val talks = java.net.ServerSocket(0, 9, InetAddress.getByName("127.0.0.1"))
        pool.execute { runCatching { while (true) mute.accept() } }
        pool.execute { runCatching { while (true) talks.accept().use { it.getOutputStream().write("HTTP/1.1 204 x\r\n\r\n".toByteArray()) } } }
        Way.places = listOf("127.0.0.1" to mute.localPort)
        assertFalse(Way.answers(null, 500))
        Way.places = listOf("127.0.0.1" to mute.localPort, "127.0.0.1" to talks.localPort)
        assertTrue(Way.answers(null, 3_000))
        mute.close()
        talks.close()
        Way.places = listOf("127.0.0.1" to 1)
        assertFalse(Way.answers(null, 500))
        fun ip(s: String) = InetAddress.getByName(s).address
        assertEquals("Tailscale's own addresses", listOf(true, true, false, false, false),
            listOf("100.64.0.1", "100.127.1.1", "100.128.0.1", "10.0.0.1", "fd7a:115c:a1e0::1").map { Way.isTailscale(ip(it)) })
    }

    @Test
    fun theAppHearsOnceWhichNotificationOpenedIt() {
        val i = shadowOf(openApp(app, "dev1", "s1")).savedIntent
        assertEquals("dev1 s1", "${i.getStringExtra("computer")} ${i.getStringExtra("session")}")
        assertFalse("without a session: just the app", shadowOf(openApp(app)).savedIntent.hasExtra("computer"))
    }

    @Test
    fun aComputerWithAnOlderVersion() {
        knowsWait = false
        status = status.replace("\"prompts\":[]", "\"prompts\":[{\"id\":\"p1\",\"key\":\"k1\",\"label\":\"api\",\"question\":\"?\"}]")
        Vault.save(app, JSONArray().put(paired()).toString())
        Vault.watch(app, true)
        val s = Robolectric.buildService(WatchService::class.java, Intent().setAction("watch")).create().startCommand(0, 1)
        until("questions are told all the same") { "api is waiting for your approval" in shown() }
        s.destroy()
    }

    @Test
    fun noLongerPaired() {
        Vault.save(app, JSONArray().put(paired(token = "old")).toString())
        Vault.watch(app, true)
        val s = Robolectric.buildService(WatchService::class.java, Intent().setAction("watch")).create().startCommand(0, 1)
        until("it says so") { "desk no longer knows this phone" in shown() }
        Thread.sleep(300)
        assertEquals("and does not go on asking", 1, asked.size)
        s.destroy()
    }

    @Test
    fun connectFromTheWidgetWithoutWatching() {
        Vault.save(app, JSONArray().put(paired()).toString())
        val i = shadowOf(WatchService.pending(app, "connect", "dev1")).savedIntent
        val s = Robolectric.buildService(WatchService::class.java, i).create().startCommand(0, 1)
        until("the result is told") { "desk" in shown() }
        assertTrue(asked.any { it == """POST /v1/actions/lock {"on":true}""" })
        until("the service ends by itself") { shadowOf(s.get()).isStoppedBySelf }
        assertNotNull(Vault.state(app))
        s.destroy()
    }
}
