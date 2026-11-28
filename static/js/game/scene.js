// Top-right scene: the pixel-art teacher at a desk (the "</>" button sits on it).
// DUM-E lives in the playing area instead (dume.js). Drawn on a 112x56 canvas
// scaled up with crisp pixels.

const TEACHER = [
  ".....hhhhhh.....",
  "....hhhhhhhh....",
  "...hhhhhhhhhh...",
  "...hhsssssssshh.",
  "...hsssssssssh..",
  "...hsgggsgggsh..",
  "...hsgegsgegsh..",
  "...hsssssssssh..",
  "...hsssssssssh..",
  "...hssssmmsssh..",
  "....hsssssssh...",
  ".......ss.......",
  "....cccwwwccc...",
  "...ccccwwwcccc..",
  "..cccccwwwccccc.",
  "..cccccwwwccccc.",
  "..ccsccwwwccscc.",
  "..ccssccccccssc.",
];

const COLORS = {
  h: "#4a2c1a", s: "#f1c27d", g: "#5b3a29", e: "#1b1b1b", l: "#d6ecff", m: "#b5523b",
  c: "#3b6ea5", w: "#f4f4f4",
};

function sprite(ctx, rows, x, y, colors) {
  rows.forEach((row, j) => {
    [...row].forEach((ch, i) => {
      const color = colors[ch];
      if (!color) return;
      ctx.fillStyle = color;
      ctx.fillRect(x + i, y + j, 1, 1);
    });
  });
}

function rect(ctx, color, x, y, w, h) {
  ctx.fillStyle = color;
  ctx.fillRect(x, y, w, h);
}

export class Scene {
  constructor({ canvas }) {
    this.ctx = canvas.getContext("2d");
    this.draw();
  }

  drawRoom(ctx) {
    rect(ctx, "#efe4cf", 0, 0, 112, 44); // wall
    rect(ctx, "#e2d3b5", 0, 36, 112, 8); // wainscot
    rect(ctx, "#cdbb98", 0, 36, 112, 1);
    rect(ctx, "#b98b5e", 0, 44, 112, 12); // floor
    for (let x = 6; x < 112; x += 14) rect(ctx, "#a67a50", x, 44, 1, 12);
    rect(ctx, "#a67a50", 0, 50, 112, 1);
    // window
    rect(ctx, "#7a5a3a", 92, 5, 16, 20);
    rect(ctx, "#a8d8f0", 93, 6, 14, 18);
    rect(ctx, "#ffffff", 95, 9, 4, 2);
    rect(ctx, "#7a5a3a", 99, 6, 1, 18);
    rect(ctx, "#7a5a3a", 93, 14, 14, 1);
    // clock
    rect(ctx, "#39424e", 12, 6, 8, 8);
    rect(ctx, "#fafafa", 13, 7, 6, 6);
    rect(ctx, "#39424e", 15, 8, 1, 3);
    rect(ctx, "#39424e", 16, 10, 2, 1);
  }

  drawDesk(ctx) {
    rect(ctx, "#9a7048", 26, 44, 36, 2); // shadow
    rect(ctx, "#b07a45", 27, 30, 34, 2); // top
    rect(ctx, "#8b5a2b", 28, 32, 32, 12); // front
    rect(ctx, "#6e4522", 28, 32, 32, 1);
    rect(ctx, "#6e4522", 46, 34, 11, 5); // drawer
    rect(ctx, "#8b5a2b", 47, 35, 9, 3);
    rect(ctx, "#f2c94c", 51, 36, 1, 1);
    // books
    rect(ctx, "#c0392b", 30, 27, 8, 1);
    rect(ctx, "#27ae60", 31, 28, 7, 1);
    rect(ctx, "#2980b9", 30, 29, 8, 1);
    // apple
    rect(ctx, "#d63031", 55, 27, 3, 3);
    rect(ctx, "#2ecc71", 57, 26, 1, 1);
  }

  draw() {
    const ctx = this.ctx;
    ctx.clearRect(0, 0, 112, 56);
    this.drawRoom(ctx);
    sprite(ctx, TEACHER, 36, 12, COLORS);
    this.drawDesk(ctx);
  }
}
