/**
 * The person's orders, pushed by the server as they move on (`GET orders/events`). One stream for all of them, open
 * while an order is on its way and this page is looked at. It only brings news: what an order looks like comes from
 * the server either way, and without a stream the store asks for it, as it did before there was one.
 */
import type { Order } from "../contracts/rest.ts";
import { type Api, ApiError, isAbort, passing } from "./api.ts";
import { frames } from "./sse.ts";

export interface OrderLinkOptions {
  api: Pick<Api, "open">;
  onOrder: (order: Order) => void;
  /** `live` has changed: whether orders come by themselves. */
  onLive: () => void;
  visible: () => boolean;
}

/** The server sends a keepalive every 10 seconds. */
const SILENCE = 25_000;
const STEPS = [1000, 2000, 5000, 15_000, 30_000];

export class OrderLink {
  /** Something came through the stream that is open now, so nothing between here and the server holds it back. */
  live = false;
  private readonly options: OrderLinkOptions;
  private life: AbortController | null = null;
  /** The newest step seen, for the server to go on from. */
  private last: string | undefined;
  /** This server gives this page no stream, for instance because it is older than the page. */
  private unknown = false;
  private go: (() => void) | null = null;

  constructor(options: OrderLinkOptions) {
    this.options = options;
  }

  want(on: boolean): void {
    if (!on) return this.close();
    if (this.life || this.unknown) return;
    this.life = new AbortController();
    void this.run(this.life);
  }

  close(): void {
    this.life?.abort();
    this.life = null;
    this.live = false;
    this.go?.();
  }

  /** The page is looked at again or the network is back: no need to wait any longer. */
  wake(): void {
    this.go?.();
  }

  private async run(life: AbortController): Promise<void> {
    for (let tries = 0; ; ) {
      const why = await this.read(life);
      if (life.signal.aborted) return;
      if (this.live) {
        this.live = false;
        tries = 0;
        this.options.onLive();
        if (life.signal.aborted) return;
      }
      if (why === "refused") return this.close();
      if (why === "time_limit") continue; // agreed beforehand, so it goes on at once
      // Nothing on the way, by the server's account, or enough other tabs that listen: asking again is not urgent. After
      // everything else it is, also after "signed_out": the next connection is refused, and that ends this page.
      const ms = why === "nothing_on_the_way" || why === "replaced" ? 30_000 : STEPS[Math.min(tries++, STEPS.length - 1)]! * (0.85 + Math.random() * 0.3);
      await new Promise<void>((done) => {
        const timer = setTimeout(done, ms);
        this.go = () => (clearTimeout(timer), done());
      });
      this.go = null;
      if (life.signal.aborted) return;
    }
  }

  /** One connection, to its end. */
  private async read(life: AbortController): Promise<string> {
    const quiet = new AbortController();
    let timer = setTimeout(() => quiet.abort(), SILENCE);
    const alive = () => {
      clearTimeout(timer);
      timer = setTimeout(() => quiet.abort(), SILENCE);
      // Nobody looks at this page any more. What comes now is for `wake`, or for the tab that is looked at.
      if (!this.options.visible()) this.close();
    };
    try {
      const answer = await this.options.api.open("orders/events", { signal: AbortSignal.any([life.signal, quiet.signal]), after: this.last });
      if (!answer.body) return "lost";
      for await (const frame of frames(answer.body, alive)) {
        if (life.signal.aborted) return "lost";
        const { v, data } = JSON.parse(frame.data) as { v?: number; data: Order & { reason?: string } };
        if (v !== 1) return this.give();
        if (frame.event === "stream.end") return data.reason ?? "lost";
        if (frame.event !== "order.status") continue;
        this.last = frame.id ?? this.last;
        const first = !this.live;
        this.live = true;
        this.options.onOrder(data);
        if (first && !life.signal.aborted) this.options.onLive();
      }
      return "lost";
    } catch (error) {
      if (error instanceof ApiError && !passing(error)) return this.give();
      if (passing(error) || isAbort(error) || error instanceof TypeError || error instanceof SyntaxError) return "lost";
      throw error;
    } finally {
      clearTimeout(timer);
    }
  }

  private give(): "refused" {
    this.unknown = true;
    return "refused";
  }
}
