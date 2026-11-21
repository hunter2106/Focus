package dev.rakshit.focuslock.ui

import androidx.activity.ComponentActivity
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.material3.dynamicLightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.platform.LocalContext

/**
 * Material You, taken from the system wallpaper. minSdk is 31, so dynamic
 * colour is always available and there is no static palette to keep in step
 * with it.
 */
@Composable
fun FocusLockTheme(content: @Composable () -> Unit) {
    val context = LocalContext.current
    val dark = isSystemInDarkTheme()
    val colorScheme = if (dark) {
        dynamicDarkColorScheme(context)
    } else {
        dynamicLightColorScheme(context)
    }
    MaterialTheme(colorScheme = colorScheme, content = content)
}

/** The window itself, so the status bar area is not a different colour. */
fun ComponentActivity.applyEdgeToEdge() {
    enableEdgeToEdge()
}
