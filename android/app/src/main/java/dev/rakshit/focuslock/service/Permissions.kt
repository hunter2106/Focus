package dev.rakshit.focuslock.service

import android.annotation.SuppressLint
import android.app.admin.DevicePolicyManager
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.PowerManager
import android.provider.Settings
import androidx.core.app.NotificationManagerCompat

/**
 * This app cannot work without four grants the user has to give by hand, and
 * three of them live on screens Android will not let an app open directly to
 * the right toggle. So the setup screen reports honest status and sends the
 * user to the right place rather than pretending it can do it itself.
 */
object Permissions {

    fun deviceAdminComponent(context: Context) =
        ComponentName(context, FocusDeviceAdminReceiver::class.java)

    fun isAccessibilityEnabled(context: Context): Boolean {
        val expected = ComponentName(context, BlockerAccessibilityService::class.java)
        val enabled = Settings.Secure.getString(
            context.contentResolver,
            Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES,
        ) ?: return false
        return enabled.split(':').any { entry ->
            ComponentName.unflattenFromString(entry) == expected
        }
    }

    fun isDeviceAdminActive(context: Context): Boolean =
        context.getSystemService(DevicePolicyManager::class.java)
            .isAdminActive(deviceAdminComponent(context))

    fun isIgnoringBatteryOptimizations(context: Context): Boolean =
        context.getSystemService(PowerManager::class.java)
            .isIgnoringBatteryOptimizations(context.packageName)

    fun canPostNotifications(context: Context): Boolean =
        NotificationManagerCompat.from(context).areNotificationsEnabled()

    /**
     * Whether the app may reach the PC on the local network.
     *
     * ACCESS_LOCAL_NETWORK is a runtime permission on Android 17, which was
     * read off the device with dumpsys rather than assumed: prot=dangerous.
     * Unlike the other four grants this one is optional. Without it the app
     * enforces its own sessions exactly as before and simply cannot see the
     * PC's, so the setup screen reports it as a feature that is off rather
     * than as something broken.
     */
    fun hasLocalNetworkAccess(context: Context): Boolean =
        context.checkSelfPermission(LOCAL_NETWORK_PERMISSION) == PackageManager.PERMISSION_GRANTED

    /**
     * Named here rather than referenced through Manifest.permission, because
     * the constant only exists in the API 37 stubs and referring to it by
     * name keeps this compiling if the project ever builds against an older
     * platform. The string is what the system checks either way.
     */
    const val LOCAL_NETWORK_PERMISSION = "android.permission.ACCESS_LOCAL_NETWORK"

    fun accessibilitySettingsIntent(): Intent =
        Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)

    fun addDeviceAdminIntent(context: Context): Intent =
        Intent(DevicePolicyManager.ACTION_ADD_DEVICE_ADMIN)
            .putExtra(DevicePolicyManager.EXTRA_DEVICE_ADMIN, deviceAdminComponent(context))
            .putExtra(
                DevicePolicyManager.EXTRA_ADD_EXPLANATION,
                context.getString(dev.rakshit.focuslock.R.string.device_admin_explanation),
            )

    /**
     * Play policy restricts this prompt to apps that genuinely break without
     * it. This one does: Motorola kills the session service with the screen
     * off, and a focus phase that quietly stops blocking is worse than useless.
     * The app is sideloaded, so the policy does not apply, and the warning is
     * suppressed deliberately rather than left to be tidied away later.
     */
    @SuppressLint("BatteryLife")
    fun batteryOptimizationIntent(context: Context): Intent =
        Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS)
            .setData(Uri.fromParts("package", context.packageName, null))

    fun appNotificationSettingsIntent(context: Context): Intent =
        Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
            .putExtra(Settings.EXTRA_APP_PACKAGE, context.packageName)
}
