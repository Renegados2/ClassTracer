// Game screen entry point (templates/levels/play.html).
import { convert, runProgram } from "./api.js";
import { CodeView } from "./codeview.js";
import { Dume } from "./dume.js";
import { Player } from "./player.js";
import { syncIds } from "./program.js";
import { Scene } from "./scene.js";
import { Tapes } from "./tapes.js";
import { Workspace, ZOOM_MAX, ZOOM_MIN } from "./workspace.js";
import { initHelp } from "../help/student.js";
import { createLadder } from "../help/ladder.js"; // help_ladder
import { createPractice } from "./practice.js";

const level = JSON.parse(document.getElementById("game-data").textContent);
const $ = (id) => document.getElementById(id);
const storage = {
  key: (name) => `classtracer:${name}:level:${level.level_id}`,
  get(name, fallback) {
    try {
      const value = localStorage.getItem(this.key(name));
      return value === null ? fallback : JSON.parse(value);
    } catch {
      return fallback;
    }
  },
  set(name, value) {
    localStorage.setItem(this.key(name), JSON.stringify(value));
  },
};

const scene = new Scene({ canvas: $("scene-canvas") });
const tapes = new Tapes($("tapes"), level);
const buttons = {
  play: $("btn-play"),
  step: $("btn-step"),
  reset: $("btn-reset"),
  code: $("btn-code"),
  skip: $("btn-skip"),
  undo: $("btn-undo"),
};
const gameEl = $("game");
const playArea = $("play-area");

let mode = "blocks"; // "blocks" | "code"
let busy = false;
let codeDirty = false; // code edited since it was last turned into blocks
let lines = {}; // block id -> line in the code view
const kicked = []; // undo records of blocks DUM-E kicked out, newest last
const flights = new Set(); // running "block flies away" animations
let lastSummary = ""; // DUM-E's summary of the last run, kept in his bubble during the kick

// --- time actually spent on the level (only while the tab is visible) --------
const clock = {
  spent: 0,
  since: document.visibilityState === "visible" ? performance.now() : null,
  pause() {
    if (this.since !== null) this.spent += performance.now() - this.since;
    this.since = null;
  },
  resume() {
    if (this.since === null) this.since = performance.now();
  },
  take() {
    this.pause();
    const ms = Math.round(this.spent);
    this.spent = 0;
    this.resume();
    return ms;
  },
};
document.addEventListener("visibilitychange", () => (document.visibilityState === "visible" ? clock.resume() : clock.pause()));

// --- components -----------------------------------------------------------------

function highlight(blockId, className) {
  if (mode === "code") codeView.mark(blockId ? lines[blockId] : null, className);
  else workspace.highlight(blockId, className);
}

const player = new Player({
  level,
  onFrame(frame) {
    tapes.render(frame);
    renderVars(frame.vars);
    highlight(frame.block, "active");
    if (!frame.finished) highlight(null, "error");
  },
  onFinish(result) {
    highlight(null, "active");
    const failing = result.failing_block ?? result.error?.block ?? null;
    highlight(failing, "error");
    let text = result.tutor.text;
    // help_ladder: DUM-E's own words for the error (the original is kept, folded, in the panel).
    // Level modes keep their own words (the ladder's are about tapes) but still feed the ladder.
    const ladderText = ladder?.afterRun(result);
    if (!modeUI) text = ladderText || text;
    if (result.progress?.next_url && result.progress.just_unlocked) text += " The next level is unlocked!";
    const loose = workspace.looseCount();
    if (loose) text += ` (${loose} block${loose === 1 ? "" : "s"} not snapped under ▶ start didn't run.)`;
    lastSummary = text;
    dume.say(text, result.tutor.mood);
    if (result.progress?.next_url) showNext(result.progress.next_url);
    practice?.afterRun(result);
    modeUI?.afterRun?.(result);
    if (result.status === "error" || result.status === "failed") {
      flashError();
      // DUM-E only kicks blocks he can see, so not in code view. Not in level modes either:
      // their programs are the teacher's, and kicking a block out would be an edit.
      if (!modeUI && mode === "blocks" && workspace.has(failing)) dume.kick(failing);
    }
    updateButtons();
  },
});

const workspace = new Workspace({
  root: $("workspace"),
  palette: $("palette-items"),
  level,
  onChange(state) {
    storage.set("draft", state);
    invalidate();
  },
});
workspace.onPaletteClick = (type) => {
  if (mode === "code") codeView.insert(level.snippets[type]);
};

