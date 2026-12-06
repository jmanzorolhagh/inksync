package org.inksync.companion

import org.json.JSONObject
import java.io.BufferedInputStream
import java.io.BufferedOutputStream
import java.io.DataInputStream
import java.io.DataOutputStream
import java.io.EOFException
import java.io.IOException
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import java.security.MessageDigest
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Semaphore
import kotlin.concurrent.thread

internal class UsbServer(private val key: String, private val camera: StudyCamera) : AutoCloseable {
    private val server = ServerSocket().apply {
        reuseAddress = true
        bind(InetSocketAddress(InetAddress.getByName("127.0.0.1"), 38751), 4)
    }
    private val clients = ConcurrentHashMap.newKeySet<Socket>()
    private val slots = Semaphore(3)
    private val acceptor = thread(name = "InkSync USB") {
        while (!server.isClosed) {
            val socket = try { server.accept() } catch (_: IOException) { break }
            if (!slots.tryAcquire()) {
                socket.close()
                continue
            }
            clients.add(socket)
            if (server.isClosed) {
                clients.remove(socket)
                slots.release()
                socket.close()
                break
            }
            thread(name = "InkSync USB client") {
                try {
                    socket.use { handle(it) }
                } catch (_: Exception) {
                    // Disconnects and malformed requests terminate this connection.
                } finally {
                    clients.remove(socket)
                    slots.release()
                }
            }
        }
    }

    private fun handle(socket: Socket) {
        socket.soTimeout = 120_000
        socket.tcpNoDelay = true
        val source = DataInputStream(BufferedInputStream(socket.getInputStream()))
        val output = DataOutputStream(BufferedOutputStream(socket.getOutputStream()))
        while (!socket.isClosed) {
            val size = try { source.readInt() } catch (_: EOFException) { return }
            if (size !in 1..8192) return
            val request = JSONObject(ByteArray(size).also { source.readFully(it) }.toString(Charsets.UTF_8))
            val id = request.optString("id")
            if (!id.matches(Regex("[0-9a-f]{32}"))) return
            val response = JSONObject().put("v", 1).put("id", id)
            val authenticated = request.optInt("v") == 1 &&
                MessageDigest.isEqual(key.toByteArray(), request.optString("token").toByteArray())
            var payload: ByteArray? = null
            try {
                check(authenticated) { "Pairing key or protocol version does not match." }
                val reply = when (request.getString("op")) {
                    "status" -> camera.status()
                    "preview" -> camera.preview()
                    "capture" -> camera.capture()
                    "controls" -> camera.controls(request)
                    else -> error("Unknown camera operation.")
                }
                reply.meta.keys().forEach { response.put(it, reply.meta.get(it)) }
                payload = reply.data
                response.put("ok", true)
            } catch (failure: Exception) {
                response.put("ok", false).put("error", failure.message ?: "Camera request failed.")
            }
            response.put("bytes", payload?.size ?: 0)
            val header = response.toString().toByteArray(Charsets.UTF_8)
            if (header.size > 8192) return
            output.writeInt(header.size)
            output.write(header)
            if (payload != null) output.write(payload)
            output.flush()
            if (!authenticated) return
        }
    }

    override fun close() {
        server.close()
        clients.forEach { runCatching { it.close() } }
    }
}
