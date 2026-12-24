/** The demo's time. It runs like ours, and faster while someone watches an order. It never jumps back. */
export class DemoClock {
  private base: number;
  private since = performance.now();
  private speed = 1;

  constructor(start: number) {
    this.base = start;
  }

  now = (): number => this.base + (performance.now() - this.since) * this.speed;

  run(speed: number): void {
    if (speed === this.speed) return;
    this.base = this.now();
    this.since = performance.now();
    this.speed = speed;
  }
}
