package dev.rakshit.focuslock.service

import android.app.admin.DeviceAdminReceiver
import android.content.Context
import android.content.Intent
import dev.rakshit.focuslock.R

/**
 * Being an active device admin is what stops the app being uninstalled on an
 * impulse: Android refuses the uninstall, from Settings and from adb, until
 * the admin is turned off. It requests no policies, because none are needed
 * for that and asking for powers the app does not use would be careless.
 */
class FocusDeviceAdminReceiver : DeviceAdminReceiver() {
    override fun onDisableRequested(context: Context, intent: Intent): CharSequence =
        context.getString(R.string.device_admin_disable_warning)
}
