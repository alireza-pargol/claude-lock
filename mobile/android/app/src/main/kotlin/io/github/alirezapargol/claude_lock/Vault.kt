package io.github.alirezapargol.claude_lock

import android.content.Context
import android.content.SharedPreferences
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import org.json.JSONArray
import org.json.JSONObject
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** What the background parts know: the paired computers (encrypted with a key that never leaves the Android
 * Keystore), whether to watch them, and the last state for the widget and the tile. */
object Vault {
    private const val KEY = "claude-lock-background"

    private fun prefs(c: Context): SharedPreferences = c.getSharedPreferences("background", Context.MODE_PRIVATE)

    internal var key: () -> SecretKey = ::keystoreKey // tests have no Keystore

    private fun keystoreKey(): SecretKey {
        val ks = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (ks.getKey(KEY, null) as SecretKey?)?.let { return it }
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").apply {
            init(KeyGenParameterSpec.Builder(KEY, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .build())
        }.generateKey()
    }

    /** The one on screen in the app comes first: the widget and the tile show that one. */
    fun save(c: Context, computers: String) {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding").apply { init(Cipher.ENCRYPT_MODE, key()) }
        val sealed = cipher.iv + cipher.doFinal(computers.toByteArray())
        val e = prefs(c).edit().putString("computers", Base64.encodeToString(sealed, Base64.NO_WRAP))
        if (JSONArray(computers).optJSONObject(0)?.optString("deviceId") != state(c)?.optString("id")) e.remove("state")
        e.commit()
    }

    fun computers(c: Context): List<Computer> = try {
        val sealed = Base64.decode(prefs(c).getString("computers", "")!!, Base64.NO_WRAP)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding").apply {
            init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, sealed, 0, 12))
        }
        JSONArray(cipher.doFinal(sealed, 12, sealed.size - 12).decodeToString()).objects().map(::Computer)
    } catch (e: Exception) { // nothing saved yet, or restored from a backup of another phone, where the key is not
        emptyList()
    }

    fun watching(c: Context) = prefs(c).getBoolean("watch", false)
    fun watch(c: Context, on: Boolean) = prefs(c).edit().putBoolean("watch", on).commit()

    /** What Tailscale calls a computer that lets the phone out through it; "" when it does not. */
    fun node(c: Context, id: String): String = prefs(c).getString("node:$id", "") ?: ""
    fun node(c: Context, id: String, name: String) = prefs(c).edit().putString("node:$id", name).apply()

    /** The one this phone was last sent through from here, by Tailscale's name: several computers can offer it. */
    fun via(c: Context): String = prefs(c).getString("via", "") ?: ""
    fun via(c: Context, name: String) = prefs(c).edit().putString("via", name).apply()

    /** Whether Tailscale let the phone into its own local network, to put that back as it was. */
    fun lan(c: Context) = prefs(c).getBoolean("lan", true)
    fun lan(c: Context, on: Boolean) = prefs(c).edit().putBoolean("lan", on).apply()

    /** The computer whose way was left with the button in the notification: tell when it is back. */
    fun left(c: Context): String = prefs(c).getString("left", "") ?: ""
    fun left(c: Context, id: String) = prefs(c).edit().putString("left", id).apply()

    /** {"id", "name", "level", "title", "detail", "connect", "at"} of the first computer. */
    fun state(c: Context): JSONObject? = prefs(c).getString("state", null)?.let { runCatching { JSONObject(it) }.getOrNull() }

    fun setState(c: Context, state: JSONObject) {
        prefs(c).edit().putString("state", state.toString()).apply()
        LockWidget.draw(c, state)
        LockTile.refresh(c)
    }
}
