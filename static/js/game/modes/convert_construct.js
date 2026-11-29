// Student UI of the "convert_construct" level mode (apps/levels/modes/convert_construct.py).
//
// The workspace starts with the teacher's working program (the mode's snippet). The student
// rewrites it in blocks or in </> Python; the program itself is POSTed as usual, so this
// panel only states the task and shows the verdict. See dummy.js for the mount() contract.
// textContent only: config text is never parsed as HTML.

const NAMES = { while: "while", for: "for", if: "if" };

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

export function mount({ root, config }) {
  root.replaceChildren();
  const task = el("p", "mode-prompt", config.prompt || "Rewrite this program with another construct.");
  const swap = el("p", "mode-swap");
  swap.append(
    el("span", "mode-construct is-source", `✗ ${NAMES[config.source] || config.source}`),
    document.createTextNode("  →  "),
    el("span", "mode-construct is-target", `✓ ${NAMES[config.target] || config.target}`),
  );
  const count = config.test_count || 1;
  const hint = el("p", "mode-hint", `Press ▶ Play to check it on ${count} test${count === 1 ? "" : "s"}.`);
  hint.setAttribute("aria-live", "polite");
  root.append(task, swap, hint);
  root.hidden = false;

  return {
    payload: () => ({}), // the block program is the answer; main.js already sends it
    afterRun(result) {
      const mode = result.mode || {};
      const outcome = mode.outcome;
      root.classList.toggle("is-correct", outcome === "converted");
      root.classList.toggle("is-wrong", outcome === "not_equivalent" || outcome === "wrong_construct");
      if (outcome === "converted") hint.textContent = `✓ Same behaviour on all ${mode.test_count || count} tests, new construct.`;
      else if (outcome === "not_equivalent") hint.textContent = `✗ Test ${mode.failed_test} behaves differently from the original.`;
      else if (outcome === "wrong_construct")
        hint.textContent = mode.still_uses_source ? "✗ Same behaviour, but the old construct is still there." : "✗ Same behaviour, but the new construct is missing.";
    },
  };
}
