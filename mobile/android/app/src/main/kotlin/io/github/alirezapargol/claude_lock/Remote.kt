package io.github.alirezapargol.claude_lock

import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.net.Proxy
import java.net.URL
import java.security.MessageDigest
import java.security.SecureRandom
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.SSLContext
import javax.net.ssl.X509TrustManager

/** One paired computer, as the Dart side hands it over (see lib/background.dart). */
class Computer(j: JSONObject) {
    val id: String = j.getString("deviceId")
    val name: String = j.getString("name")
    val port: Int = j.getInt("port")
    val token: String = j.getString("token")
    val fingerprint: String = j.getString("fingerprint").lowercase()

    @Volatile
    var hosts: List<String> = j.getJSONArray("hosts").strings()
}

fun JSONArray.strings(): List<String> = (0 until length()).map { getString(it) }
fun JSONArray.objects(): List<JSONObject> = (0 until length()).map { getJSONObject(it) }

/** The computer answered, and the answer is no. */
class Refused(val code: Int, message: String) : IOException(message)

/** The same as lib/api.dart, for when no Flutter runs. No Android classes here, so that it can be tested alone. */
class Remote(val computer: Computer) {
    @Volatile
    private var open: HttpsURLConnection? = null

    /** The certificate is self-signed: trust exactly the one from the QR code and nothing else. */
    private val tls = SSLContext.getInstance("TLS").apply {
        init(null, arrayOf(object : X509TrustManager {
            override fun checkClientTrusted(chain: Array<X509Certificate>, authType: String) = throw CertificateException()
            override fun getAcceptedIssuers(): Array<X509Certificate> = arrayOf()
            override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String) {
                val got = MessageDigest.getInstance("SHA-256").digest(chain[0].encoded).joinToString("") { "%02x".format(it) }
                if (got != computer.fingerprint) throw CertificateException("Another certificate than when you paired")
            }
        }), SecureRandom())
    }.socketFactory

    fun get(path: String, wait: Int = 20_000): JSONObject = ask("GET", path, null, wait)

    /** What the computer says it did. */
    fun act(name: String, body: JSONObject): String = ask("POST", "/v1/actions/$name", body, 120_000).optString("message", "Done")

    /** Ends a request that is waiting, from another thread. */
    fun cancel() {
        open?.disconnect()
    }

    private fun ask(method: String, path: String, body: JSONObject?, wait: Int): JSONObject {
        var last = IOException("No address")
        for (host in computer.hosts) {
            val c = URL("https", if (':' in host) "[$host]" else host, computer.port, path)
                .openConnection(Proxy.NO_PROXY) as HttpsURLConnection
            c.sslSocketFactory = tls
            c.setHostnameVerifier { _, _ -> true } // the pinned certificate already says who it is
            c.connectTimeout = 6_000
            c.readTimeout = wait
            c.requestMethod = method
            c.setRequestProperty("Authorization", "Bearer ${computer.token}")
            val data = body?.toString()?.toByteArray()
            if (data != null) {
                c.doOutput = true
                c.setRequestProperty("Content-Type", "application/json")
                c.setRequestProperty("Connection", "close")
                c.setFixedLengthStreamingMode(data.size) // also: never sent a second time behind our back
            }
            open = c
            try {
                try {
                    c.connect()
                } catch (e: IOException) { // not reachable here: the next address
                    last = e
                    continue
                }
                if (data != null) c.outputStream.use { it.write(data) }
                val code = c.responseCode
                val text = (if (code < 400) c.inputStream else c.errorStream)?.use { it.readBytes().decodeToString() } ?: ""
                val j = runCatching { JSONObject(text) }.getOrDefault(JSONObject())
                if (code >= 400) throw Refused(code, j.optString("message").ifEmpty { j.optString("error") }.ifEmpty { "Error $code" })
                if (computer.hosts.first() != host) computer.hosts = listOf(host) + (computer.hosts - host)
                return j
            } catch (e: Refused) {
                throw e
            } catch (e: IOException) {
                c.disconnect()
                if (data != null) throw e // it may have arrived: another try could do it twice
                last = e
            } finally {
                open = null
            }
        }
        throw last
    }
}
