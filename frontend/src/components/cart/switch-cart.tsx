"use client";

import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";

/** One order comes from one restaurant. The old cart goes only after this yes. */
export function SwitchCart({ dish, reason, onConfirm, onClose }: { dish: string; reason: string; onConfirm: () => void; onClose: () => void }) {
  return (
    <Dialog open onClose={onClose} title="Start a new cart?">
      <p className="mt-2 text-soft">
        {reason} Adding {dish} removes what is in your cart now.
      </p>
      <div className="mt-6 flex flex-wrap gap-3">
        <Button size="lg" className="flex-1" onClick={onClose}>
          Keep my cart
        </Button>
        <Button variant="primary" size="lg" className="flex-1" onClick={onConfirm}>
          Start a new cart
        </Button>
      </div>
    </Dialog>
  );
}
