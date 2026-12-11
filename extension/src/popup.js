/**
 * The panel behind the toolbar icon.
 *
 * Three buttons and a line of state. It decides nothing: every button sends
 * a message to the service worker, which owns the rules, and the one that
 * matters cannot unlock anything on its own. Asking puts a question in the
 * floating timer, where a person answers a root prompt. This page is a
 * doorbell.
 *
 * The icon used to trigger a refresh on click with no popup at all. That
 * behaviour is the third button here, because an icon that opens a panel
 * cannot also be a button.
 */

const STATE_KEY = "focusState";
const UNLOCK_SEEN = "focusUnlockSeen";
const UNLOCK_KEY = "focusUnlockKey";

function describe(state, unlock, mine, windowId) {
  if (unlock?.nonce && mine?.nonce === unlock.nonce) {
    return windowId === mine.windowId
      ? ["This window is unlocked.", true]
      : ["Another window is unlocked.", true];
  }
  if (!state || state.kind === "unknown") {
    return ["Focus cannot reach the daemon, so nothing is being blocked.", false];
  }
  if (state.kind === "idle") return ["No session is running.", false];
  if (state.phase !== "focus") return ["On a break. Everything is open.", false];
  const task = state.task ? `"${state.task}"` : "this session";
  return [`Blocking everything except ${task}.`, false];
}

async function render() {
  const stored = await chrome.storage.session.get([STATE_KEY, UNLOCK_SEEN, UNLOCK_KEY]);
  const [{ id: windowId }] = [await chrome.windows.getCurrent()];
  const unlock = stored?.[UNLOCK_SEEN];
  const mine = stored?.[UNLOCK_KEY];
  const [text, unlocked] = describe(stored?.[STATE_KEY], unlock, mine, windowId);

  const line = document.getElementById("state");
  line.textContent = text;
  line.classList.toggle("unlocked", unlocked);
  document.getElementById("lock").hidden = !unlocked;
  document.getElementById("unlock").hidden = unlocked;
  return windowId;
}

function say(text) {
  document.getElementById("said").textContent = text;
}

async function send(message) {
  try {
    return await chrome.runtime.sendMessage(message);
  } catch {
    return { ok: false };
  }
}

const ready = render();

document.getElementById("again").addEventListener("click", async () => {
  say("Asking.");
  await send({ type: "refresh" });
  await render();
  say("");
});

document.getElementById("unlock").addEventListener("click", async (event) => {
  const windowId = await ready;
  event.target.disabled = true;
  const { ok } = await send({ type: "ask-unlock", windowId });
  // Deliberately not "unlocked". Nothing is unlocked yet and saying so here
  // would be the panel claiming something only a password can do.
  say(ok
    ? "Asked. Approve it in the Focus timer, with your fingerprint."
    : "The daemon did not answer, so nothing was asked.");
  event.target.disabled = false;
  await render();
});

document.getElementById("lock").addEventListener("click", async (event) => {
  event.target.disabled = true;
  const { ok } = await send({ type: "lock" });
  say(ok ? "Locked." : "The daemon did not answer.");
  event.target.disabled = false;
  await render();
});
