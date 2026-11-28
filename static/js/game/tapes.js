// Input tapes run from the bottom-left to the middle (next value nearest the middle);
// output tapes run from the middle to the bottom-right (newest value nearest the middle).
// N tapes of each kind are stacked vertically.

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function show(value) {
  if (typeof value === "string") return `“${value}”`;
  if (typeof value === "boolean") return value ? "true" : "false";
  return String(value);
}

function cell(value, extra = "") {
  const c = el("span", `cell ${extra}`.trim(), show(value));
  c.title = show(value);
  return c;
}

export class Tapes {
  constructor(root, level) {
    this.root = root;
    this.level = level;
  }

  // state: {consumed: [n...], outputs: [[...]...], finished: bool}
  render(state) {
    const { inputs, expected_outputs: expected } = this.level;
    const left = el("div", "tape-side tape-in");
    const right = el("div", "tape-side tape-out");

    if (inputs.length === 0) left.append(el("div", "tape-empty", "no input tapes"));
    inputs.forEach((tape, i) => {
      const row = el("div", "tape-row");
      row.append(el("span", "tape-label", `CT_INPUT_${i + 1}`));
      const track = el("div", "track in");
      const remaining = tape.slice(state.consumed[i] || 0);
      // row-reverse in CSS: the first remaining value sits closest to the middle.
      remaining.forEach((value, j) => track.append(cell(value, j === 0 ? "next" : "")));
      if (remaining.length === 0) track.append(el("span", "track-empty", "empty"));
      row.append(track);
      left.append(row);
    });

    expected.forEach((exp, i) => {
      const actual = state.outputs[i] || [];
      const row = el("div", "tape-row");
      const track = el("div", "track out");
      for (let j = actual.length - 1; j >= 0; j--) {
        let mark = "";
        if (j >= exp.length || !sameValue(actual[j], exp[j])) mark = "bad";
        else if (state.finished) mark = "ok";
        track.append(cell(actual[j], `${mark} ${j === actual.length - 1 ? "newest" : ""}`));
      }
      if (actual.length === 0) track.append(el("span", "track-empty", "waiting for output"));
      row.append(track);
      row.append(el("span", "tape-label", `CT_OUTPUT_${i + 1}`));
      const goal = el("div", "tape-goal");
      goal.append(el("span", "goal-label", "expected"));
      // Same direction as the conveyor above: first expected value furthest right.
      for (let j = exp.length - 1; j >= 0; j--) goal.append(cell(exp[j], "ghost"));
      row.append(goal);
      right.append(row);
    });

    const hub = el("div", "tape-hub");
    hub.append(el("span", "hub-arrow", "▶"));
    this.root.replaceChildren(left, hub, right);
  }
}

export function sameValue(a, b) {
  return typeof a === typeof b && a === b;
}
