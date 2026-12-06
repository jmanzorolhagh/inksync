package org.inksync.companion

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.ImageFormat
import android.graphics.Rect
import android.graphics.YuvImage
import android.hardware.camera2.CameraCaptureSession
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraDevice
import android.hardware.camera2.CameraManager
import android.hardware.camera2.CaptureFailure
import android.hardware.camera2.CaptureRequest
import android.hardware.camera2.CaptureResult
import android.hardware.camera2.TotalCaptureResult
import android.hardware.camera2.params.OutputConfiguration
import android.hardware.camera2.params.SessionConfiguration
import android.media.ImageReader
import android.os.Handler
import android.os.HandlerThread
import android.os.SystemClock
import android.util.Size
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.util.concurrent.CompletableFuture
import java.util.concurrent.ExecutionException
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException
import kotlin.math.abs

internal data class CameraReply(val meta: JSONObject, val data: ByteArray? = null)

internal class StudyCamera(private val context: Context, private val update: (String) -> Unit) : AutoCloseable {
    private val manager = context.getSystemService(CameraManager::class.java)
    private val worker = HandlerThread("InkSync Camera2").apply { start() }
    private val handler = Handler(worker.looper)
    private var closed = false
    private var device: CameraDevice? = null
    private var session: CameraCaptureSession? = null
    private var view: ImageReader? = null
    private var still: ImageReader? = null
    private var latest: TotalCaptureResult? = null
    private var shot: Shot? = null
    private var characteristics: CameraCharacteristics? = null
    private var id = ""
    private var resolution: Size? = null
    private var mode = CaptureRequest.SENSOR_PIXEL_MODE_DEFAULT
    private var defaultSizes = emptyList<Size>()
    private var maximumSizes = emptyList<Size>()
    private var candidates = ArrayDeque<Pair<Int, Size>>()
    private var cameraNote = ""
    private var health = "Opening camera."
    private var viewFrame: ViewFrame? = null
    private var requestedPreviewAt = Long.MIN_VALUE / 2
    private var controls = Controls()
    private var focusLock: CompletableFuture<CameraReply>? = null

    private data class Controls(
        val focus: Float? = null, val afLocked: Boolean = false, val aeLocked: Boolean = false,
        val awbLocked: Boolean = false, val iso: Int? = null, val exposure: Long? = null,
        val whiteBalance: Int? = null, val compensation: Int? = null
    )

    private data class ViewFrame(val width: Int, val height: Int, val pixels: ByteArray, val at: Long)
    private class Shot(val future: CompletableFuture<CameraReply>) {
        val requested = SystemClock.elapsedRealtime()
        var at = 0L
        var sensorTime: Long? = null
        var result: TotalCaptureResult? = null
        var jpeg: ByteArray? = null
        var jpegAt = 0L
    }

    fun start() {
        handler.post { runCatching { open() }.onFailure { failed(it.message ?: "Could not open camera.") } }
    }

    @SuppressLint("MissingPermission")
    private fun open() {
        if (closed) return
        val rear = manager.cameraIdList.map { it to manager.getCameraCharacteristics(it) }
            .filter { it.second.get(CameraCharacteristics.LENS_FACING) == CameraCharacteristics.LENS_FACING_BACK }
            .filter { entry -> sizes(entry.second, false).isNotEmpty() }
        check(rear.isNotEmpty()) { "No rear Camera2 JPEG camera was found." }
        val override = preferences(context).getString("cameraId", "").orEmpty()
        val selected = if (override.isNotEmpty()) {
            rear.firstOrNull { it.first == override }
                ?: error("Rear camera ID unavailable. Available: " + rear.joinToString { it.first })
        } else {
            // Focal length divided by sensor width approximates horizontal field of view.
            // Around 23 mm equivalent favors the main wide lens over ultra-wide and tele.
            rear.minBy { (_, info) ->
                val sensor = info.get(CameraCharacteristics.SENSOR_INFO_PHYSICAL_SIZE)
                val focal = info.get(CameraCharacteristics.LENS_INFO_AVAILABLE_FOCAL_LENGTHS)
                if (sensor == null || focal == null || focal.isEmpty()) 100f
                else focal.minOf { abs(36f * it / sensor.width - 23f) }
            }
        }
        id = selected.first
        characteristics = selected.second
        defaultSizes = sizes(selected.second, false)
        maximumSizes = sizes(selected.second, true)
        val tryMaximum = preferences(context).getBoolean("maximum", false)
        candidates = ArrayDeque()
        if (tryMaximum && maximumSizes.isNotEmpty()) {
            candidates.add(CaptureRequest.SENSOR_PIXEL_MODE_MAXIMUM_RESOLUTION to maximumSizes.first())
        } else if (tryMaximum) {
            cameraNote = "Maximum-resolution mode is not advertised."
        }
        defaultSizes.forEach { candidates.add(CaptureRequest.SENSOR_PIXEL_MODE_DEFAULT to it) }
        manager.openCamera(id, object : CameraDevice.StateCallback() {
            override fun onOpened(camera: CameraDevice) {
                if (closed) camera.close() else {
                    device = camera
                    configureNext()
                }
            }

            override fun onDisconnected(camera: CameraDevice) {
                camera.close()
                if (!closed) failed("Camera disconnected. Stop and restart the study session.")
            }

            override fun onError(camera: CameraDevice, code: Int) {
                camera.close()
                if (!closed) failed("Camera error $code. Close other camera apps, then restart the study session.")
            }
        }, handler)
    }

