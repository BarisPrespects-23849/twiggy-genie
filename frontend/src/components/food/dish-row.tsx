"use client";

import { useState } from "react";

import { Button } from "@/components/ui/button";
import type { DishCard } from "@/lib/contracts/chat";

import { DishDialog } from "./dish-dialog";
import { Contains, Numbers } from "./dish-facts";
import { DishPicture } from "./dish-picture";

/** A dish in a list: quieter than an option card, for menus and for dishes nobody asked for. */
export function DishRow({
  dish,
  action,
  onAction,
  number,
  showRestaurant = true,
}: {
  dish: DishCard;
  action: string;
  onAction: (quantity: number) => void;
  number?: number;
  showRestaurant?: boolean;
}) {
  const [open, setOpen] = useState(false);
  return (
    <li className="flex items-center gap-4 rounded-card bg-raised p-3">
      <DishPicture dish={dish.name} sizes="144px" className="size-20 shrink-0 rounded-control @lg:size-24" />
      <div className="min-w-0 flex-1 @lg:flex @lg:items-center @lg:gap-4">
        <div className="min-w-0 flex-1">
          <h4 className="leading-snug font-[620]">
            {number !== undefined && <span className="figures text-faint">{number}. </span>}
            <button type="button" onClick={() => setOpen(true)} className="hit text-left hover:underline hover:decoration-edge hover:underline-offset-4">
              {dish.name}
            </button>
          </h4>
          <Numbers dish={dish} className="mt-0.5" />
          <Contains dish={dish} />
          {showRestaurant && <p className="text-small text-soft">{dish.restaurant_name}</p>}
        </div>
        <Button onClick={() => onAction(1)} aria-label={`${action}: ${dish.name}`} className="mt-3 @max-lg:w-full @lg:mt-0">
          {action}
        </Button>
      </div>
      {open && (
        <DishDialog dish={dish} action={action} countable={number === undefined} onAdd={onAction} onClose={() => setOpen(false)} />
      )}
    </li>
  );
}
