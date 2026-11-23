package dev.rakshit.focuslock.data

import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.drawable.Drawable

data class InstalledApp(
    val packageName: String,
    val label: String,
    val icon: Drawable?,
)

/**
 * Every app with a launcher entry, minus the ones that must never be blocked,
 * sorted by name. The picker cannot offer what the blocker refuses to block.
 */
fun loadBlockableApps(context: Context): List<InstalledApp> {
    val pm = context.packageManager
    val never = neverBlockPackages(context)
    val launcherIntent = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
    return pm.queryIntentActivities(launcherIntent, 0)
        .asSequence()
        .map { it.activityInfo.applicationInfo }
        .distinctBy { it.packageName }
        .filter { it.packageName !in never }
        .map {
            InstalledApp(
                packageName = it.packageName,
                label = pm.getApplicationLabel(it).toString(),
                icon = runCatching { pm.getApplicationIcon(it) }.getOrNull(),
            )
        }
        .sortedBy { it.label.lowercase() }
        .toList()
}

fun appLabel(context: Context, packageName: String): String {
    val pm = context.packageManager
    return runCatching {
        pm.getApplicationLabel(pm.getApplicationInfo(packageName, 0)).toString()
    }.getOrDefault(packageName)
}

/**
 * The packages this app refuses to block, no matter what is in settings:
 * itself, the system UI, Settings, every home screen, and every dialer so an
 * emergency call is never one blocked screen away.
 */
fun neverBlockPackages(context: Context): Set<String> {
    val pm = context.packageManager
    val never = mutableSetOf(
        context.packageName,
        "com.android.systemui",
        "com.android.settings",
        "com.android.permissioncontroller",
        "com.google.android.permissioncontroller",
    )
    val probes = listOf(
        Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME),
        Intent(Intent.ACTION_DIAL),
    )
    for (probe in probes) {
        pm.queryIntentActivities(probe, PackageManager.MATCH_DEFAULT_ONLY)
            .forEach { never += it.activityInfo.packageName }
    }
    return never
}
