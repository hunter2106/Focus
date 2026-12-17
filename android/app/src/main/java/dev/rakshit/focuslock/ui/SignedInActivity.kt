package dev.rakshit.focuslock.ui

import android.content.Intent
import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.lifecycle.lifecycleScope
import dev.rakshit.focuslock.core.Returned
import dev.rakshit.focuslock.core.readRedirect
import dev.rakshit.focuslock.data.FocusStore
import kotlinx.coroutines.launch

/**
 * The door Google sends you back through.
 *
 * It has no screen of its own: it reads the address it was opened with,
 * stores what it found, and hands over to the app. Translucent and with
 * no history, so what the person sees is the browser closing and the app
 * already signed in, rather than a blank frame in the middle.
 *
 * The decision about what the address means is in [readRedirect], where a
 * test can reach it. This file is the plumbing around it and nothing else.
 */
class SignedInActivity : ComponentActivity() {

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        val came = intent?.data?.toString().orEmpty()

        when (val got = readRedirect(came, System.currentTimeMillis())) {
            is Returned.SignedIn -> lifecycleScope.launch {
                // Stored before the app is opened, so the screen that
                // reads it cannot get there first and show "signed out"
                // for a frame.
                FocusStore(applicationContext).setAccount(got.session)
                openApp()
            }

            is Returned.Refused -> {
                // Said out loud. A sign in that silently does nothing is
                // the same to the user as an app that is broken.
                Toast.makeText(this, got.why, Toast.LENGTH_LONG).show()
                finish()
            }

            Returned.NotOurs -> finish()
        }
    }

    private fun openApp() {
        startActivity(
            Intent(this, MainActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP),
        )
        finish()
    }
}
