// Practice rounds and stars (apps/practice), students only. Shown under the variables.
// - After a pass: the stars for the run and a short review (counts only, never the solution).
// - After repeated failures on one concept: an offer to try the program on fresh tapes.
//   Practice runs are graded by the engine on the server and are not Attempts.

function csrfToken() {
  const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
  return match ? decodeURIComponent(match[1]) : "";
}

async function request(url, payload) {
  const options = payload === undefined
    ? { credentials: "same-origin" }
    : {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken() },
        body: JSON.stringify(payload),
      };
  const response = await fetch(url, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || `Server error (${response.status})`);
  return data;
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

const CONCEPTS = {
  sequence: "order of steps",
  loop: "loops",
  conditional: "if / else",
  operator: "maths and comparisons",
  variable: "variables",
};

// Stars as text and shape, never colour alone: "★★☆ 2 of 3 stars".
function starsLine(stars) {
  const line = el("p", "practice-stars");
  const icons = el("span", "practice-star-icons", "★".repeat(stars.count) + "☆".repeat(stars.max - stars.count));
  icons.setAttribute("aria-hidden", "true");
  line.append(icons, document.createTextNode(` ${stars.count} of ${stars.max} stars`));
  return line;
}

function tapeList(title, tapes, prefix) {
  const box = el("div", "practice-tapes");
  box.append(el("p", "practice-label", title));
  tapes.forEach((tape, i) => {
    const row = el("p", "practice-tape");
    row.append(el("span", "practice-tape-name", `${prefix}${i + 1}: `), el("code", "", tape.map((v) => JSON.stringify(v)).join(" ")));
    box.append(row);
  });
  return box;
}

export function createPractice({ root, urls, getProgram, say }) {
  if (!root || !urls) return null;
  let round = null;

  function show(...children) {
    root.replaceChildren(el("h2", "", "Practice"), ...children);
    root.hidden = false;
  }

  function hide() {
    root.hidden = true;
    root.replaceChildren();
  }

  function button(label, onClick, className = "") {
    const b = el("button", `practice-btn ${className}`.trim(), label);
    b.type = "button";
    b.addEventListener("click", async () => {
      b.disabled = true;
      try {
        await onClick();
      } catch (error) {
        root.append(el("p", "practice-error", `⚠ ${error.message}`));
      } finally {
        b.disabled = false;
      }
    });
    return b;
  }

  function showReview(review) {
    show(starsLine(review.stars), ...review.comparison.map((line) => el("p", "practice-line", line)));
  }

  async function startRound(concept) {
    round = await request(urls.start, { concept: concept || "" });
    showRound();
    say("New tapes, same task! Press ▶ Run practice to try your program on them.", "neutral");
  }

  function showRound(result) {
    const children = [
      el("p", "practice-line", round.concept ? `Practising ${CONCEPTS[round.concept] || round.concept}.` : "Your program, new tapes."),
      tapeList("Input", round.inputs, "IN "),
      tapeList("Expected", round.expected_outputs, "OUT "),
    ];
    if (result) {
      if (result.stars) children.push(el("p", "practice-result passed", "✔ Passed on the practice tapes!"), starsLine(result.stars));
      else children.push(el("p", "practice-result failed", `✘ ${result.tutor?.text || "Not yet."}`));
    }
    children.push(
      button("▶ Run practice", runRound),
      button("New tapes", () => startRound(round.concept)),
      button("Close", () => {
        round = null;
        hide();
      }, "secondary"),
    );
    show(...children);
  }

  async function runRound() {
    const program = await getProgram();
    if (!program) return;
    const result = await request(round.run_url, { program });
    showRound(result);
    if (result.review) say(result.review.text, "happy");
    else say(result.tutor?.text || "Not yet. Look at the expected tapes.", result.tutor?.mood || "worried");
  }

  return {
    // Called after every real run on the level.
    async afterRun(result) {
      if (round) return; // a round is open: leave it alone
      try {
        if (result.status === "passed") {
          showReview(await request(urls.review));
        } else if (result.status === "failed" || result.status === "error" || result.status === "step_limit") {
          const offer = await request(urls.offer);
          if (!offer.offer) return;
          show(
            el("p", "practice-line", `Stuck on ${CONCEPTS[offer.concept] || "this"}? Try your program on fresh tapes.`),
            button("🎯 Practice round", () => startRound(offer.concept)),
          );
        }
      } catch {
        // Practice is extra: if it fails, the game carries on without it.
      }
    },
  };
}
