package org.inksync.companion

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.InputType
import android.view.View
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import java.security.SecureRandom

internal fun preferences(context: Context) = context.getSharedPreferences("study", Context.MODE_PRIVATE)

internal fun pairingKey(context: Context): String {
    return preferences(context).getString("key", null) ?: generatePairingKey(context)
}

private fun generatePairingKey(context: Context): String {
    val bytes = ByteArray(16).also { SecureRandom().nextBytes(it) }
    val token = bytes.joinToString("") { "%02x".format(it.toInt() and 0xff) }
    preferences(context).edit().putString("key", token).apply()
    return token
}

class MainActivity : Activity() {
    private val handler = Handler(Looper.getMainLooper())
    private lateinit var status: TextView
    private lateinit var key: TextView
    private lateinit var cameraId: EditText
    private lateinit var maximum: CheckBox
    private lateinit var start: Button
    private lateinit var resetKey: Button
    private val refresh = object : Runnable {
        override fun run() {
            status.text = StudyService.status
            start.isEnabled = !StudyService.active
            maximum.isEnabled = !StudyService.active
            cameraId.isEnabled = !StudyService.active
            resetKey.isEnabled = !StudyService.active
            handler.postDelayed(this, 500)
        }
    }

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        window.setFlags(android.view.WindowManager.LayoutParams.FLAG_SECURE,
            android.view.WindowManager.LayoutParams.FLAG_SECURE)
        val body = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            val padding = (24 * resources.displayMetrics.density).toInt()
            setPadding(padding, padding * 2, padding, padding)
        }
        fun label(value: String, size: Float = 16f) = TextView(this).apply {
            text = value
            textSize = size
            setPadding(0, 10, 0, 10)
            body.addView(this)
        }
        fun button(value: String, action: () -> Unit) = Button(this).apply {
            text = value
            setOnClickListener { action() }
            body.addView(this)
        }
        label("InkSync", 30f)
        status = label("Study session stopped")
        start = button("Start study session") { startStudy() }
        button("Stop study session") { stopService(Intent(this, StudyService::class.java)) }
        label("Connect by USB and use Pair phone in the Windows tray. You can turn off the phone display after the session starts.")
        key = label(pairingKey(this).chunked(8).joinToString("-")).apply {
            setTextIsSelectable(true)
            visibility = View.GONE
        }
        button("Show or hide pairing key") {
            key.visibility = if (key.visibility == View.VISIBLE) View.GONE else View.VISIBLE
        }
        resetKey = button("Reset pairing key") {
            if (!StudyService.active) {
                AlertDialog.Builder(this)
                    .setTitle("Reset pairing key?")
                    .setMessage("Pair each Windows computer again with the new key.")
                    .setNegativeButton("Cancel", null)
                    .setPositiveButton("Reset") { _, _ ->
                        if (!StudyService.active) {
                            key.text = generatePairingKey(this).chunked(8).joinToString("-")
                            key.visibility = View.VISIBLE
                        }
                    }
                    .show()
            }
        }
        label("Camera ID override")
        cameraId = EditText(this).apply {
            hint = "Automatic main rear camera"
            inputType = InputType.TYPE_CLASS_TEXT
            setSingleLine()
            setText(preferences(this@MainActivity).getString("cameraId", ""))
            body.addView(this)
        }
        maximum = CheckBox(this).apply {
            text = "Try experimental maximum-resolution mode"
            isChecked = preferences(this@MainActivity).getBoolean("maximum", false)
            body.addView(this)
        }
        setContentView(ScrollView(this).apply { addView(body) })
    }

    override fun onResume() {
        super.onResume()
        handler.post(refresh)
    }

    override fun onPause() {
        handler.removeCallbacks(refresh)
        key.visibility = View.GONE
        super.onPause()
    }

    private fun startStudy() {
        if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf(Manifest.permission.CAMERA), 10)
            return
        }
        preferences(this).edit().putString("cameraId", cameraId.text.toString().trim())
            .putBoolean("maximum", maximum.isChecked).apply()
        try {
            startForegroundService(Intent(this, StudyService::class.java))
            if (Build.VERSION.SDK_INT >= 33 &&
                checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED &&
                !preferences(this).getBoolean("askedNotifications", false)) {
                preferences(this).edit().putBoolean("askedNotifications", true).apply()
                requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 11)
            }
        } catch (failure: RuntimeException) {
            StudyService.status = failure.message ?: "Could not start the study session."
        }
    }

    override fun onRequestPermissionsResult(code: Int, permissions: Array<out String>, result: IntArray) {
        super.onRequestPermissionsResult(code, permissions, result)
        if (code == 10 && result.firstOrNull() == PackageManager.PERMISSION_GRANTED) startStudy()
    }
}
