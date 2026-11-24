package dev.rakshit.focuslock.data

import android.content.Context
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import android.os.Build
import android.os.ext.SdkExtensions
import android.util.Log
import dev.rakshit.focuslock.core.AddressCandidate
import dev.rakshit.focuslock.core.preferredAddress
import java.net.Inet4Address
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
 * The daemon advertises itself through avahi as _focus._tcp and this is the
 * other half. It answers with the first service it manages to resolve to an
 * actual address: there is one PC in this picture, and waiting for a complete
 * list would only make pairing slower.
 *
 * Two mistakes were found here by looking at `dumpsys servicediscovery` on
 * the phone rather than by reasoning, and both are worth knowing because
 * neither produced an error.
 *
 * A resolved service does not arrive with its addresses filled in. The first
 * onServiceUpdated can carry none, and the first version took it, found no
 * address, and reported the PC as missing while discovery had in fact found
 * it. Updates are now ignored until one has an address.
 *
 * And discovery was only stopped when the coroutine was cancelled, never when
 * it succeeded, so every successful search left a listener running. Five were
 * registered and still querying by the time this was looked at.
 *
 * A third came from lint rather than the device: ServiceInfoCallback needs
 * version 7 of the Tiramisu extensions SDK, not merely API 34, so an
 * SDK_INT check is not a sufficient guard for it. Devices exist on API 34
 * without that extension.
 */
object PcDiscovery {

    const val SERVICE_TYPE = "_focus._tcp."
    private const val TAG = "FocusDiscovery"

    /**
     * The first Focus daemon on the network, or null.
     *
     * Null covers every way of not finding one, including the local network
     * permission being refused. The reasons are logged under [TAG] rather
     * than returned, because none of them is separately actionable here: the
     * answer either way is to let the address be typed in. Finding out which
     * one it was should not need a rebuild, though, which is why they are
     * logged at all.
     */
    suspend fun find(context: Context, timeoutMs: Long = 8_000): FoundPc? {
        val manager = context.getSystemService(NsdManager::class.java)
        if (manager == null) {
            Log.w(TAG, "no NsdManager on this device")
            return null
        }
        val found = withTimeoutOrNull(timeoutMs) {
            try {
                discover(manager)
            } catch (error: SecurityException) {
                Log.w(TAG, "discovery refused, local network permission missing", error)
                null
            }
        }
        if (found == null) Log.w(TAG, "no PC resolved within ${timeoutMs}ms")
        return found
    }

    private suspend fun discover(manager: NsdManager): FoundPc? =
        suspendCancellableCoroutine { continuation ->
            // How to take down each resolver, rather than the resolvers
            // themselves, so the extension gated callback type is never named
            // outside the branch that checks for it. Guarded because these
            // arrive on binder threads.
            val teardown = mutableListOf<() -> Unit>()
            var listener: NsdManager.DiscoveryListener? = null

            fun cleanUp() {
                synchronized(teardown) {
                    teardown.forEach { runCatching(it) }
                    teardown.clear()
                }
                listener?.let { runCatching { manager.stopServiceDiscovery(it) } }
            }

            listener = object : NsdManager.DiscoveryListener {
                override fun onStartDiscoveryFailed(type: String?, code: Int) {
                    Log.w(TAG, "could not start discovery for $type, error $code")
                    continuation.finish(null)
                }

                override fun onStopDiscoveryFailed(type: String?, code: Int) = Unit

                override fun onDiscoveryStarted(type: String?) {
                    Log.d(TAG, "discovery started for $type")
                }

                override fun onDiscoveryStopped(type: String?) = Unit

                override fun onServiceFound(info: NsdServiceInfo?) {
                    if (info == null) return
                    Log.d(TAG, "found ${info.serviceName}, resolving")
                    resolve(manager, info, teardown) { found ->
                        if (found == null) {
                            // Another record may still resolve, so this is not
                            // the end of the search.
                            Log.d(TAG, "could not resolve ${info.serviceName}")
                            return@resolve
                        }
                        Log.d(TAG, "resolved ${found.name} at ${found.host}:${found.port}")
                        cleanUp()
                        continuation.finish(found)
                    }
                }

                override fun onServiceLost(info: NsdServiceInfo?) = Unit
            }

            manager.discoverServices(SERVICE_TYPE, NsdManager.PROTOCOL_DNS_SD, listener)
            continuation.invokeOnCancellation { cleanUp() }
        }

