package org.inksync.companion

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.IBinder

class StudyService : Service() {
    companion object {
        @Volatile var status = "Study session stopped"
        @Volatile var active = false
        private const val CHANNEL = "study"
        private const val STOP = "org.inksync.companion.STOP"
    }

    private var camera: StudyCamera? = null
    private var server: UsbServer? = null
    private var error: String? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == STOP) {
            stopSelf()
            return START_NOT_STICKY
        }
        if (active) return START_NOT_STICKY
        try {
            val notifications = getSystemService(NotificationManager::class.java)
            notifications.createNotificationChannel(
                NotificationChannel(CHANNEL, "InkSync study session", NotificationManager.IMPORTANCE_LOW))
            val open = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
            val stop = PendingIntent.getService(this, 1, Intent(this, StudyService::class.java).setAction(STOP),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
            val notification = Notification.Builder(this, CHANNEL)
                .setSmallIcon(android.R.drawable.ic_menu_camera)
                .setContentTitle("InkSync study session")
                .setContentText("Camera is ready for USB capture")
                .setContentIntent(open)
                .setOngoing(true)
                .addAction(Notification.Action.Builder(null, "Stop", stop).build())
                .build()
            startForeground(1, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_CAMERA)
            active = true
            status = "Opening rear camera…"
            val engine = StudyCamera(this) { status = it }
            camera = engine
            server = UsbServer(pairingKey(this), engine)
            engine.start()
        } catch (failure: Exception) {
            error = failure.message ?: "Could not start the study session."
            stopSelf()
        }
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        server?.close()
        camera?.close()
        active = false
        status = error ?: "Study session stopped"
        super.onDestroy()
    }
}
