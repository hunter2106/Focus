package dev.rakshit.focuslock.data

import android.content.Context
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import android.os.Build
import java.net.InetAddress
import kotlin.coroutines.resume
import kotlinx.coroutines.CancellableContinuation
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeoutOrNull

/** A Focus daemon found on the network. */
data class FoundPc(val name: String, val host: String, val port: Int)

/**
 * Finding the PC on the local network, so pairing does not mean typing an
 * address.
 *
 * The daemon advertises itself through avahi as _focus._tcp, and this is the
 * other half of that. It answers with the first service it manages to
 * resolve: there is one PC in this picture, and waiting for a complete list
 * would only make pairing slower.
 *
 * Resolution has two paths because resolveService was deprecated in API 34
 * and this app still supports 31. The newer callback is used where it exists.
 */
object PcDiscovery {

    const val SERVICE_TYPE = "_focus._tcp."

    /**
     * The first Focus daemon on the network, or null.
     *
     * Null covers every way of not finding one, including the local network
     * permission being refused, since none of them is separately actionable
     * here: the answer either way is to let the address be typed in.
     */
    suspend fun find(context: Context, timeoutMs: Long = 6_000): FoundPc? =
        withTimeoutOrNull(timeoutMs) {
            val manager = context.getSystemService(NsdManager::class.java) ?: return@withTimeoutOrNull null
            try {
                discover(manager)
            } catch (error: SecurityException) {
                // The local network permission has not been granted.
                null
            }
        }

    private suspend fun discover(manager: NsdManager): FoundPc? =
        suspendCancellableCoroutine { continuation ->
            val listener = object : NsdManager.DiscoveryListener {
                override fun onStartDiscoveryFailed(type: String?, code: Int) =
                    continuation.finish(null)

                override fun onStopDiscoveryFailed(type: String?, code: Int) = Unit

                override fun onDiscoveryStarted(type: String?) = Unit

                override fun onDiscoveryStopped(type: String?) = Unit

                override fun onServiceFound(info: NsdServiceInfo?) {
                    if (info != null) {
                        resolve(manager, info) { found -> continuation.finish(found) }
                    }
                }

                override fun onServiceLost(info: NsdServiceInfo?) = Unit
            }

            manager.discoverServices(SERVICE_TYPE, NsdManager.PROTOCOL_DNS_SD, listener)
            continuation.invokeOnCancellation {
                runCatching { manager.stopServiceDiscovery(listener) }
            }
        }

    /** Resumes once, and ignores everything after. */
    private fun CancellableContinuation<FoundPc?>.finish(found: FoundPc?) {
        if (isActive) resume(found)
    }

    private fun resolve(
        manager: NsdManager,
        info: NsdServiceInfo,
        onResolved: (FoundPc?) -> Unit,
    ) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            val callback = object : NsdManager.ServiceInfoCallback {
                override fun onServiceInfoCallbackRegistrationFailed(code: Int) = onResolved(null)

                override fun onServiceUpdated(updated: NsdServiceInfo) {
                    runCatching { manager.unregisterServiceInfoCallback(this) }
                    onResolved(updated.toFoundPc())
                }

                override fun onServiceLost() = Unit

                override fun onServiceInfoCallbackUnregistered() = Unit
            }
            manager.registerServiceInfoCallback(info, Runnable::run, callback)
        } else {
            @Suppress("DEPRECATION")
            manager.resolveService(
                info,
                object : NsdManager.ResolveListener {
                    override fun onResolveFailed(failed: NsdServiceInfo?, code: Int) =
                        onResolved(null)

                    override fun onServiceResolved(resolved: NsdServiceInfo?) =
                        onResolved(resolved?.toFoundPc())
                },
            )
        }
    }

    /**
     * The address and port, as an app can actually connect to them.
     *
     * hostAddresses on API 34 and newer, because getHost() is deprecated
     * there and a service can legitimately answer with several addresses: a
     * link local IPv6 one that will not route, and a useful IPv4 one. The
     * first that produces a literal is taken.
     */
    private fun NsdServiceInfo.toFoundPc(): FoundPc? {
        val addresses: List<InetAddress> =
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
                hostAddresses
            } else {
                @Suppress("DEPRECATION")
                listOfNotNull(host)
            }
        val literal = addresses.firstNotNullOfOrNull { it.hostAddress } ?: return null
        val resolvedPort = if (port > 0) port else FocusApi.DEFAULT_PORT
        return FoundPc(name = serviceName.orEmpty(), host = literal, port = resolvedPort)
    }
}
