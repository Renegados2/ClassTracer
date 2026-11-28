// Game screen, student side: click the teacher at the desk to ask for help; the chat opens
// under DUM-E's text box once the teacher starts it.

import { ChatPanel } from "./chat.js";
import { createLive } from "./live.js";
import { getJSON, postJSON } from "./net.js";

// say(text, mood): who talks to the student (DUM-E). scene (optional): draws the "?" / "..."
// bubble over the teacher if it has setHelp(state).
export function initHelp({ say, scene, help, hotspot, panelEl }) {
  const speak = say || ((text, mood) => scene?.say?.(text, mood));
  const bubble = (state) => scene?.setHelp?.(state);
  let current = null; // the latest request this page knows about (open, or just resolved)

  const panel = new ChatPanel(panelEl, {
    me: "student",
    title: "Your teacher",
    onSend: async (request, body) => {
      const result = await postJSON(request.urls.messages, { body });
      if (result.ok) apply(result.data.request);
      return result;
    },
    actions: [
      {
        label: "Cancel request",
        className: "secondary",
        when: (r) => r.status === "pending",
        run: async (r) => {
          const result = await postJSON(r.urls.cancel);
          if (result.ok) {
            apply(result.data.request, { quiet: true });
            panelEl.hidden = true;
            speak("OK, I've told your teacher you're fine for now.", "neutral");
          } else refresh();
        },
      },
      {
        label: "Hide",
        className: "secondary",
        when: (r) => r.status === "resolved",
        run: async () => {
          panelEl.hidden = true;
        },
      },
    ],
  });

  const live = createLive({
    realtime: help.realtime,
    wsPath: help.ws_path,
    pollSeconds: help.poll_seconds,
    onPing: (event) => {
      if (!current || current.status === "resolved") return;
      if (event.request_id !== undefined && event.request_id !== current.id) return;
      refresh();
    },
  });

  async function refresh() {
    if (!current) return;
    const result = await getJSON(current.urls.detail);
    if (result.ok) apply(result.data.request);
  }

  function apply(request, { quiet = false } = {}) {
    const before = current && current.id === request.id ? current.status : null;
    current = request;
    const status = request.status;
    if (status !== "resolved") live.follow(request.id);

    bubble(status === "resolved" ? null : status);
    hotspot.dataset.status = status;
    hotspot.title =
      status === "pending" ? "Your teacher knows you need help"
      : status === "active" ? "Chatting with your teacher"
      : "Ask your teacher for help";
    panel.setTitle("Your teacher", `${request.level.name}`);
    panel.update(request);
    panelEl.hidden = false;

    if (quiet || before === status) return;
    if (status === "pending" && before === null) {
      speak("I've told your teacher you need help. Keep trying while you wait: the chat opens right here.", "happy");
    } else if (status === "active") {
      speak("Your teacher is here! Chat with them below.", "happy");
      panel.focus();
    } else if (status === "resolved" && before) {
      speak("Your teacher closed the chat. Click them again if you need more help.", "neutral");
    }
  }

  async function ask() {
    if (current && current.status === "pending") {
      panelEl.hidden = false;
      speak("Your teacher already knows you need help. They'll open the chat soon.", "neutral");
      return;
    }
    if (current && current.status === "active") {
      panelEl.hidden = false;
      panel.focus();
      return;
    }
    hotspot.disabled = true;
    const result = await postJSON(help.request_url);
    hotspot.disabled = false;
    if (result.ok) {
      apply(result.data.request, { quiet: !result.data.created });
      if (!result.data.created) speak("You already asked for help; your teacher will open the chat soon.", "neutral");
    } else {
      speak(`I couldn't call your teacher: ${result.data.detail || "please try again."}`, "worried");
    }
  }

  hotspot.addEventListener("click", ask);
  if (help.current) apply(help.current, { quiet: true });
  else panelEl.hidden = true;
}
