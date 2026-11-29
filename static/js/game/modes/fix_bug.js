// Student UI of the "fix_bug" level mode (apps/levels/modes/fix_bug.py).
// Contract: see modes/dummy.js. The program itself is the workspace's (main.js posts it);
// this panel explains the bug type, marks what may change, and lists the test cases.
// textContent only: config values are never parsed as HTML.

const show = (tape) => (tape.length ? tape.map((v) => (typeof v === "string" ? `“${v}”` : String(v))).join(", ") : "–");
const tapes = (list) => list.map(show).join(" | ") || "–";

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

export function mount({ root, config }) {
  root.replaceChildren();
  root.classList.add("mode-fix-bug");

  root.append(el("p", `🐞 Bug to fix: ${config.bug_label}`, "mode-prompt"));
  const where = config.editable.map((e) => `line ${e.line}${e.slot ? ` (${e.slot})` : ""}`).join(", ");
  root.append(el("p", `You may only change the highlighted blocks: ${where} in the Python view. Changes anywhere else are rejected.`, "mode-hint"));

  // Highlight editable blocks. A stylesheet (not classes) survives the workspace re-rendering.
  const style = document.createElement("style");
  style.textContent = config.editable
    .map((e) => `.workspace .block[data-id="${CSS.escape(e.block)}"] { outline: 3px dashed #d97706; outline-offset: 2px; }`)
    .join("\n");
  document.head.append(style);

  const table = el("table", undefined, "mode-tests");
  const head = el("tr");
  for (const title of ["Test", "Input", "Expected", "Buggy program", "Your program"]) head.append(el("th", title));
  table.append(head);
  const yours = config.tests.map((test, i) => {
    const row = el("tr");
    const cell = el("td", "not run yet");
    row.append(
      el("td", String(i + 1)),
      el("td", tapes(test.inputs)),
      el("td", tapes(test.expected)),
      el("td", test.error ? `${tapes(test.actual)} (${test.error})` : tapes(test.actual)),
      cell,
    );
    table.append(row);
    return cell;
  });
  root.append(table);
  root.hidden = false;

  return {
    payload: () => ({}),
    afterRun(result) {
      const ran = result.mode?.tests || [];
      yours.forEach((cell, i) => {
        const test = ran.find((t) => t.test === i + 1);
        cell.textContent = test ? `${test.passed ? "✓" : "✗"} ${tapes(test.actual)}` : result.mode?.outcome === "edited_elsewhere" ? "not run (edit outside the marked parts)" : "not run";
        cell.className = test ? (test.passed ? "pass" : "fail") : "";
      });
    },
  };
}
