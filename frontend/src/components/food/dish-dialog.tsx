"use client";

import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Stepper } from "@/components/ui/stepper";
import type { DishCard } from "@/lib/contracts/chat";
import { rupees, spiceLabel } from "@/lib/format";

import { Contains, Numbers, Receipt } from "./dish-facts";
import { DishPicture } from "./dish-picture";

/** A closer look at one dish, and how many of it. `onAdd` says what the button does with it. */
export function DishDialog({
  dish,
  action,
  countable,
  warning,
  busy = false,
  onAdd,
  onClose,
}: {
  dish: DishCard;
  action: string;
  /** Choosing one of Genie's options always takes one; the number is changed in the cart. */
  countable: boolean;
  /** What else the button would do, such as replacing the cart. */
  warning?: string;
  busy?: boolean;
  onAdd: (quantity: number) => void;
  onClose: () => void;
}) {
  const [quantity, setQuantity] = useState(1);
  return (
    <Dialog open onClose={onClose} title={dish.name} picture={<DishPicture dish={dish.name} sizes="480px" className="aspect-[16/10] short:hidden" />}>
      <p className="mt-0.5 text-small text-soft">{dish.restaurant_name}</p>
      <Numbers dish={dish} className="mt-3" />
      <div className="mt-4 space-y-2">
        <Contains dish={dish} />
        {dish.spice !== null && <p className="pl-6 text-small text-soft">{spiceLabel(dish.spice)}</p>}
        <Receipt receipt={dish.receipt} />
      </div>
      {warning && <p className="mt-4 rounded-control bg-saffron-wash p-4 text-small">{warning}</p>}
      <div className="mt-6 flex gap-3">
        {countable && <Stepper value={quantity} canRemove={false} label={dish.name} onChange={setQuantity} className="h-14 rounded-card px-1" />}
        <Button
          variant="primary"
          size="lg"
          className="flex-1"
          disabled={busy}
          onClick={() => {
            onAdd(quantity);
            onClose();
          }}
        >
          {action}
          {countable && <span className="figures">{rupees(dish.price * quantity)}</span>}
        </Button>
      </div>
      <p className="mt-4 text-caption text-faint">The picture shows the kind of dish, not this restaurant&apos;s own.</p>
    </Dialog>
  );
}
