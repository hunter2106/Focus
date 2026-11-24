/**
 * The page a blocked navigation lands on.
 *
 * It shows what the session is for rather than what was blocked, which is a
 * choice: the URL is already in the address bar, and the useful information
 * when you have been stopped is what you said you were doing.
 */

import { blockedMessage } from "./session.js";

const STATE_KEY = "focusState";

function formatClock(ms) {
  // Rounds up, so a phase that has just begun shows its full length rather
  // than one second less. Mirrors formatClock in the other two halves.
  const seconds = Math.ceil(Math.max(0, ms) / 1000);
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const rest = seconds % 60;
  const pad = (n) => String(n).padStart(2, "0");
  return hours > 0 ? `${hours}:${pad(minutes)}:${pad(rest)}` : `${minutes}:${pad(rest)}`;
}

async function render() {
  const stored = await chrome.storage.session.get(STATE_KEY);
  const state = stored?.[STATE_KEY] ?? { kind: "unknown" };

  document.getElementById("why").textContent = blockedMessage(state);

  const clock = document.getElementById("clock");
  const phase = document.getElementById("phase");
  if (state.kind === "running") {
    clock.textContent = formatClock(state.remainingMs);
    phase.textContent =
      state.totalPhases > 0
        ? `${state.phase.replace("_", " ")}, phase ${state.phaseIndex} of ${state.totalPhases}`
        : state.phase.replace("_", " ");
  } else {
    clock.textContent = "";
    phase.textContent = "";
  }

  const allowed = [...(state.domains ?? []), ...(state.urls ?? [])];
  const list = document.getElementById("allowed");
  list.replaceChildren(
    ...allowed.map((entry) => {
      const item = document.createElement("li");
      item.textContent = entry;
      return item;
    }),
  );
  document.getElementById("allowedIntro").hidden = allowed.length === 0;
}

document.getElementById("again").addEventListener("click", async () => {
  // Asking the worker rather than the daemon, so there is one place that
  // talks to it and one set of rules derived from one answer.
  await chrome.runtime.sendMessage({ type: "refresh" }).catch(() => {});
  await render();
});

render();