// --- play-area zoom: −/100%/+ buttons and Ctrl + wheel; remembered across levels ---
const ZOOM_KEY = "classtracer:zoom";
const ZOOM_STEP = 0.1;
// The buttons may be missing (e.g. a server still serving a cached older play.html):
// then only Ctrl + wheel zooms, and the rest of the game must keep working.
const zoomOut = $("btn-zoom-out");
const zoomIn = $("btn-zoom-in");
const zoomReset = $("btn-zoom-reset");
const zoomButtons = zoomOut && zoomIn && zoomReset;
function applyZoom(value) {
  const z = workspace.setZoom(value);
  if (zoomButtons) {
    const pct = `${Math.round(z * 100)}%`;
    zoomReset.textContent = pct;
    zoomReset.setAttribute("aria-label", `Zoom ${pct}, reset to 100%`);
    zoomOut.disabled = z <= ZOOM_MIN;
    zoomIn.disabled = z >= ZOOM_MAX;
  }
  try { localStorage.setItem(ZOOM_KEY, String(z)); } catch { /* private mode: just don't remember */ }
}
if (zoomButtons) {
  zoomOut.addEventListener("click", () => applyZoom(workspace.zoom - ZOOM_STEP));
  zoomIn.addEventListener("click", () => applyZoom(workspace.zoom + ZOOM_STEP));
  zoomReset.addEventListener("click", () => applyZoom(1));
}
$("workspace").addEventListener("wheel", (e) => {
  if (!e.ctrlKey) return; // plain wheel keeps scrolling the canvas
  e.preventDefault(); // Ctrl + wheel zooms the play area, not the whole page
  applyZoom(workspace.zoom + (e.deltaY < 0 ? ZOOM_STEP : -ZOOM_STEP));
}, { passive: false });
let savedZoom = 1;
try { savedZoom = Number(localStorage.getItem(ZOOM_KEY)) || 1; } catch { /* storage blocked */ }
applyZoom(savedZoom);

const dume = new Dume({ area: playArea, workspace, onKick: kickBlock, onMissionEnd: () => updateButtons() });

// --- the error kick: red flash, the block flies away, undo ------------------------

function flashError() {
  playArea.classList.remove("flash-error");
  void playArea.offsetWidth; // restart the animation
  playArea.classList.add("flash-error");
}
playArea.addEventListener("animationend", (e) => {
  if (e.animationName === "flash-error") playArea.classList.remove("flash-error");
});

function kickBlock(id, direction) {
  // Never re-render the canvas under a drag in progress: wait until it's dropped.
  if (workspace.drag) {
    setTimeout(() => kickBlock(id, direction), 150);
    return;
  }
  const blockEl = workspace.blockElement(id);
  if (!blockEl) return;
  const rect = blockEl.getBoundingClientRect();
  const ghost = blockEl.cloneNode(true);
  ghost.classList.remove("error", "active");
  ghost.classList.add("kicked");
  Object.assign(ghost.style, { left: `${rect.left}px`, top: `${rect.top}px`, width: `${rect.width}px` });
  ghost.setAttribute("aria-hidden", "true");
  document.body.append(ghost);

  const record = workspace.kickOut(id);
  if (record) kicked.push(record);
  const d = direction;
  const flight = ghost.animate(
    [
      { transform: "translate(0, 0) rotate(0deg)", opacity: 1 },
      { transform: `translate(${d * 160}px, -110px) rotate(${d * 160}deg)`, opacity: 1, offset: 0.35 },
      { transform: `translate(${d * 520}px, 320px) rotate(${d * 540}deg)`, opacity: 0 },
    ],
    { duration: 950, easing: "cubic-bezier(.25,.6,.5,1)" },
  );
  flights.add(flight);
  const done = () => {
    flights.delete(flight);
    ghost.remove();
    updateButtons();
  };
  flight.onfinish = done;
  flight.oncancel = done;
  dume.say(`${lastSummary} I kicked that block out: ↶ Undo kick puts it back.`.trim(), "worried");
  updateButtons();
}

function skipAnimations() {
  dume.skip();
  for (const flight of [...flights]) flight.finish();
  updateButtons();
}