    /** Resumes once, and ignores everything after. */
    private fun CancellableContinuation<FoundPc?>.finish(found: FoundPc?) {
        if (isActive) resume(found)
    }

    private fun resolve(
        manager: NsdManager,
        info: NsdServiceInfo,
        teardown: MutableList<() -> Unit>,
        onResolved: (FoundPc?) -> Unit,
    ) {
        // An extension check rather than an SDK_INT one, and written inline
        // because that is the form lint recognises as a guard.
        // ServiceInfoCallback arrived in version 7 of the Tiramisu extensions
        // SDK, which an API 34 device can legitimately lack.
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            SdkExtensions.getExtensionVersion(Build.VERSION_CODES.TIRAMISU) >= 7
        ) {
            val callback = object : NsdManager.ServiceInfoCallback {
                override fun onServiceInfoCallbackRegistrationFailed(code: Int) {
                    Log.w(TAG, "could not watch ${info.serviceName}, error $code")
                    onResolved(null)
                }

                override fun onServiceUpdated(updated: NsdServiceInfo) {
                    // The first update often carries no address at all. Taking
                    // it and giving up is what made a PC that had been found
                    // report as missing.
                    val found = updated.toFoundPc()
                    if (found == null) {
                        Log.d(TAG, "${updated.serviceName} has no address yet, waiting")
                        return
                    }
                    runCatching { manager.unregisterServiceInfoCallback(this) }
                    onResolved(found)
                }

                override fun onServiceLost() = Unit

                override fun onServiceInfoCallbackUnregistered() = Unit
            }
            synchronized(teardown) {
                teardown.add { manager.unregisterServiceInfoCallback(callback) }
            }
            manager.registerServiceInfoCallback(info, Runnable::run, callback)
        } else {
            @Suppress("DEPRECATION")
            manager.resolveService(
                info,
                object : NsdManager.ResolveListener {
                    override fun onResolveFailed(failed: NsdServiceInfo?, code: Int) {
                        Log.w(TAG, "resolve failed for ${info.serviceName}, error $code")
                        onResolved(null)
                    }

                    override fun onServiceResolved(resolved: NsdServiceInfo?) =
                        onResolved(resolved?.toFoundPc())
                },
            )
        }
    }

    /**
     * The address and port, as an app can actually connect to them, or null
     * while the service has no address yet.
     *
     * hostAddresses on API 34 and newer, because getHost() is deprecated
     * there and a service legitimately answers with several: a link local
     * IPv6 address that will not route, and a useful IPv4 one. Loopback is
     * skipped, since avahi advertises on lo as well and 127.0.0.1 means this
     * phone rather than the PC.
     */
    private fun NsdServiceInfo.toFoundPc(): FoundPc? {
        val addresses: List<InetAddress> =
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
                hostAddresses
            } else {
                @Suppress("DEPRECATION")
                listOfNotNull(host)
            }
        // Which address to try is a decision, so it is made by a pure
        // function with the awkward cases written down rather than by taking
        // whichever one happens to come first.
        val literal = preferredAddress(
            addresses.map { address ->
                AddressCandidate(
                    literal = address.hostAddress.orEmpty(),
                    isIpv4 = address is Inet4Address,
                    isLoopback = address.isLoopbackAddress,
                    isLinkLocal = address.isLinkLocalAddress,
                    isAnyLocal = address.isAnyLocalAddress,
                )
            },
        ) ?: return null
        val resolvedPort = if (port > 0) port else FocusApi.DEFAULT_PORT
        return FoundPc(name = serviceName.orEmpty(), host = literal, port = resolvedPort)
    }
}
