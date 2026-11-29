// Student UI of the "dummy" level mode (apps/levels/modes/dummy.py), a framework demo.
//
// The mode UI contract, used by main.js:
//   mount({root, config, say, onChange}) -> {payload(), afterRun?(result)}
//   - root: the #mode-panel section (hidden until the mode shows it)
//   - config: the mode's public config (Mode.public_config: never the answer)
//   - onChange(): call when the answer changes, so the next ▶ Play runs again
//   - payload(): extra fields POSTed with the run (the server's Mode.check reads them)
// textContent only: config text is never parsed as HTML.

export function mount({ root, config, onChange }) {
  root.replaceChildren();
  const label = document.createElement("label");
  label.className = "mode-prompt";
  label.htmlFor = "mode-answer";
  label.textContent = config.prompt || "Your answer";
  const input = document.createElement("input");
  input.id = "mode-answer";
  input.type = "text";
  input.maxLength = 200;
  input.autocomplete = "off";
  input.spellcheck = false;
  const hint = document.createElement("p");
  hint.className = "mode-hint";
  hint.textContent = "Type your answer, then press ▶ Play to check it.";
  root.append(label, input, hint);
  root.hidden = false;
  input.addEventListener("input", () => {
    root.classList.remove("is-correct", "is-wrong");
    onChange();
  });

  return {
    payload: () => ({ answer: input.value }),
    afterRun(result) {
      const outcome = result.mode?.outcome;
      root.classList.toggle("is-correct", outcome === "correct");
      root.classList.toggle("is-wrong", outcome === "wrong");
      hint.textContent = outcome === "correct" ? "✓ Correct." : outcome === "wrong" ? "✗ Not yet. Try again." : hint.textContent;
    },
  };
}
