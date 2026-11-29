// Student UI of the "fix_bug" level mode (apps/levels/modes/fix_bug.py).
//
// The buggy program is loaded into the normal editor (blocks, or Python with </>); the student
// fixes it there. This panel shows which lines may change and the test cases (expected vs the
// buggy program's output, then vs the student's). The server rejects edits outside the marked
// lines, so this panel only informs. Line numbers match the code view.
// Mode UI contract: mount({root, config, say, onChange}) -> {payload(), afterRun?(result)}.
// textContent only: config text is never parsed as HTML.

const css = document.createElement("link");
css.rel = "stylesheet";
css.href = new URL("../../../css/fix_bug.css", import.meta.url).href;
document.head.append(css);

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

const show = (value) => JSON.stringify(value);
const tapes = (list) => list.map(show).join("  ");

export function mount({ root, config }) {
  root.replaceChildren();
  root.classList.add("fix-bug");

  root.append(el("p", "mode-prompt", "🐞 Fix the bug. Change only the highlighted lines."));

  const code = el("ol", "fix-bug-code");
  const rows = new Map();
  for (const line of config.lines) {
    const item = el("li", line.editable ? "is-editable" : line.slots.length ? "is-slot" : "");
    item.value = line.n;
    item.append(el("code", "", line.text || " "));
    if (line.slots.length) item.append(el("span", "fix-bug-slot", `✎ only the ${line.slots.join(", ")}`));
    else if (line.editable) item.append(el("span", "fix-bug-slot", "✎"));
    rows.set(line.n, item);
    code.append(item);
  }
  root.append(code);

  const table = el("table", "fix-bug-tests");
  const head = el("tr");
  for (const title of ["Test", "Inputs", "Expected", "Buggy output", "Your output"]) head.append(el("th", "", title));
  table.append(head);
  const yours = [];
  config.tests.forEach((test, i) => {
    const row = el("tr");
    row.append(
      el("td", "", String(i + 1)),
      el("td", "mono", tapes(test.inputs)),
      el("td", "mono", tapes(test.expected)),
      el("td", "mono is-wrong", test.error ? test.error : tapes(test.actual)),
    );
    const cell = el("td", "mono", "–");
    yours.push(cell);
    row.append(cell);
    table.append(row);
  });
  root.append(table);
  root.hidden = false;

  return {
    payload: () => ({}), // the fix is the program itself, sent with every run
    afterRun(result) {
      const info = result.mode || {};
      for (const item of rows.values()) item.classList.remove("is-outside");
      if (info.outcome === "outside" && rows.has(info.line)) rows.get(info.line).classList.add("is-outside");
      (info.tests || []).forEach((test, i) => {
        if (!yours[i]) return;
        yours[i].textContent = `${test.passed ? "✓" : "✗"} ${test.error || tapes(test.actual)}`;
        yours[i].className = `mono ${test.passed ? "is-correct" : "is-wrong"}`;
      });
      if (!info.tests) for (const cell of yours) { cell.textContent = "–"; cell.className = "mono"; }
    },
  };
}
