import { CloudOff } from "lucide-react";

import { Mark } from "@/components/brand/logo";

/**
 * The connection to the server. `offline`: the device has none. `catching-up`: events were missed and are being
 * fetched; the turn itself goes on at the server. `sending`: a message has not arrived yet.
 */
export type Link = "live" | "offline" | "catching-up" | "sending";

export function LinkStatus({ link }: { link: Link }) {
  return (
    <div role="status">
      {link === "offline" && (
        <p className="mb-3 flex items-start gap-3 rounded-control bg-saffron-wash px-4 py-3 text-small">
          <CloudOff aria-hidden className="mt-0.5 size-5 shrink-0 text-saffron" />
          You are offline. You can keep writing; nothing is sent until you are back.
        </p>
      )}
      {(link === "catching-up" || link === "sending") && (
        <p className="mb-3 flex items-center gap-3 rounded-control bg-raised px-4 py-3 text-small">
          <Mark lit className="size-5 shrink-0" />
          {link === "sending"
            ? "Twiggy can't be reached. Your message is kept, and we are trying again."
            : "Connection lost for a moment. Genie is still working, and the missing part is on its way."}
        </p>
      )}
    </div>
  );
}
