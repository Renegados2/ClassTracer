// Replays the trace returned by the engine. Frames:
//   -1            initial state (nothing read, nothing written)
//   0..n-1        trace entries
//   n             final state from result.tapes (+ DUM-E summary)

export class Player {
  constructor({ level, onFrame, onFinish }) {
    this.level = level;
    this.onFrame = onFrame;
    this.onFinish = onFinish;
    this.result = null;
    this.index = -1;
    this.timer = null;
    this.delay = 300;
  }

  get loaded() {
    return this.result !== null;
  }

  get finished() {
    return this.loaded && this.index >= this.result.trace.length;
  }

  get playing() {
    return this.timer !== null;
  }

  load(result) {
    this.stop();
    this.result = result;
    this.index = -1;
  }

  clear() {
    this.stop();
    this.result = null;
    this.index = -1;
    this.emitInitial();
  }

  emitInitial() {
    this.onFrame({
      block: null,
      consumed: this.level.inputs.map(() => 0),
      outputs: this.level.expected_outputs.map(() => []),
      vars: {},
      finished: false,
    });
  }

  rewind() {
    this.stop();
    this.index = -1;
    this.emitInitial();
  }

  frame(i) {
    const { trace, tapes } = this.result;
    if (i >= trace.length) {
      return {
        block: this.result.error?.block || null,
        consumed: tapes.inputs.map((t) => t.consumed),
        outputs: tapes.outputs.map((t) => t.actual),
        vars: this.result.variables,
        finished: true,
      };
    }
    const entry = trace[i];
    return {
      block: entry.block,
      consumed: entry.in,
      outputs: tapes.outputs.map((t, k) => t.actual.slice(0, entry.out[k])),
      vars: entry.vars,
      finished: false,
    };
  }

  // Advance one frame. Returns false once the end has been reached.
  step() {
    if (!this.loaded || this.finished) return false;
    this.index += 1;
    const frame = this.frame(this.index);
    this.onFrame(frame);
    if (frame.finished) {
      this.stop();
      this.onFinish(this.result);
      return false;
    }
    return true;
  }

  play(onStop) {
    if (!this.loaded) return;
    if (this.finished) this.rewind();
    this.stop();
    this.onStop = onStop;
    const tick = () => {
      if (this.step()) this.timer = setTimeout(tick, this.delay);
      else this.stop();
    };
    this.timer = setTimeout(tick, 0);
  }

  stop() {
    if (this.timer !== null) clearTimeout(this.timer);
    this.timer = null;
    if (this.onStop) {
      const done = this.onStop;
      this.onStop = null;
      done();
    }
  }
}
