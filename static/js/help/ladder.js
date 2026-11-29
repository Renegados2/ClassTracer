// Game screen, student side: the hint ladder (apps/help_ladder).
//
// 1. After a failed run DUM-E says a handwritten message for its ErrorType (ca/es/en), right
//    away, so it shows with the kick. The original error stays available, folded.
// 2. The server counts same-kind failures from the recorded Attempts. After N it offers
//    "ask for a hint": the teacher's hint, else an AI hint (AI_ENABLED), else none.
// 3. No hint, or still failing after one → "ask your teacher" = the existing HelpRequest
//    flow (the teacher hotspot). Hints never change the grade.
//
// textContent only: hints and error messages are never parsed as HTML.

import { getJSON, postJSON } from "./net.js";

const CONFIG_URL = (levelId) => `/ladder/levels/${levelId}/`; // apps/help_ladder/urls.py, mounted at /ladder/
const TAPE = /\bCT_(?:INPUT|OUTPUT)_\d+\b/;
const FIELD = /\{(\w+)\}/g;

const fill = (template, values) => template.replace(FIELD, (all, name) => (name in values ? values[name] : all));

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function loadStyles() {
  const href = new URL("../../css/help_ladder.css", import.meta.url).href;
  if ([...document.styleSheets].some((s) => s.href === href)) return;
  const link = el("link");
  link.rel = "stylesheet";
  link.href = href;
  document.head.append(link);
}

// Mirrors contracts/diagnosis.py::error_type_for (the server's count is what matters).
function errorTypeOf(result, engineErrors, looseCount) {
  const error = result.error || {};
  switch (result.status) {
    case "passed":
      return null;
    case "failed":
      return "wrong_output";
    case "empty_program":
      return looseCount > 0 ? "unconnected_blocks" : "empty_program";
    case "invalid_program": {
      const texts = [String(error.message || ""), ...(error.details || []).map(String)];
      return texts.some((t) => t.includes("slot") && t.includes("is empty")) ? "unconnected_blocks" : "invalid_program";
    }
    case "step_limit":
      return "infinite_loop";
    case "timeout":
      return "timeout";
    default:
      return engineErrors[error.type] || "runtime_error";
  }
}

function tapeOf(result) {
  if (result.status === "failed") {
    const tape = (result.tapes?.outputs || []).find((t) => !t.matches);
    return tape ? tape.name : "";
  }
  const match = String(result.error?.message || "").match(TAPE);
  return match ? match[0] : "";
}

// say(text, mood): DUM-E talks. describeBlock(id) -> the block's label, or "".
// looseCount() -> loose stacks on the canvas. mount: element the panel goes in (before
// `before`, if given). hotspot: the teacher button that starts a HelpRequest.
export function createLadder({ levelId, say, describeBlock, looseCount = () => 0, mount, before = null, hotspot }) {
  let config = null; // {lang, messages: {ui, errors}, engine_errors, urls, state}
  let busy = false;
  loadStyles();

  const panel = el("section", "help-ladder");
  panel.hidden = true;
  panel.setAttribute("aria-live", "polite");
  const original = el("details", "ladder-original");
  const originalLabel = el("summary");
  const originalText = el("p", "ladder-original-text");
  original.append(originalLabel, originalText);
  const hintBox = el("div", "ladder-hint");
  hintBox.hidden = true;
  const hintSource = el("p", "ladder-hint-source");
  const hintText = el("p", "ladder-hint-text");
  hintBox.append(hintSource, hintText);
  const note = el("p", "ladder-note");
  note.hidden = true;
  const actions = el("div", "ladder-actions");
  const hintButton = el("button", "ladder-ask-hint");
  hintButton.type = "button";
  hintButton.hidden = true;
  const teacherButton = el("button", "ladder-ask-teacher secondary");
  teacherButton.type = "button";
  teacherButton.hidden = true;
  actions.append(hintButton, teacherButton);
  panel.append(original, hintBox, note, actions);
  if (mount) mount.insertBefore(panel, before && before.parentNode === mount ? before : null);

  const ui = (key) => config?.messages.ui[key] || "";

  function applyState(state) {
    if (!state) return;
    config.state = state;
    hintButton.hidden = !state.hint_available;
    teacherButton.hidden = !state.suggest_teacher || !hotspot;
    note.textContent = state.hint_used ? ui("still_failing") : ui("no_hint");
    note.hidden = !state.suggest_teacher;
  }

  function reset() {
    panel.hidden = true;
    original.open = false;
    hintBox.hidden = true;
    note.hidden = true;
    hintButton.hidden = true;
    teacherButton.hidden = true;
  }

  async function observe() {
    if (!config) return;
    const response = await postJSON(config.urls.observe);
    if (response.ok) applyState(response.data.state);
  }

  hintButton.addEventListener("click", async () => {
    if (busy || !config) return;
    busy = true;
    hintButton.disabled = true;
    const response = await postJSON(config.urls.hint);
    busy = false;
    hintButton.disabled = false;
    if (response.ok) {
      const { hint, state } = response.data;
      hintSource.textContent = hint.source === "teacher" ? ui("hint_from_teacher") : ui("hint_from_dume");
      hintText.textContent = hint.text;
      hintBox.hidden = false;
      note.hidden = true;
      say(hint.text, "happy");
      applyState(state);
    } else {
      applyState(response.data.state);
      if (!response.data.state) {
        note.textContent = ui("hint_error");
        note.hidden = false;
      }
    }
  });

  teacherButton.addEventListener("click", () => hotspot?.click()); // the existing HelpRequest flow

  getJSON(CONFIG_URL(levelId)).then((response) => {
    if (!response.ok) return; // no ladder: DUM-E keeps the engine's own summary
    config = response.data;
    originalLabel.textContent = ui("original_error");
    hintButton.textContent = ui("hint_button");
    teacherButton.textContent = ui("ask_teacher");
  });

  return {
    // Call when a run finishes. Returns DUM-E's message for a failure (null if it passed,
    // or if the messages haven't loaded yet), and updates the panel.
    afterRun(result) {
      if (!config) return null;
      const errorType = errorTypeOf(result, config.engine_errors, looseCount());
      observe();
      if (!errorType) {
        reset();
        return null;
      }
      const blockId = result.error?.block ?? result.failing_block ?? null;
      const label = blockId ? describeBlock(blockId) : "";
      const values = {
        tape: tapeOf(result) || ui("tape_fallback"),
        step: String(result.steps ?? 0),
        block: label ? fill(ui("block_name"), { label }) : ui("block_fallback"),
      };
      const template = config.messages.errors[errorType];
      originalText.textContent = result.tutor?.text || result.error?.message || errorType;
      panel.hidden = false;
      return template ? fill(template, values) : null;
    },
  };
}