buttons.skip.addEventListener("click", skipAnimations);
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && (dume.busy || flights.size)) skipAnimations();
});

buttons.undo.addEventListener("click", () => {
  const record = kicked.pop();
  if (!record) return;
  skipAnimations();
  const id = workspace.restore(record);
  const back = workspace.blockElement(id);
  back?.classList.add("restored");
  back?.scrollIntoView({ block: "nearest", inline: "nearest" });
  dume.say("Okay, I put it back.", "neutral");
  updateButtons();
});

const codeView = new CodeView($("codeview"), {
  onInput(code) {
    codeDirty = true;
    storage.set("code", code);
    codeView.clearError();
    invalidate();
  },
});

function invalidate() {
  if (player.loaded) {
    player.clear();
    highlight(null, "error");
  }
  updateButtons();
}

function showNext(url) {
  const link = $("next-link");
  link.href = url;
  link.hidden = false;
  link.classList.add("unlocked");
}

function renderVars(vars) {
  const list = $("vars");
  const entries = Object.entries(vars || {});
  list.replaceChildren();
  if (entries.length === 0) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "none yet";
    list.append(empty);
  }
  for (const [name, value] of entries) {
    const dt = document.createElement("dt");
    const dd = document.createElement("dd");
    dt.textContent = name;
    dd.textContent = typeof value === "string" ? `“${value}”` : String(value);
    list.append(dt, dd);
  }
}

function updateButtons() {
  buttons.play.textContent = player.playing ? "⏸ Pause" : "▶ Play";
  buttons.play.disabled = busy;
  buttons.step.disabled = busy || player.playing;
  buttons.reset.disabled = busy;
  buttons.code.disabled = busy || player.playing;
  buttons.skip.hidden = !(dume.busy || flights.size);
  buttons.undo.hidden = kicked.length === 0;
  buttons.undo.disabled = busy || player.playing;
  buttons.code.setAttribute("aria-pressed", String(mode === "code"));
  buttons.code.title = mode === "code" ? "Back to blocks" : "Show and edit your program as Python";
}

// --- switching views -------------------------------------------------------------

function setMode(next) {
  mode = next;
  storage.set("mode", mode);
  gameEl.classList.toggle("mode-code", mode === "code");
  $("workspace").hidden = mode === "code";
  $("codeview").hidden = mode !== "code";
  dume.park(mode === "code");
  workspace.highlight(null, "active");
  workspace.highlight(null, "error");
  codeView.mark(null, "active");
  updateButtons();
}

async function withBusy(task) {
  busy = true;
  updateButtons();
  try {
    return await task();
  } catch (error) {
    dume.say(`I couldn't reach the server: ${error.message}`, "worried");
    return false;
  } finally {
    busy = false;
    updateButtons();
  }
}

async function showCode() {
  skipAnimations();
  const response = await convert(level.convert_url, { to: "python", program: workspace.program });
  codeView.setCode(response.code);
  storage.set("code", response.code);
  lines = response.lines;
  codeDirty = false;
  setMode("code");
  const loose = workspace.looseCount();
  if (loose) dume.say(`This is the program under ▶ start. ${loose} loose block${loose === 1 ? " stays" : "s stay"} in the blocks view.`, "neutral");
  return true;
}

// Turn the code into blocks. On failure: explain, highlight the line, stay in code view.
async function syncFromCode() {
  if (!codeDirty) return true;
  const response = await convert(level.convert_url, { to: "blocks", code: codeView.value });
  if (response.error) {
    const { message, line } = response.error;
    codeView.showError(message, line);
    dume.say(`I can't turn this into blocks${line ? ` (line ${line})` : ""}: ${message}.`, "worried");
    return false;
  }
  syncIds(response.program);
  workspace.setProgram(response.program); // loose blocks stay where they were
  // The new program has new ids, so a kicked block's old parent/index no longer means
  // anything: undo puts those back as loose blocks where they stood.
  for (const record of kicked) record.kind = "loose-only";
  storage.set("draft", workspace.state);
  lines = response.lines;
  codeDirty = false;
  codeView.clearError();
  return true;
}

buttons.code.addEventListener("click", () =>
  withBusy(async () => {
    player.rewind();
    if (mode === "blocks") return showCode();
    if (!(await syncFromCode())) return false;
    setMode("blocks");
    dume.say("Back to blocks!", "neutral");
    return true;
  }),
);

