// A 1:1 chat panel, used by the student (game screen) and the teacher (help dock).
// All text is inserted with textContent: messages are never parsed as HTML.

const MAX_LENGTH = 1000;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function clock(iso) {
  return iso ? new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "";
}

const STATUS_TEXT = {
  pending: "Waiting for the teacher…",
  active: "Chat open",
  resolved: "Chat closed",
};

export class ChatPanel {
  // me: "student" | "teacher". actions: [{label, className, when(request), run(request)}]
  constructor(root, { me, title, subtitle, onSend, actions = [] }) {
    this.root = root;
    this.me = me;
    this.onSend = onSend;
    this.actions = actions;
    this.request = null;
    this.shownIds = "";

    root.classList.add("chat");
    root.replaceChildren();
    const head = el("div", "chat-head");
    this.titleEl = el("strong", "chat-title", title || "");
    this.subtitleEl = el("span", "chat-subtitle", subtitle || "");
    this.statusEl = el("span", "chat-status");
    this.actionsEl = el("div", "chat-actions");
    const titles = el("div", "chat-titles");
    titles.append(this.titleEl, this.subtitleEl);
    head.append(titles, this.statusEl, this.actionsEl);

    this.log = el("ol", "chat-log");
    this.log.setAttribute("aria-live", "polite");
    this.log.setAttribute("aria-label", "Messages");
    this.empty = el("p", "chat-empty");

    this.form = el("form", "chat-form");
    this.input = el("input", "chat-input");
    this.input.maxLength = MAX_LENGTH;
    this.input.autocomplete = "off";
    this.input.setAttribute("aria-label", "Message");
    this.sendBtn = el("button", "chat-send", "Send");
    this.sendBtn.type = "submit";
    this.form.append(this.input, this.sendBtn);
    this.form.addEventListener("submit", (event) => {
      event.preventDefault();
      this.send();
    });
    this.error = el("p", "chat-error");
    this.error.hidden = true;

    root.append(head, this.log, this.empty, this.form, this.error);
  }

  setTitle(title, subtitle = "") {
    this.titleEl.textContent = title;
    this.subtitleEl.textContent = subtitle;
  }

  update(request) {
    this.request = request;
    const status = request.status;
    this.root.dataset.status = status;
    this.statusEl.textContent = STATUS_TEXT[status] || status;

    this.actionsEl.replaceChildren();
    for (const action of this.actions) {
      if (!action.when(request)) continue;
      const button = el("button", `chat-action ${action.className || ""}`, action.label);
      button.type = "button";
      button.addEventListener("click", async () => {
        button.disabled = true;
        try {
          await action.run(this.request);
        } finally {
          button.disabled = false;
        }
      });
      this.actionsEl.append(button);
    }

    const messages = request.messages || [];
    const ids = messages.map((m) => m.id).join(",");
    if (ids !== this.shownIds) {
      const atBottom = this.log.scrollHeight - this.log.scrollTop - this.log.clientHeight < 40;
      this.log.replaceChildren(...messages.map((m) => this.renderMessage(m)));
      if (atBottom || this.shownIds === "") this.log.scrollTop = this.log.scrollHeight;
      this.shownIds = ids;
    }
    this.empty.hidden = messages.length > 0;
    this.empty.textContent =
      status === "pending"
        ? this.me === "student" ? "Your teacher will open the chat here." : "Start the chat to talk to this student."
        : status === "active" ? "No messages yet. Say hello!" : "No messages were sent.";

    const open = status === "active";
    this.form.hidden = status === "resolved";
    this.input.disabled = !open;
    this.sendBtn.disabled = !open;
    this.input.placeholder = open ? "Type a message…" : "The chat isn't open yet";
  }

  renderMessage(message) {
    const mine = message.from === this.me;
    const item = el("li", `chat-msg ${mine ? "mine" : "theirs"}`);
    const meta = el("span", "chat-meta", `${mine ? "You" : message.author} · ${clock(message.created_at)}`);
    item.append(meta, el("span", "chat-body", message.body));
    return item;
  }

  async send() {
    const body = this.input.value.trim();
    if (!body || !this.request || this.request.status !== "active") return;
    this.sendBtn.disabled = true;
    const result = await this.onSend(this.request, body);
    this.sendBtn.disabled = false;
    if (result.ok) {
      this.input.value = "";
      this.showError("");
    } else {
      this.showError(result.data.detail || "Couldn't send the message.");
    }
    this.input.focus();
  }

  showError(text) {
    this.error.hidden = !text;
    this.error.textContent = text;
  }

  focus() {
    if (!this.input.disabled) this.input.focus();
  }
}
