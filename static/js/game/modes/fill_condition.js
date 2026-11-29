// Student UI of the "fill_condition" level mode (apps/levels/modes/fill_condition.py).
//
// The program with its gaps is shown in the play area (as blocks, or Python with </>). Here the
// student fills each gap: a list of choices, or a builder (variable / operator / value). ▶ Play
// sends them; the server runs every test case and the table shows which case failed.
//
// Mode UI contract (main.js): mount({root, config, say, onChange}) -> {payload(), afterRun(result)}.
// config = Mode.public_config: the pieces and the cases, never which piece is right.
// textContent only: nothing from the config is parsed as HTML.

const STYLES = new URL("../../../css/modes/fill_condition.css", import.meta.url).href;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function loadStyles() {
  if (document.querySelector(`link[href="${STYLES}"]`)) return;
  const link = el("link");
  link.rel = "stylesheet";
  link.href = STYLES;
  document.head.append(link);
}

const show = (value) => (typeof value === "string" ? JSON.stringify(value) : String(value));
const tapes = (list) => list.map((tape) => `[${tape.map(show).join(", ")}]`).join(" ; ");

function picker(label, options, placeholder = "— pick —") {
  const select = el("select");
  select.setAttribute("aria-label", label);
  select.append(new Option(placeholder, ""));
  options.forEach((text, i) => select.append(new Option(text, String(i))));
  return select;
}

const chosen = (select) => (select.value === "" ? null : Number(select.value));

export function mount({ root, config, onChange }) {
  loadStyles();
  root.replaceChildren();
  root.classList.add("fill-condition");

  if (config.prompt) root.append(el("p", "mode-prompt", config.prompt));

  // --- one row per gap ---
  const gaps = config.slots.map((slot, n) => {
    const row = el("div", "fc-gap");
    const name = el("span", "fc-gap-name", `Gap ${n + 1}`);
    const mark = el("span", "fc-gap-mark");
    let read;
    let selects;
    if (slot.kind === "choices") {
      const select = picker(`Condition for gap ${n + 1}`, slot.choices);
      selects = [select];
      read = () => (chosen(select) === null ? null : { choice: chosen(select) });
      row.append(name, select, mark);
    } else {
      const variable = picker(`Gap ${n + 1}: variable`, slot.variables, "variable");
      const op = picker(`Gap ${n + 1}: operator`, slot.operators, "op");
      const value = picker(`Gap ${n + 1}: value`, slot.values, "value");
      selects = [variable, op, value];
      read = () => {
        const parts = { variable: chosen(variable), op: chosen(op), value: chosen(value) };
        return Object.values(parts).includes(null) ? null : parts;
      };
      row.append(name, variable, op, value, mark);
    }
    for (const select of selects) select.addEventListener("change", changed);
    return { row, mark, read };
  });
  const gapList = el("div", "fc-gaps");
  gapList.append(...gaps.map((g) => g.row));

  // --- the test cases ---
  const table = el("table", "fc-cases");
  const head = table.createTHead().insertRow();
  for (const title of ["Case", "Input", "Expected", "Result"]) head.append(el("th", null, title));
  const body = table.createTBody();
  const rows = config.cases.map((testCase, n) => {
    const tr = body.insertRow();
    tr.append(el("td", null, String(n + 1)), el("td", "mono", tapes(testCase.inputs)), el("td", "mono", tapes(testCase.expected)));
    const result = el("td", "fc-result", "–");
    tr.append(result);
    return { tr, result };
  });

  const status = el("p", "mode-hint", "Fill in every gap, then press ▶ Play to check all test cases.");
  root.append(gapList, table, status);
  root.hidden = false;

  function clearMarks() {
    root.classList.remove("is-correct", "is-wrong");
    for (const g of gaps) {
      g.row.classList.remove("is-wrong");
      g.mark.textContent = "";
    }
    for (const r of rows) {
      r.tr.classList.remove("passed", "failed");
      r.result.textContent = "–";
    }
  }

  function changed() {
    clearMarks();
    onChange(); // the next ▶ Play runs again
  }

  return {
    payload: () => ({ conditions: gaps.map((g) => g.read()) }),

    afterRun(result) {
      const mode = result.mode || {};
      clearMarks();
      if (mode.outcome === "incomplete") {
        for (const n of mode.missing || []) {
          gaps[n].row.classList.add("is-wrong");
          gaps[n].mark.textContent = "✗ still empty";
        }
        status.textContent = "Some gaps are still empty.";
        return;
      }
      (mode.cases || []).forEach((report, n) => {
        const row = rows[n];
        if (!row) return;
        row.tr.classList.add(report.passed ? "passed" : "failed");
        row.result.textContent = report.passed
          ? "✓ pass"
          : `✗ ${report.error ? report.error : `got ${tapes(report.actual)}`}`;
      });
      if (mode.outcome === "correct") {
        root.classList.add("is-correct");
        status.textContent = "✓ Every test case passes.";
      } else if (mode.outcome === "wrong_condition") {
        root.classList.add("is-wrong");
        if (gaps.length > 1) {
          for (const n of mode.gaps || []) {
            gaps[n].row.classList.add("is-wrong");
            gaps[n].mark.textContent = "✗ check this gap";
          }
        }
        status.textContent = `✗ ${mode.passed} of ${mode.total} test cases pass. Case ${mode.failing_case + 1} fails.`;
      }
    },
  };
}
