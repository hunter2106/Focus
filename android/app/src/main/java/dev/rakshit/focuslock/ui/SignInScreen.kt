package dev.rakshit.focuslock.ui

import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import dev.rakshit.focuslock.R

/**
 * The sign in screen, in front of everything.
 *
 * Worth being clear about what this does and does not do, because the
 * two are easy to confuse. It is a door in front of the **interface**.
 * It is not a door in front of the blocking: the accessibility service
 * covers a blocked app whether or not this screen has been got past, and
 * on the PC the daemon holds its cgroup whether or not any window is
 * open. Nothing here is a security boundary, and nothing here should
 * ever be mistaken for one.
 *
 * It also means an account is now needed to see a timer that does not
 * need one. That is a deliberate choice, made knowingly, and the one
 * consequence to keep in mind is that a person whose account cannot be
 * reached cannot reach their own screens either.
 */
@Composable
fun SignInScreen(model: PcViewModel) {
    val context = LocalContext.current

    Column(
        modifier = Modifier
            .fillMaxSize()
            .padding(32.dp),
        verticalArrangement = Arrangement.Center,
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Icon(
            painter = painterResource(R.drawable.ic_account),
            contentDescription = null,
            modifier = Modifier.size(56.dp),
            tint = MaterialTheme.colorScheme.primary,
        )
        Text(
            text = stringResource(R.string.app_name),
            style = MaterialTheme.typography.headlineMedium,
            modifier = Modifier.padding(top = 20.dp),
        )
        Text(
            text = stringResource(R.string.gate_body),
            style = MaterialTheme.typography.bodyMedium,
            textAlign = TextAlign.Center,
            modifier = Modifier.padding(top = 12.dp),
        )
        Button(
            onClick = {
                context.startActivity(
                    Intent(Intent.ACTION_VIEW, Uri.parse(model.accountSignInUrl())),
                )
            },
            modifier = Modifier.padding(top = 28.dp),
        ) {
            Text(stringResource(R.string.account_signin))
        }
        Text(
            text = stringResource(R.string.gate_note),
            style = MaterialTheme.typography.bodySmall,
            textAlign = TextAlign.Center,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.padding(top = 24.dp),
        )
    }
}
