// Student UI of the "predict_output" level mode (apps/levels/modes/predict_output.py).
//
// The student reads the snippet (blocks, or Python with </>) and predicts either the final
// output tapes (one text box per CT_OUTPUT_X) or a step-by-step table of the tracked variables.
// The config never contains the answer; the server computes it by running the snippet.
// textContent only: config text is never parsed as HTML.

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function cellInput(label, onChange) {
  const input = el("input");
  input.type = "text";
  input.maxLength = 100;
  input.autocomplete = "off";
  input.spellcheck = false;
  input.setAttribute("aria-label", label);
  input.addEventListener("input", onChange);
  return input;
}

export function mount({ root, config, onChange }) {
  root.replaceChildren();
  root.append(el("p", "mode-prompt", config.prompt || "Read the program. What will it do? (You can't change it here.)"));
  if (Array.isArray(config.inputs)) {
    const inputs = el("p", "mode-hint");
    inputs.textContent = "Inputs: " + config.inputs.map((tape, i) => `CT_INPUT_${i + 1} = [${tape.map((v) => JSON.stringify(v)).join(", ")}]`).join("   ");
    root.append(inputs);
  }
  const hint = el("p", "mode-hint", "Write your prediction, then press ▶ Play to check it.");
  const changed = () => {
    root.classList.remove("is-correct", "is-wrong");
    root.querySelectorAll(".is-wrong-row").forEach((row) => row.classList.remove("is-wrong-row"));
    onChange();
  };

  let payload;
  let rowsBody = null;
  if (config.answer_type === "steps") {
    const track = config.track || [];
    const table = el("table", "table predict-table");
    const head = el("tr");
    head.append(el("th", "", "step"), ...track.map((name) => el("th", "mono", name)));
    table.append(el("thead")).firstChild.append(head);
    rowsBody = el("tbody");
    table.append(rowsBody);
    const addRow = () => {
      const tr = el("tr");
      const n = rowsBody.children.length + 1;
      tr.append(el("td", "", String(n)));
      for (const name of track) {
        const td = el("td");
        td.append(cellInput(`step ${n}, ${name}`, changed));
        tr.append(td);
      }
      rowsBody.append(tr);
    };
    addRow();
    const add = el("button", "", "+ step");
    add.type = "button";
    add.addEventListener("click", () => { addRow(); changed(); });
    const remove = el("button", "", "− step");
    remove.type = "button";
    remove.addEventListener("click", () => {
      if (rowsBody.children.length > 1) rowsBody.lastElementChild.remove();
      changed();
    });
    const buttons = el("div", "form-actions");
    buttons.append(add, remove);
    root.append(el("p", "mode-hint", "Add a row each time one of these variables gets a new value."), table, buttons);
    payload = () => ({ table: [...rowsBody.children].map((tr) => [...tr.querySelectorAll("input")].map((i) => i.value)) });
  } else {
    const boxes = (config.outputs || ["CT_OUTPUT_1"]).map((name) => {
      const label = el("label", "mode-prompt mono", name);
      const input = cellInput(name, changed);
      input.maxLength = 2000;
      input.placeholder = "e.g. 2, 4, 6";
      label.append(input);
      root.append(label);
      return input;
    });
    payload = () => ({ answer: boxes.map((input) => input.value) });
  }
  root.append(hint);
  root.hidden = false;

  return {
    payload,
    afterRun(result) {
      const mode = result.mode || {};
      root.classList.toggle("is-correct", mode.outcome === "correct");
      root.classList.toggle("is-wrong", mode.outcome === "misread");
      if (mode.outcome === "correct") hint.textContent = "✓ Correct prediction.";
      else if (mode.outcome === "misread") {
        hint.textContent = `✗ Your prediction first differs at ${mode.where}.`;
        const row = rowsBody?.children[mode.step - 1];
        if (row) row.classList.add("is-wrong-row");
      }
    },
  };
}
