package dev.rakshit.focuslock.service

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/** Wakes the service at a phase boundary. It recomputes rather than counts. */
class PhaseAlarmReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent?) {
        FocusService.refresh(context)
    }
}
