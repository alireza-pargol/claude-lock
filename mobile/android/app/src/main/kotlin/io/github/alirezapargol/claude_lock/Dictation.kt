package io.github.alirezapargol.claude_lock

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.SpeechRecognizer.*
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodChannel

/** Speech to text with the recognizer of the phone. It listens from "start" until "stop", or until nothing is said any more. */
class Dictation(private val activity: MainActivity, messenger: BinaryMessenger) {
    private val channel = MethodChannel(messenger, "claudelock/dictation")
    private val main = Handler(Looper.getMainLooper())
    private var ear: SpeechRecognizer? = null
    private var language = ""
    private var stopping = false
    private var round = 0 // answers of an older recognizer count no more
    private var waiting: MethodChannel.Result? = null

    init {
        channel.setMethodCallHandler { call, result ->
            when (call.method) {
                "available" -> result.success(isRecognitionAvailable(activity))
                "start" -> {
                    language = call.arguments as String
                    if (activity.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
                        result.success(begin())
                    } else {
                        waiting?.success("")
                        waiting = result
                        activity.requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), CODE)
                    }
                }
                "stop" -> { // what was said last still arrives
                    stopping = true
                    ear?.stopListening()
                    val r = round
                    main.postDelayed({ if (r == round && ear != null) end("") }, 2500)
                    result.success(null)
                }
                "cancel" -> {
                    close()
                    result.success(null)
                }
                else -> result.notImplemented()
            }
        }
    }

    fun permission(granted: Boolean) {
        waiting?.success(if (granted) begin() else "Claude Lock may not use the microphone. Allow it in the app's settings")
        waiting = null
    }

    fun close() {
        round++
        ear?.destroy()
        ear = null
    }

    /** Null when it listens, otherwise why not. */
    private fun begin(): String? {
        close()
        if (!isRecognitionAvailable(activity)) return "This phone has no speech recognition"
        stopping = false
        ear = createSpeechRecognizer(activity).also { it.setRecognitionListener(Listener(round)) }
        listen()
        return null
    }

    private fun listen() = ear?.startListening(intent().apply {
        putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
        if (Build.VERSION.SDK_INT >= 33) putExtra(RecognizerIntent.EXTRA_ENABLE_FORMATTING, RecognizerIntent.FORMATTING_OPTIMIZE_QUALITY)
    })

    private fun intent() = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
        .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
        .putExtra(RecognizerIntent.EXTRA_CALLING_PACKAGE, activity.packageName)
        .apply { if (language.isNotEmpty()) putExtra(RecognizerIntent.EXTRA_LANGUAGE, language) }

    private fun end(why: String) {
        close()
        channel.invokeMethod("end", why)
    }

    private inner class Listener(private val mine: Int) : RecognitionListener {
        private var heard = false

        private fun tell(b: Bundle?, done: Boolean) {
            val t = b?.getStringArrayList(RESULTS_RECOGNITION)?.firstOrNull().orEmpty()
            if (t.isNotBlank()) heard = true
            if (t.isNotBlank() || done) channel.invokeMethod("text", mapOf("text" to t, "done" to done))
        }

        override fun onPartialResults(b: Bundle?) {
            if (mine == round) tell(b, false)
        }

        override fun onResults(b: Bundle?) {
            if (mine != round) return
            tell(b, true)
            if (stopping) end("") else main.post { if (mine == round && !stopping) listen() } // a pause is not the end
        }

        override fun onError(e: Int) {
            if (mine != round) return
            end(when (e) {
                ERROR_NO_MATCH, ERROR_SPEECH_TIMEOUT -> if (heard || stopping) "" else "Nothing was heard"
                ERROR_NETWORK, ERROR_NETWORK_TIMEOUT, ERROR_SERVER -> "The speech recognition has no connection"
                ERROR_INSUFFICIENT_PERMISSIONS -> "The speech recognition may not use the microphone"
                ERROR_RECOGNIZER_BUSY -> "The speech recognition is busy. Try again"
                12, 13 -> "language" // not supported, or not loaded yet (names only exist on Android 12 and later)
                else -> if (stopping) "" else "The speech recognition stopped ($e)"
            })
        }

        override fun onReadyForSpeech(b: Bundle?) {}
        override fun onBeginningOfSpeech() {}
        override fun onRmsChanged(v: Float) {}
        override fun onBufferReceived(b: ByteArray?) {}
        override fun onEndOfSpeech() {}
        override fun onEvent(t: Int, b: Bundle?) {}
    }

    companion object {
        const val CODE = 72
    }
}
