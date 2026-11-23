package dev.rakshit.focuslock.service

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/**
 * A session has to survive a reboot, or rebooting would be the way out of
 * every focus phase. The service stops itself immediately if no session is
 * stored, so this is cheap when there is nothing to restore.
 */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent?) {
        when (intent?.action) {
            Intent.ACTION_BOOT_COMPLETED,
            Intent.ACTION_MY_PACKAGE_REPLACED,
            -> FocusService.refresh(context)
        }
    }
}