    private fun sizes(info: CameraCharacteristics, maximum: Boolean): List<Size> {
        val map = info.get(if (maximum) CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP_MAXIMUM_RESOLUTION
            else CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP)
        return map?.getOutputSizes(ImageFormat.JPEG)?.sortedByDescending { it.width.toLong() * it.height }
            ?: emptyList()
    }

    private fun configureNext() {
        if (closed) return
        session?.close()
        session = null
        view?.close()
        still?.close()
        view = null
        still = null
        viewFrame = null
        latest = null
        val next = candidates.removeFirstOrNull()
        if (next == null) {
            failed("No compatible preview and JPEG stream combination.")
            return
        }
        mode = next.first
        resolution = next.second
        if (mode == CaptureRequest.SENSOR_PIXEL_MODE_DEFAULT && maximumSizes.isNotEmpty() &&
            preferences(context).getBoolean("maximum", false)) {
            cameraNote = "Experimental maximum mode could not initialize. Using standard JPEG."
        }
        val size = next.second
        try {
            val camera = checkNotNull(device)
            val info = checkNotNull(characteristics)
            val previews = checkNotNull(info.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP)
                ?.getOutputSizes(ImageFormat.YUV_420_888))
            val aspect = size.width.toDouble() / size.height
            val previewSize = previews.minBy {
                abs(it.width.toDouble() / it.height - aspect) * 10 +
                    abs(maxOf(it.width, it.height) - 640) / 2000.0
            }
            val previewReader = ImageReader.newInstance(previewSize.width, previewSize.height, ImageFormat.YUV_420_888, 3)
            view = previewReader
            val jpegReader = ImageReader.newInstance(size.width, size.height, ImageFormat.JPEG, 3)
            still = jpegReader
            previewReader.setOnImageAvailableListener({ readPreview(it) }, handler)
            jpegReader.setOnImageAvailableListener({ readStill(it) }, handler)
            val jpegOutput = OutputConfiguration(jpegReader.surface)
            if (mode == CaptureRequest.SENSOR_PIXEL_MODE_MAXIMUM_RESOLUTION) {
                jpegOutput.removeSensorPixelModeUsed(CaptureRequest.SENSOR_PIXEL_MODE_DEFAULT)
                jpegOutput.addSensorPixelModeUsed(mode)
            }
            val callback = object : CameraCaptureSession.StateCallback() {
                override fun onConfigured(value: CameraCaptureSession) {
                    if (closed || still !== jpegReader) {
                        value.close()
                        return
                    }
                    session = value
                    try {
                        repeating()
                        update("Camera $id • ${size.width} × ${size.height}\n$cameraNote".trim())
                    } catch (_: Exception) {
                        configureNext()
                    }
                }

                override fun onConfigureFailed(value: CameraCaptureSession) {
                    value.close()
                    if (!closed && still === jpegReader) configureNext()
                }
            }
            camera.createCaptureSession(SessionConfiguration(SessionConfiguration.SESSION_REGULAR,
                listOf(OutputConfiguration(previewReader.surface), jpegOutput),
                { runnable -> handler.post(runnable) }, callback))
        } catch (_: Exception) {
            handler.post { configureNext() }
        }
    }

    private fun request(template: Int, options: Controls = controls): CaptureRequest.Builder {
        val builder = checkNotNull(device).createCaptureRequest(template)
        val info = checkNotNull(characteristics)
        val recording = template == CameraDevice.TEMPLATE_PREVIEW
        builder.addTarget(if (recording) checkNotNull(view).surface else checkNotNull(still).surface)
        if (!recording) {
            builder.set(CaptureRequest.JPEG_QUALITY, 98.toByte())
            builder.set(CaptureRequest.JPEG_ORIENTATION, 0)
            if (mode != CaptureRequest.SENSOR_PIXEL_MODE_DEFAULT) {
                builder.set(CaptureRequest.SENSOR_PIXEL_MODE, mode)
            }
        } else {
            val ranges = info.get(CameraCharacteristics.CONTROL_AE_AVAILABLE_TARGET_FPS_RANGES)
            val supported = ranges?.filter { it.upper in 10..30 }
                ?.minWithOrNull(compareBy({ it.upper }, { it.lower }))
            if (supported != null) builder.set(CaptureRequest.CONTROL_AE_TARGET_FPS_RANGE, supported)
        }
        val modes = info.get(CameraCharacteristics.CONTROL_AF_AVAILABLE_MODES).orEmptyValues()
        val af = when {
            options.focus != null -> CaptureRequest.CONTROL_AF_MODE_OFF
            CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_PICTURE in modes -> CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_PICTURE
            CaptureRequest.CONTROL_AF_MODE_AUTO in modes -> CaptureRequest.CONTROL_AF_MODE_AUTO
            else -> CaptureRequest.CONTROL_AF_MODE_OFF
        }
        builder.set(CaptureRequest.CONTROL_AF_MODE, af)
        options.focus?.let { builder.set(CaptureRequest.LENS_FOCUS_DISTANCE, it) }
        if (options.iso != null && options.exposure != null) {
            builder.set(CaptureRequest.CONTROL_AE_MODE, CaptureRequest.CONTROL_AE_MODE_OFF)
            builder.set(CaptureRequest.SENSOR_SENSITIVITY, options.iso)
            builder.set(CaptureRequest.SENSOR_EXPOSURE_TIME, options.exposure)
        } else {
            builder.set(CaptureRequest.CONTROL_AE_MODE, CaptureRequest.CONTROL_AE_MODE_ON)
            if (info.get(CameraCharacteristics.CONTROL_AE_LOCK_AVAILABLE) == true)
                builder.set(CaptureRequest.CONTROL_AE_LOCK, options.aeLocked)
            options.compensation?.let { builder.set(CaptureRequest.CONTROL_AE_EXPOSURE_COMPENSATION, it) }
        }
        builder.set(CaptureRequest.CONTROL_AWB_MODE, options.whiteBalance ?: CaptureRequest.CONTROL_AWB_MODE_AUTO)
        if (info.get(CameraCharacteristics.CONTROL_AWB_LOCK_AVAILABLE) == true)
            builder.set(CaptureRequest.CONTROL_AWB_LOCK, options.awbLocked)
        return builder
    }

    private fun IntArray?.orEmptyValues(): IntArray = this ?: IntArray(0)

    private val metering = object : CameraCaptureSession.CaptureCallback() {
        override fun onCaptureCompleted(session: CameraCaptureSession, request: CaptureRequest,
            result: TotalCaptureResult) {
            if (session !== this@StudyCamera.session) return
            latest = result
            val state = result.get(CaptureResult.CONTROL_AF_STATE)
            val lock = focusLock
            if (lock != null && state in listOf(CaptureResult.CONTROL_AF_STATE_FOCUSED_LOCKED,
                    CaptureResult.CONTROL_AF_STATE_NOT_FOCUSED_LOCKED)) {
                focusLock = null
                if (state == CaptureResult.CONTROL_AF_STATE_FOCUSED_LOCKED) {
                    controls = controls.copy(afLocked = true)
                    lock.complete(CameraReply(report()))
                } else {
                    releaseAf()
                    lock.completeExceptionally(IllegalStateException("Autofocus could not lock. Check light or use manual focus."))
                }
            }
        }
    }

    private fun repeating(options: Controls = controls) {
        checkNotNull(session).setRepeatingRequest(request(CameraDevice.TEMPLATE_PREVIEW, options).build(), metering, handler)
    }

    private fun releaseAf() {
        controls = controls.copy(afLocked = false)
        runCatching {
            val cancel = request(CameraDevice.TEMPLATE_PREVIEW)
            cancel.set(CaptureRequest.CONTROL_AF_TRIGGER, CaptureRequest.CONTROL_AF_TRIGGER_CANCEL)
            session?.capture(cancel.build(), metering, handler)
        }
    }

    private fun readPreview(reader: ImageReader) {
        runCatching {
            reader.acquireLatestImage()?.use { image ->
                val now = SystemClock.elapsedRealtime()
                if (reader !== view || now - requestedPreviewAt > 1600 ||
                    now - (viewFrame?.at ?: 0) < 180) return
                val plane = image.planes[0]
                val buffer = plane.buffer
                val pixels = ByteArray(image.width * image.height * 3 / 2) { 128.toByte() }
                val row = ByteArray(image.width)
                for (y in 0 until image.height) {
                    buffer.position(y * plane.rowStride)
                    buffer.get(row)
                    row.copyInto(pixels, y * image.width)
                }
                viewFrame = ViewFrame(image.width, image.height, pixels, now)
            }
        }
    }

    private fun readStill(reader: ImageReader) {
        runCatching {
            reader.acquireNextImage()?.use { image ->
                val current = shot ?: return
                if (reader !== still || image.timestamp != current.sensorTime) return
                val source = image.planes[0].buffer
                current.jpeg = ByteArray(source.remaining()).also { source.get(it) }
                current.jpegAt = SystemClock.elapsedRealtime()
                completeShot(current)
            }
        }
    }

    private fun ready() {
        check(session != null && latest != null && !closed) { health }
    }

    private fun report(): JSONObject {
        val info = characteristics
        val selected = resolution
        val chosenGeometry = "${id}:${mode}:${selected?.width}x${selected?.height}"
        val rear = manager.cameraIdList.mapNotNull { camera ->
            val deviceInfo = manager.getCameraCharacteristics(camera)
            if (deviceInfo.get(CameraCharacteristics.LENS_FACING) != CameraCharacteristics.LENS_FACING_BACK) null
            else JSONObject().put("id", camera)
                .put("focal_mm", JSONArray(deviceInfo.get(CameraCharacteristics.LENS_INFO_AVAILABLE_FOCAL_LENGTHS)?.toList() ?: emptyList<Float>()))
                .put("sensor_mm", deviceInfo.get(CameraCharacteristics.SENSOR_INFO_PHYSICAL_SIZE)?.toString())
                .put("largest_jpeg", sizes(deviceInfo, false).firstOrNull()?.toString())
        }
        return JSONObject().put("ready", session != null && latest != null && !closed)
            .put("message", if (session == null || latest == null) health else cameraNote)
            .put("geometry", chosenGeometry).put("camera_id", id)
            .put("resolution", JSONArray(listOf(selected?.width, selected?.height)))
            .put("jpeg_sizes", JSONArray(defaultSizes.map { it.toString() }))
            .put("maximum_jpeg_sizes", JSONArray(maximumSizes.map { it.toString() }))
            .put("rear_cameras", JSONArray(rear))
            .put("minimum_focus_distance", info?.get(CameraCharacteristics.LENS_INFO_MINIMUM_FOCUS_DISTANCE))
            .put("iso_range", info?.get(CameraCharacteristics.SENSOR_INFO_SENSITIVITY_RANGE)?.toString())
            .put("exposure_ns_range", info?.get(CameraCharacteristics.SENSOR_INFO_EXPOSURE_TIME_RANGE)?.toString())
            .put("ev_steps_range", info?.get(CameraCharacteristics.CONTROL_AE_COMPENSATION_RANGE)?.toString())
            .put("ev_step", info?.get(CameraCharacteristics.CONTROL_AE_COMPENSATION_STEP)?.toString())
            .put("awb_modes", JSONArray(info?.get(CameraCharacteristics.CONTROL_AWB_AVAILABLE_MODES)?.toList() ?: emptyList<Int>()))
            .put("ae_lock_supported", info?.get(CameraCharacteristics.CONTROL_AE_LOCK_AVAILABLE))
            .put("awb_lock_supported", info?.get(CameraCharacteristics.CONTROL_AWB_LOCK_AVAILABLE))
            .put("focus_locked", controls.afLocked).put("exposure_locked", controls.aeLocked)
            .put("white_balance_locked", controls.awbLocked)
            .put("af_state", latest?.get(CaptureResult.CONTROL_AF_STATE))
            .put("focus_diopters", latest?.get(CaptureResult.LENS_FOCUS_DISTANCE))
            .put("iso", latest?.get(CaptureResult.SENSOR_SENSITIVITY))
            .put("exposure_ns", latest?.get(CaptureResult.SENSOR_EXPOSURE_TIME))
    }

    private fun completeShot(current: Shot) {
        val data = current.jpeg ?: return
        val result = current.result ?: return
        if (shot !== current) return
        shot = null
        current.future.complete(CameraReply(report()
            .put("sensor_timestamp_ns", current.sensorTime)
            .put("trigger_to_sensor_callback_ms", current.at - current.requested)
            .put("trigger_to_jpeg_ms", current.jpegAt - current.requested)
            .put("still_af_state", result.get(CaptureResult.CONTROL_AF_STATE))
            .put("still_focus_diopters", result.get(CaptureResult.LENS_FOCUS_DISTANCE))
            .put("still_iso", result.get(CaptureResult.SENSOR_SENSITIVITY))
            .put("still_exposure_ns", result.get(CaptureResult.SENSOR_EXPOSURE_TIME)), data))
    }

    private fun <T> call(timeout: Long = 2500, action: (CompletableFuture<T>) -> Unit): T {
        val result = CompletableFuture<T>()
        check(handler.post {
            if (!result.isCancelled) {
                try {
                    check(!closed) { "Study session stopped." }
                    action(result)
                } catch (failure: Exception) {
                    result.completeExceptionally(failure)
                }
            }
        }) { "Study session stopped." }
        return try {
            result.get(timeout, TimeUnit.MILLISECONDS)
        } catch (failure: ExecutionException) {
            throw (failure.cause as? Exception ?: failure)
        } catch (_: TimeoutException) {
            result.cancel(false)
            error("Camera operation timed out.")
        }
    }

    fun status(): CameraReply = call { it.complete(CameraReply(report())) }

    fun preview(): CameraReply {
        val item: Pair<JSONObject, ViewFrame> = call { result ->
            ready()
            requestedPreviewAt = SystemClock.elapsedRealtime()
            fun deliver() {
                if (result.isDone) return
                val frame = viewFrame
                if (frame != null && SystemClock.elapsedRealtime() - frame.at < 450) {
                    result.complete(report() to frame)
                } else if (!closed) handler.postDelayed({ deliver() }, 45)
            }
            deliver()
        }
        val frame = item.second
        val jpeg = ByteArrayOutputStream()
        check(YuvImage(frame.pixels, ImageFormat.NV21, frame.width, frame.height, null)
            .compressToJpeg(Rect(0, 0, frame.width, frame.height), 75, jpeg))
        return CameraReply(item.first, jpeg.toByteArray())
    }

    fun capture(): CameraReply = call(8500) { result ->
        ready()
        check(shot == null && focusLock == null) { "Camera is busy." }
        val current = Shot(result)
        shot = current
        try {
            checkNotNull(session).capture(request(CameraDevice.TEMPLATE_STILL_CAPTURE).build(),
                object : CameraCaptureSession.CaptureCallback() {
                    override fun onCaptureStarted(session: CameraCaptureSession, request: CaptureRequest,
                        timestamp: Long, frameNumber: Long) {
                        if (shot === current) {
                            current.sensorTime = timestamp
                            current.at = SystemClock.elapsedRealtime()
                        }
                    }

                    override fun onCaptureCompleted(session: CameraCaptureSession, request: CaptureRequest,
                        result: TotalCaptureResult) {
                        current.result = result
                        completeShot(current)
                    }

                    override fun onCaptureFailed(session: CameraCaptureSession, request: CaptureRequest,
                        failure: CaptureFailure) {
                        abortShot(current, "Camera2 still capture failed (reason ${failure.reason}).")
                    }

                    override fun onCaptureSequenceAborted(session: CameraCaptureSession, sequenceId: Int) {
                        abortShot(current, "Camera2 aborted the still capture.")
                    }
                }, handler)
        } catch (failure: Exception) {
            shot = null
            throw failure
        }
        handler.postDelayed({ abortShot(current, "Timed out waiting for a new still JPEG.") }, 8000)
    }

    private fun abortShot(current: Shot, message: String) {
        if (shot !== current) return
        shot = null
        current.future.completeExceptionally(IllegalStateException(message))
    }

    fun controls(input: JSONObject): CameraReply = call(5000) { result ->
        ready()
        check(shot == null && focusLock == null) { "Camera is busy." }
        val info = checkNotNull(characteristics)
        val focusAction = input.optString("focus")
        if (focusAction == "lock") {
            check(input.names()?.length() == 5) { "Send focus lock as a separate command." }
            check(info.get(CameraCharacteristics.CONTROL_AF_AVAILABLE_MODES)
                .orEmptyValues().any { it == CaptureRequest.CONTROL_AF_MODE_AUTO ||
                    it == CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_PICTURE }) { "Autofocus is unavailable." }
            controls = controls.copy(focus = null)
            releaseAf()
            repeating()
            val trigger = request(CameraDevice.TEMPLATE_PREVIEW)
            trigger.set(CaptureRequest.CONTROL_AF_TRIGGER, CaptureRequest.CONTROL_AF_TRIGGER_START)
            checkNotNull(session).capture(trigger.build(), metering, handler)
            focusLock = result
            handler.postDelayed({
                if (focusLock === result) {
                    focusLock = null
                    releaseAf()
                    result.completeExceptionally(IllegalStateException("Autofocus lock timed out."))
                }
            }, 3500)
            return@call
        }

        var next = controls
        if (focusAction == "auto") next = next.copy(focus = null, afLocked = false)
        if (input.has("focus_diopters")) {
            val distance = input.getDouble("focus_diopters").toFloat()
            val minimum = info.get(CameraCharacteristics.LENS_INFO_MINIMUM_FOCUS_DISTANCE) ?: 0f
            check(minimum > 0 && distance in 0f..minimum) { "Focus must be 0–$minimum diopters on this camera." }
            next = next.copy(focus = distance, afLocked = false)
        }
        if (input.optBoolean("auto_exposure")) next = next.copy(iso = null, exposure = null, aeLocked = false)
        if (input.has("iso") || input.has("exposure_ns")) {
            val iso = input.getInt("iso")
            val exposure = input.getLong("exposure_ns")
            check(info.get(CameraCharacteristics.REQUEST_AVAILABLE_CAPABILITIES).orEmptyValues()
                .contains(CameraCharacteristics.REQUEST_AVAILABLE_CAPABILITIES_MANUAL_SENSOR) &&
                info.get(CameraCharacteristics.SENSOR_INFO_SENSITIVITY_RANGE)?.contains(iso) == true &&
                info.get(CameraCharacteristics.SENSOR_INFO_EXPOSURE_TIME_RANGE)?.contains(exposure) == true) {
                "Manual ISO or shutter time is unsupported or out of range."
            }
            next = next.copy(iso = iso, exposure = exposure, aeLocked = false)
        }
        if (input.has("exposure_lock")) {
            val lock = input.getBoolean("exposure_lock")
            check(!lock || (info.get(CameraCharacteristics.CONTROL_AE_LOCK_AVAILABLE) == true && next.iso == null)) {
                "Auto-exposure lock is unavailable in this mode."
            }
            next = next.copy(aeLocked = lock)
        }
        if (input.has("ev_steps")) {
            val compensation = input.getInt("ev_steps")
            check(info.get(CameraCharacteristics.CONTROL_AE_COMPENSATION_RANGE)?.contains(compensation) == true) {
                "Exposure compensation is out of range."
            }
            next = next.copy(compensation = compensation)
        }
        if (input.has("awb_mode")) {
            val wb = input.getInt("awb_mode")
            check(wb != CaptureRequest.CONTROL_AWB_MODE_OFF &&
                wb in info.get(CameraCharacteristics.CONTROL_AWB_AVAILABLE_MODES).orEmptyValues()) {
                "White-balance preset is unavailable."
            }
            next = next.copy(whiteBalance = wb, awbLocked = false)
        }
        if (input.has("wb_lock")) {
            val lock = input.getBoolean("wb_lock")
            check(!lock || (info.get(CameraCharacteristics.CONTROL_AWB_LOCK_AVAILABLE) == true &&
                (next.whiteBalance == null || next.whiteBalance == CaptureRequest.CONTROL_AWB_MODE_AUTO))) {
                "Auto white-balance lock is unavailable in this mode."
            }
            next = next.copy(awbLocked = lock)
        }
        if (focusAction == "auto" || (controls.afLocked && !next.afLocked)) releaseAf()
        repeating(next)
        controls = next
        result.complete(CameraReply(report()))
    }

    private fun failed(message: String) {
        health = message
        update(message)
        shot?.let { abortShot(it, message) }
        focusLock?.completeExceptionally(IllegalStateException(message))
        focusLock = null
        session?.close()
        session = null
        device?.close()
        device = null
        latest = null
        view?.close()
        view = null
        still?.close()
        still = null
    }

    override fun close() {
        handler.post {
            closed = true
            failed("Study session stopped.")
            worker.quitSafely()
        }
    }
}