// --- running -----------------------------------------------------------------------

async function ensureResult() {
  if (player.loaded) return true;
  return withBusy(async () => {
    if (mode === "code" && !(await syncFromCode())) return false;
    dume.say("Let me run that…", "thinking");
    const payload = { program: workspace.program, layout: workspace.layout, view: mode, elapsed_ms: clock.take() };
    if (mode === "code") payload.code = codeView.value;
    if (modeUI) Object.assign(payload, modeUI.payload()); // level modes: the mode's own answer
    player.load(await runProgram(level.run_url, payload));
    return true;
  });
}

buttons.play.addEventListener("click", async () => {
  if (player.playing) {
    player.stop();
    updateButtons();
    return;
  }
  // Finish a running kick first: it changes the program, so the old result is stale.
  skipAnimations();
  if (!(await ensureResult())) return;
  if (player.finished) player.rewind();
  dume.say("Running…", "thinking");
  player.play(updateButtons);
  updateButtons();
});

buttons.step.addEventListener("click", async () => {
  skipAnimations();
  if (!(await ensureResult())) return;
  if (player.finished) player.rewind();
  player.step();
  updateButtons();
});

buttons.reset.addEventListener("click", () => {
  player.rewind();
  highlight(null, "error");
  dume.say(intro(), "neutral");
  updateButtons();
});

$("speed").addEventListener("input", (e) => {
  player.delay = 650 - Number(e.target.value) * 60; // 590ms .. 50ms
});

function intro() {
  if (modeUI) return level.mode.config.prompt || `Hi, I'm DUM-E! This level is “${level.mode.label}”.`;
  const ins = level.inputs.length;
  const outs = level.expected_outputs.length;
  return `Hi, I'm DUM-E! Read from ${ins} input tape${ins === 1 ? "" : "s"} and fill ${outs} output tape${outs === 1 ? "" : "s"} to match what's expected.`;
}

// --- start-up ----------------------------------------------------------------------

// --- level modes (begin): the mode's student UI component (apps/levels/modes) ---
// The default mode has none: the block editor alone. A mode may show a snippet, always fresh
// (not the saved draft); the </> toggle shows it as Python like any program.
const snippet = Array.isArray(level.mode?.snippet) ? level.mode.snippet : null;
const modeUI = level.mode?.ui
  ? (await import(level.mode.ui)).mount({
      root: $("mode-panel"),
      config: level.mode.config,
      say: (text, mood) => dume.say(text, mood),
      onChange: () => invalidate(),
    })
  : null;
// --- level modes (end) ---

try {
  const draft = snippet ? { program: structuredClone(snippet) } : storage.get("draft", []); // a workspace state, or a bare program from older drafts
  workspace.setState(draft);
  syncIds(workspace.program);
  for (const stack of workspace.state.loose) syncIds(stack.blocks);
} catch {
  workspace.setState([]);
  storage.set("draft", workspace.state);
}
const savedCode = storage.get("code", null);
if (!snippet && storage.get("mode", "blocks") === "code" && typeof savedCode === "string") {
  codeView.setCode(savedCode);
  codeDirty = true; // turned into blocks on the next run or toggle
  setMode("code");
} else {
  setMode("blocks");
}
player.clear();
dume.say(level.description || intro(), "neutral");
updateButtons();

// Practice rounds and stars: the program it runs is the current one, turned into blocks first.
const practice = createPractice({
  root: $("practice"),
  urls: level.practice,
  say: (text, mood) => dume.say(text, mood),
  getProgram: () =>
    withBusy(async () => {
      if (mode === "code" && !(await syncFromCode())) return null;
      return workspace.program;
    }),
});

// --- help_ladder (begin): handwritten error messages → hint → teacher (students only) ---
const ladder = level.help
  ? createLadder({
      levelId: level.level_id,
      say: (text, mood) => dume.say(text, mood),
      describeBlock: (id) => {
        const node = workspace.findNode(id);
        return node ? workspace.label(node.type) : "";
      },
      looseCount: () => workspace.looseCount(),
      mount: $("scene"),
      before: $("help-chat"),
      hotspot: $("btn-help"),
    })
  : null;
// --- help_ladder (end) ---

if (level.help) {
  initHelp({ say: (text, mood) => dume.say(text, mood), scene, help: level.help, hotspot: $("btn-help"), panelEl: $("help-chat") });
}
