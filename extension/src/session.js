/**
 * Reading what the daemon says, and deciding when to ask again.
 *
 * This extension never works out which phase is running. It asks, is told the
 * phase and how long is left, and schedules its next ask at the boundary.
 *
 * That is deliberate. The phase arithmetic already exists twice, in
 * desktop/focus/core/plan.py and android/.../core/FocusPlan.kt, and those two
 * are kept in step by a test that pins the same numbers on both sides. A third
 * copy here would be a third thing to keep in step, with nothing checking it,
 * and the same fact written down three times will eventually disagree with
 * itself. Asking costs one request on loopback.
 */

/**
 * The protocol this build speaks, matching PROTOCOL in core/api.py.
 *
 * Two since the effort clock. The extension reads the phase to decide
 * whether to close a tab, and remaining_ms now counts effort rather than
 * time, so an old build against a current daemon would stop blocking early.
 * A mismatch reads as unknown, which leaves tabs alone.
 */
export const PROTOCOL = 2;

/** Chrome will not schedule an alarm sooner than this, so neither will we. */
export const MIN_DELAY_MS = 30_000;

/** How often to ask when nothing is running. */
export const IDLE_DELAY_MS = 60_000;

/**
 * Asked again slightly after a boundary rather than exactly on it, because
 * the daemon has its own tick and a request that lands a moment early is
 * told about the phase that is ending rather than the one beginning.
 */
export const BOUNDARY_GRACE_MS = 1_500;

/**
 * What is known about the session.
 *
 * Three states and not a nullable, because "the daemon has no session" and
 * "the daemon could not be reached" lead to opposite behaviour and a null
 * would make them the same. That conflation has cost this project three
 * separate bugs already, in the phone's block screen, in its HTTP layer, and
 * then in the code that consumed its HTTP layer.
 *
 * Here the two happen to produce the same rules, since both mean block
 * nothing, but they do not produce the same message on the blocked page or
 * the same time to ask again, and a build that cannot tell them apart will
 * eventually be asked to.
 */
export const UNKNOWN = { kind: "unknown" };
export const IDLE = { kind: "idle" };

export function running({ phase, task, domains, urls, remainingMs, phaseIndex, totalPhases }) {
  return {
    kind: "running",
    phase,
    task: task ?? "",
    domains: domains ?? [],
    urls: urls ?? [],
    remainingMs: remainingMs ?? 0,
    phaseIndex: phaseIndex ?? 0,
    totalPhases: totalPhases ?? 0,
  };
}

/**
 * Reads a /session body.
 *
 * Returns UNKNOWN for anything it cannot understand in full, rather than a
 * partially filled state. A half read session would block the wrong sites and
 * look like the feature working.
 */
export function readSession(body) {
  let root;
  try {
    root = JSON.parse(body);
  } catch {
    return UNKNOWN;
  }
  if (root === null || typeof root !== "object" || Array.isArray(root)) return UNKNOWN;
  if (!Number.isInteger(root.protocol) || root.protocol !== PROTOCOL) return UNKNOWN;

  // An explicit null session is the daemon saying there is nothing, which is
  // a different answer from a body this build cannot read.
  if (root.session === null) return IDLE;
  if (typeof root.session !== "object" || root.session === null) return UNKNOWN;

  const phase = root.phase;
  // A session with no phase has finished and the daemon has not cleared it
  // yet. There is nothing to enforce, so it reads as idle.
  if (phase === null || typeof phase !== "object") return IDLE;
  if (typeof phase.kind !== "string" || !phase.kind) return UNKNOWN;

  const sites = root.allowlist?.sites ?? {};
  return running({
    phase: phase.kind,
    task: typeof root.allowlist?.task === "string" ? root.allowlist.task : "",
    domains: Array.isArray(sites.domains) ? sites.domains : [],
    urls: Array.isArray(sites.urls) ? sites.urls : [],
    remainingMs: Number.isFinite(phase.remaining_ms) ? phase.remaining_ms : 0,
    phaseIndex: Number.isInteger(phase.index) ? phase.index : 0,
    totalPhases: Number.isInteger(phase.total) ? phase.total : 0,
  });
}

/**
 * What the daemon says about the unlocked browser window.
 *
 * Read separately from the session, and read from every answer including the
 * ones that mean no session is running, because an unlocked window is a fact
 * about this browser rather than about the session. Keeping it out of the
 * three states above is deliberate too: UNKNOWN and IDLE are shared frozen
 * values, and hanging a changing field off them would be one object quietly
 * shared by every answer.
 *
 * Anything not understood reads as no grant and nobody asking, which is the
 * state in which everything is blocked.
 */
export function readUnlock(body) {
  let root;
  try {
    root = JSON.parse(body);
  } catch {
    return NOTHING_UNLOCKED;
  }
  const raw = root?.unlock;
  if (raw === null || typeof raw !== "object" || Array.isArray(raw)) {
    return NOTHING_UNLOCKED;
  }
  return {
    nonce: typeof raw.nonce === "string" ? raw.nonce : "",
    asked: raw.asked === true,
    askedNonce: typeof raw.asked_nonce === "string" ? raw.asked_nonce : "",
  };
}

export const NOTHING_UNLOCKED = { nonce: "", asked: false, askedNonce: "" };

/**
 * How long to wait before asking again.
 *
 * During a phase, just past its end, so the next answer is about the phase
 * that follows rather than the one closing. Chrome will not schedule sooner
 * than MIN_DELAY_MS, so a phase with less than that left is simply waited
 * out: the rules currently applied are still the right ones until it ends.
 */
export function nextDelayMs(state) {
  if (!state || state.kind !== "running") return IDLE_DELAY_MS;
  const untilBoundary = Math.max(0, state.remainingMs) + BOUNDARY_GRACE_MS;
  return Math.max(MIN_DELAY_MS, untilBoundary);
}

/** What the blocked page says about why it is there. */
export function blockedMessage(state) {
  if (!state || state.kind === "unknown") {
    return "Focus could not reach the daemon, so this is the last rule it was given.";
  }
  if (state.kind === "idle") {
    return "No focus session is running. This block is stale; reload the page.";
  }
  const task = state.task ? `"${state.task}"` : "this session";
  return `Blocked because it is not part of ${task}.`;
}
