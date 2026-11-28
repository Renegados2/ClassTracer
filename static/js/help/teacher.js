// Teacher help dock (every page while a teacher is logged in; see templates/base.html).
// Pending requests appear as notifications with "Start chat"; active ones as chat panels.
// The inbox endpoint only returns requests from the teacher's own activities.

import { ChatPanel } from "./chat.js";
import { createLive } from "./live.js";
import { getJSON, postJSON } from "./net.js";

const dock = document.getElementById("help-dock");

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function ago(iso) {
  const seconds = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 1000));
  if (seconds < 60) return "just now";
  const minutes = Math.round(seconds / 60);
  return minutes < 60 ? `${minutes} min ago` : `${Math.round(minutes / 60)} h ago`;
}

if (dock) {
  const inboxUrl = dock.dataset.inboxUrl;
  const baseTitle = document.title;
  const list = el("div", "help-list");
  const header = el("div", "help-dock-head");
  const heading = el("strong", "", "Help requests");
  const toggle = el("button", "help-dock-toggle", "–");
  toggle.type = "button";
  toggle.title = "Minimise";
  toggle.setAttribute("aria-expanded", "true");
  toggle.addEventListener("click", () => {
    const collapsed = dock.classList.toggle("collapsed");
    toggle.textContent = collapsed ? "+" : "–";
    toggle.setAttribute("aria-expanded", String(!collapsed));
  });
  header.append(heading, toggle);
  dock.append(header, list);

  const cards = new Map(); // request id -> {node, panel, status}
  const known = new Set();
  let firstLoad = true;

  async function act(url) {
    const result = await postJSON(url);
    if (!result.ok && result.status !== 409) alert(result.data.detail || "Something went wrong.");
    await refresh();
  }

  function pendingCard(request) {
    const node = el("article", "help-card pending");
    node.setAttribute("role", "alert");
    const who = el("p", "help-who");
    who.append(el("span", "help-icon", "✋ "), el("strong", "", request.student.name), document.createTextNode(" needs help"));
    const where = el("p", "help-where", `${request.level.name} · ${request.activity.title}`);
    const when = el("p", "help-when", ago(request.created_at));
    const buttons = el("div", "help-buttons");
    const start = el("button", "help-start", "Start chat");
    start.type = "button";
    start.addEventListener("click", async () => {
      start.disabled = true;
      const result = await postJSON(request.urls.start);
      // Open the chat right away from the response; the summary loads on its own afterwards.
      if (result.ok) showChat(result.data.request);
      else if (result.status !== 409) alert(result.data.detail || "Something went wrong.");
      await refresh();
    });
    const dismiss = el("button", "help-dismiss secondary", "Dismiss");
    dismiss.type = "button";
    dismiss.title = "Mark resolved without chatting";
    dismiss.addEventListener("click", () => act(request.urls.close));
    buttons.append(start, dismiss);
    node.append(who, where, when, buttons);
    return { node, when, status: "pending" };
  }

  function chatCard(request) {
    const node = el("article", "help-card active");
    const panel = new ChatPanel(node, {
      me: "teacher",
      title: request.student.name,
      subtitle: `${request.level.name} · ${request.activity.title}`,
      onSend: async (r, body) => {
        const result = await postJSON(r.urls.messages, { body });
        if (result.ok) panel.update(result.data.request);
        return result;
      },
      actions: [
        { label: "Close chat", className: "danger", when: (r) => r.status === "active", run: (r) => act(r.urls.close) },
      ],
    });
    const progress = el("a", "help-progress", "Progress ›");
    progress.href = request.urls.student_progress;
    progress.title = `${request.student.name}'s progress in this activity`;
    node.querySelector(".chat-titles").append(progress);
    const summary = el("section", "help-summary");
    summary.setAttribute("aria-label", "About this student");
    summary.setAttribute("aria-busy", "true");
    summary.append(el("p", "help-summary-loading", "Loading summary…"));
    node.querySelector(".chat-head").after(summary);
    loadSummary(summary, request.urls.summary);
    return { node, panel, status: "active" };
  }

  // Never blocks the chat: it is fetched after the panel is on screen, once per chat.
  async function loadSummary(box, url) {
    const result = await getJSON(url);
    box.removeAttribute("aria-busy");
    if (!result.ok || !result.data.summary) {
      box.replaceChildren(el("p", "help-summary-error", "Summary unavailable."));
      return;
    }
    const { source, lines } = result.data.summary;
    const items = el("ul", "help-summary-lines");
    for (const line of (lines || []).slice(0, 3)) items.append(el("li", "", line));
    const label = el("p", "help-summary-source", source === "ai" ? "✦ AI summary" : "▦ Stats");
    box.replaceChildren(label, items);
  }

  function showChat(request) {
    const old = cards.get(request.id);
    if (old && old.status === request.status) return;
    if (old) old.node.remove();
    const card = chatCard(request);
    card.panel.update(request);
    cards.set(request.id, card);
    known.add(request.id);
    list.append(card.node);
    card.panel.focus();
  }

  function render(requests) {
    const seen = new Set();
    for (const request of requests) {
      seen.add(request.id);
      let card = cards.get(request.id);
      if (card && card.status !== request.status) {
        card.node.remove();
        card = null;
      }
      if (!card) {
        card = request.status === "pending" ? pendingCard(request) : chatCard(request);
        cards.set(request.id, card);
      }
      if (card.panel) card.panel.update(request);
      if (card.when) card.when.textContent = ago(request.created_at);
      list.append(card.node); // keeps server order (oldest first)
      if (!known.has(request.id) && !firstLoad) card.node.classList.add("fresh");
      known.add(request.id);
    }
    for (const [id, card] of cards) {
      if (!seen.has(id)) {
        card.node.remove();
        cards.delete(id);
      }
    }
    const pending = requests.filter((r) => r.status === "pending").length;
    heading.textContent = pending ? `Help requests (${pending} waiting)` : "Help requests";
    document.title = pending ? `(${pending}) ${baseTitle}` : baseTitle;
    dock.hidden = requests.length === 0;
    dock.classList.toggle("has-pending", pending > 0);
    firstLoad = false;
  }

  let inFlight = null;
  async function refresh() {
    if (inFlight) return inFlight;
    inFlight = getJSON(inboxUrl).then((result) => {
      if (result.ok) render(result.data.requests);
      inFlight = null;
    });
    return inFlight;
  }

  createLive({
    realtime: dock.dataset.realtime,
    pollSeconds: Number(dock.dataset.pollSeconds) || 4,
    onPing: refresh,
  });
  refresh();
}
