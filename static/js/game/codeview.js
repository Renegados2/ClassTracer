// Python code view of the playing area: a textarea with line numbers,
// a highlighted line during playback, and an error banner.

const INDENT = "    ";

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

export class CodeView {
  constructor(root, { onInput }) {
    this.root = root;
    this.onInput = onInput;
    this.error = el("div", "code-error");
    this.error.hidden = true;
    this.error.setAttribute("role", "alert");
    const editor = el("div", "code-editor");
    this.gutter = el("div", "code-gutter");
    this.gutter.setAttribute("aria-hidden", "true");
    this.layer = el("div", "code-layer"); // highlight stripes behind the text
    this.textarea = el("textarea", "code-text");
    this.textarea.spellcheck = false;
    this.textarea.setAttribute("aria-label", "Python code");
    this.textarea.wrap = "off";
    editor.append(this.gutter, this.layer, this.textarea);
    root.replaceChildren(this.error, editor);

    this.marks = {}; // className -> line
    this.textarea.addEventListener("input", () => {
      this.renderGutter();
      this.onInput(this.textarea.value);
    });
    this.textarea.addEventListener("scroll", () => this.sync());
    this.textarea.addEventListener("keydown", (e) => this.keydown(e));
  }

  get value() {
    return this.textarea.value;
  }

  setCode(code) {
    this.textarea.value = code;
    this.clearError();
    this.renderGutter();
  }

  lineHeight() {
    return parseFloat(getComputedStyle(this.textarea).lineHeight) || 20;
  }

  renderGutter() {
    const count = this.textarea.value.split("\n").length;
    const numbers = [];
    for (let i = 1; i <= count; i++) numbers.push(i);
    this.gutter.textContent = numbers.join("\n");
    this.renderMarks();
  }

  sync() {
    this.gutter.scrollTop = this.textarea.scrollTop;
    this.renderMarks();
  }

  mark(line, className) {
    if (line) this.marks[className] = line;
    else delete this.marks[className];
    this.renderMarks();
    if (line && className === "active") this.scrollTo(line);
  }

  renderMarks() {
    this.layer.replaceChildren();
    const height = this.lineHeight();
    const padTop = parseFloat(getComputedStyle(this.textarea).paddingTop) || 0;
    for (const [className, line] of Object.entries(this.marks)) {
      const stripe = el("div", `code-mark ${className}`);
      stripe.style.top = `${padTop + (line - 1) * height - this.textarea.scrollTop}px`;
      stripe.style.height = `${height}px`;
      this.layer.append(stripe);
    }
  }

  scrollTo(line) {
    const height = this.lineHeight();
    const top = (line - 1) * height;
    const view = this.textarea;
    if (top < view.scrollTop || top + height > view.scrollTop + view.clientHeight) {
      view.scrollTop = Math.max(0, top - view.clientHeight / 2);
    }
  }

  showError(message, line) {
    this.error.textContent = line ? `Line ${line}: ${message}` : message;
    this.error.hidden = false;
    this.mark(line || null, "error");
    if (line) {
      this.scrollTo(line);
      this.selectLine(line);
    }
  }

  clearError() {
    this.error.hidden = true;
    this.mark(null, "error");
  }

  selectLine(line) {
    const lines = this.textarea.value.split("\n");
    const start = lines.slice(0, line - 1).reduce((n, l) => n + l.length + 1, 0);
    this.textarea.focus();
    this.textarea.setSelectionRange(start, start + (lines[line - 1] || "").length);
  }

  // Insert a palette snippet at the cursor, indented like the current line.
  insert(snippet) {
    const ta = this.textarea;
    const before = ta.value.slice(0, ta.selectionStart);
    const lineStart = before.lastIndexOf("\n") + 1;
    const indent = before.slice(lineStart).match(/^\s*/)[0];
    const atLineStart = before.slice(lineStart).trim() === "";
    let text = snippet.split("\n").join("\n" + indent);
    if (snippet.includes("\n") && !atLineStart) text = "\n" + indent + text;
    ta.focus();
    ta.setRangeText(text, ta.selectionStart, ta.selectionEnd, "end");
    ta.dispatchEvent(new Event("input"));
  }

  keydown(e) {
    const ta = this.textarea;
    if (e.key === "Tab") {
      e.preventDefault();
      ta.setRangeText(INDENT, ta.selectionStart, ta.selectionEnd, "end");
      ta.dispatchEvent(new Event("input"));
    } else if (e.key === "Enter") {
      // Keep the indentation; indent one more level after a line ending in ":".
      const before = ta.value.slice(0, ta.selectionStart);
      const line = before.slice(before.lastIndexOf("\n") + 1);
      let indent = line.match(/^\s*/)[0];
      if (line.trimEnd().endsWith(":")) indent += INDENT;
      e.preventDefault();
      ta.setRangeText("\n" + indent, ta.selectionStart, ta.selectionEnd, "end");
      ta.dispatchEvent(new Event("input"));
    }
  }
}
