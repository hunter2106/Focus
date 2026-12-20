package dev.rakshit.focuslock.ui

import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import dev.rakshit.focuslock.R

/**
 * The account, in the corner every app keeps it in.
 *
 * It lives in the bar rather than down in the PC tab because that is
 * where people look for it, and because a control buried three screens
 * from the top is one most people never find. What it must not become is
 * a door: the timer, the blocking and both local ways to the PC all work
 * with no account at all, and the only thing behind this is the relay.
 * So it is here, and it is never in the way.
 */
@Composable
fun AccountBadge(model: PcViewModel) {
    val state by model.state.collectAsStateWithLifecycle()
    val account = state.account
    val context = LocalContext.current
    var open by remember { mutableStateOf(false) }

    Box {
        IconButton(onClick = {
            // Signed out there is nothing to show a menu of, so the tap
            // is the action rather than a step towards it.
            if (account == null) {
                context.startActivity(
                    Intent(Intent.ACTION_VIEW, Uri.parse(model.accountSignInUrl())),
                )
            } else {
                open = true
            }
        }) {
            if (account == null) {
                Icon(
                    painter = painterResource(R.drawable.ic_account),
                    contentDescription = stringResource(R.string.account_signin),
                )
            } else {
                Initial(account.email)
            }
        }

        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            Text(
                text = stringResource(R.string.account_label),
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(start = 16.dp, end = 16.dp, top = 8.dp),
            )
            Text(
                text = account?.email?.ifBlank { null }
                    ?: stringResource(R.string.account_unnamed),
                style = MaterialTheme.typography.bodyMedium,
                modifier = Modifier.padding(start = 16.dp, end = 16.dp, bottom = 8.dp),
            )
            HorizontalDivider()
            DropdownMenuItem(
                text = { Text(stringResource(R.string.account_signout)) },
                onClick = {
                    open = false
                    model.signOut()
                },
            )
        }
    }
}

/**
 * The first letter of the address, in a ring.
 *
 * A bar has room for one character, and a whole address in a title bar
 * is the thing it was pointed out for. The rest is in the menu, which is
 * where somebody checking which account they are on would look.
 */
@Composable
private fun Initial(email: String) {
    Box(
        modifier = Modifier
            .size(28.dp)
            .clip(CircleShape)
            .background(MaterialTheme.colorScheme.primaryContainer),
        contentAlignment = Alignment.Center,
    ) {
        Text(
            text = email.take(1).uppercase().ifBlank { "?" },
            style = MaterialTheme.typography.labelLarge,
            fontWeight = FontWeight.Bold,
            color = MaterialTheme.colorScheme.onPrimaryContainer,
        )
    }
}
