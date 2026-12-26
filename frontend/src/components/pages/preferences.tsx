"use client";

import { MapPin } from "lucide-react";
import { useState } from "react";

import { Addresses, type AddressActions } from "@/components/profile/addresses";
import { AllergensField, BudgetField, DietField, validBudget } from "@/components/profile/fields";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/cn";
import type { ChatRestrictions, Me, ProfilePatch } from "@/lib/contracts/rest";
import { allergenName } from "@/lib/format";

import { Page } from "./page";

const DIET = { veg: "Vegetarian dishes only", jain: "Jain dishes only", eggetarian: "No meat or fish", nonveg: "All dishes" } as const;

/** The profile the server checks every dish against. Nothing here is guessed from chats: those are listed apart. */
export function Preferences({
  me,
  restrictions,
  offline,
  addresses,
  onSave,
  onRelease,
}: {
  me: Me;
  restrictions: ChatRestrictions;
  offline: boolean;
  /** Without it the address is only shown. */
  addresses?: AddressActions;
  onSave: (patch: ProfilePatch) => void;
  /** Stops applying something said in a chat. Only the signed-in person can do this, never Genie. */
  onRelease: (what: { allergen: string } | "diet") => void;
}) {
  const saved = [...me.profile.allergens, ...me.profile.extra_allergens];
  const [diet, setDiet] = useState(me.profile.diet);
  const [allergens, setAllergens] = useState(saved);
  const [budget, setBudget] = useState(String(me.profile.default_budget));
  const amount = Number(budget);
  const same = [...allergens].sort().join("|") === [...saved].sort().join("|");
  const changed = diet !== me.profile.diet || !same || amount !== me.profile.default_budget;
  const address = me.default_address;
  const said = restrictions.allergens.length > 0 || restrictions.diet !== null;

  return (
    <Page>
      <h1 tabIndex={-1} className="outline-none type-display text-page">Preferences</h1>
      <p className="mt-2 max-w-[60ch] text-soft">Every dish is checked against these before Genie shows it or adds it to your cart.</p>
      <form
        className="mt-8 grid gap-x-16 gap-y-10 lg:grid-cols-[minmax(0,1fr)_20rem]"
        onSubmit={(e) => {
          e.preventDefault();
          const other = String(new FormData(e.currentTarget).get("other_allergen")).trim().toLowerCase(); // typed, but not added yet
          onSave({ diet, allergens: other && !allergens.includes(other) ? [...allergens, other] : allergens, default_budget: amount });
        }}
      >
        <div className="space-y-10">
          <DietField value={diet} onChange={setDiet} />
          <AllergensField value={allergens} onChange={setAllergens} />
          {said && (
            <section aria-labelledby="said" className="rounded-card bg-panel p-4">
              <h2 id="said" className="text-small text-soft">
                You also told Genie in a chat. It applies to every conversation:
              </h2>
              <ul className="mt-1">
                {restrictions.diet && (
                  <li className="flex items-center justify-between gap-4">
                    <span className="font-[620]">{DIET[restrictions.diet]}</span>
                    <Button variant="text" size="bare" disabled={offline} onClick={() => onRelease("diet")}>
                      Back to my usual diet
                    </Button>
                  </li>
                )}
                {restrictions.allergens.map((a) => (
                  <li key={a} className="flex items-center justify-between gap-4">
                    <span className="min-w-0 font-[620] [overflow-wrap:anywhere]">No {allergenName(a)}</span>
                    <Button variant="text" size="bare" disabled={offline} onClick={() => onRelease({ allergen: a })}>
                      Stop avoiding<span className="sr-only"> {allergenName(a)}</span>
                    </Button>
                  </li>
                ))}
              </ul>
            </section>
          )}
          {!!restrictions.this_order?.length && (
            <section aria-labelledby="this-order" className="rounded-card bg-panel p-4">
              <h2 id="this-order" className="text-small text-soft">
                Left out of your next order only, for somebody who eats with you:
              </h2>
              <ul className="mt-1">
                {restrictions.this_order.map((a) => (
                  <li key={a} className="flex items-center justify-between gap-4">
                    <span className="min-w-0 font-[620] [overflow-wrap:anywhere]">No {allergenName(a)}</span>
                    <Button variant="text" size="bare" disabled={offline} onClick={() => onRelease({ allergen: a })}>
                      Stop avoiding<span className="sr-only"> {allergenName(a)}</span>
                    </Button>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </div>

        <div className="space-y-10">
          <BudgetField value={budget} onChange={setBudget} />
          {addresses ? (
            <Addresses addresses={me.addresses} disabled={offline} actions={addresses} />
          ) : (
            address && (
              <section aria-labelledby="address">
                <h2 id="address" className="type-heading text-lead">
                  Delivery address
                </h2>
                <p className="mt-3 flex gap-3 rounded-card bg-panel p-4">
                  <MapPin aria-hidden className="mt-1 size-[18px] shrink-0 text-soft" />
                  <span>
                    <span className="block font-[620]">{address.label}</span>
                    <span className="block text-soft">
                      {address.line1}, {address.city}
                    </span>
                  </span>
                </p>
              </section>
            )
          )}
        </div>

        <div className={cn("flex flex-wrap items-center gap-4 py-4 lg:col-span-2", changed && "sticky bottom-0 bg-ground")}>
          <Button type="submit" variant="primary" size="lg" disabled={!changed || !validBudget(budget) || offline}>
            Save preferences
          </Button>
          {!changed && <p className="text-small text-faint">Everything is saved.</p>}
        </div>
      </form>
    </Page>
  );
}
