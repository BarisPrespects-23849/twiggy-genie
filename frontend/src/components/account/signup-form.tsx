"use client";

import Link from "next/link";
import { useState } from "react";

import { AllergensField, BudgetField, CityField, DietField, TextField, validBudget } from "@/components/profile/fields";
import { Notice } from "@/components/ui/notice";
import type { Diet } from "@/lib/contracts/rest";
import { enter, type Refused } from "@/lib/live/account";

import { SubmitButton, useEarlySubmit } from "./submit";

/** One page, because Genie can check no dish before it knows all of this. Nothing is chosen for the person. */
export function SignupForm({ next, cities }: { next: string; cities: string[] }) {
  const [diet, setDiet] = useState<Diet | null>(null);
  const [allergens, setAllergens] = useState<string[]>([]);
  const [budget, setBudget] = useState("500");
  const [city, setCity] = useState("");
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState<Refused | null>(null);
  const wrong = refused?.fields ?? {};
  const form = useEarlySubmit((el) => {
    const given = new FormData(el);
    setDiet(given.get("diet") as Diet | null);
    setAllergens(given.getAll("allergen").map(String));
    setBudget(String(given.get("budget")));
    setCity(String(given.get("city") ?? ""));
  });
  return (
    <form
      ref={form}
      method="post"
      suppressHydrationWarning // the mark of an early submit
      className="group/form mt-8 space-y-10"
      onSubmit={async (e) => {
        e.preventDefault();
        if (busy || !diet || !validBudget(budget)) return;
        const given = new FormData(e.currentTarget);
        const text = (name: string) => String(given.get(name)).trim();
        const other = text("other_allergen").toLowerCase(); // typed, but "Add" was not pressed: it counts
        setBusy(true);
        const answer = await enter("signup", {
          email: text("email"),
          password: String(given.get("password")),
          display_name: text("name"),
          diet,
          allergens: other && !allergens.includes(other) ? [...allergens, other] : allergens,
          default_budget: Number(budget),
          address: { label: text("label") || "Home", line1: text("line1"), city },
        });
        if ("profile" in answer) return window.location.assign(next);
        setRefused(answer);
        setBusy(false);
        window.scrollTo({ top: 0 });
      }}
    >
      <div role="alert" className="empty:hidden">
        {refused && (
          <Notice tone="blocked" title={refused.message}>
            {refused.code === "EMAIL_TAKEN" && (
              <Link href="/login" className="hit inline-block py-1 underline underline-offset-4">
                Log in instead
              </Link>
            )}
          </Notice>
        )}
      </div>
      <div className="grid gap-5 sm:grid-cols-2">
        <TextField label="Your name" name="name" autoComplete="given-name" required maxLength={80} error={wrong.display_name} className="sm:col-span-2" />
        <TextField label="Email" name="email" type="email" autoComplete="email" required error={wrong.email} />
        <TextField label="Password" name="password" type="password" autoComplete="new-password" required minLength={8} maxLength={128} hint="At least 8 characters" error={wrong.password} />
      </div>
      <DietField value={diet} onChange={setDiet} />
      <AllergensField value={allergens} onChange={setAllergens} />
      <BudgetField value={budget} onChange={setBudget} />
      <fieldset>
        <legend className="type-heading text-lead">Where food should go</legend>
        <p className="mt-1 text-small text-soft">Delivery times are worked out from the centre of the city.</p>
        <div className="mt-4 grid gap-5 sm:grid-cols-2">
          <TextField label="Address" name="line1" placeholder="Flat, building, street" autoComplete="street-address" required maxLength={200} error={wrong["address.line1"]} className="sm:col-span-2" />
          <CityField cities={cities} value={city} onChange={setCity} />
          <TextField label="Name for this address" name="label" defaultValue="Home" maxLength={40} error={wrong["address.label"]} />
        </div>
      </fieldset>
      <div>
        <SubmitButton text="Create account" doing="Creating your account" busy={busy} disabled={!validBudget(budget)} />
        <p className="mt-5 text-soft">
          Already have one?{" "}
          <Link href="/login" className="hit inline-block py-1 text-ink underline decoration-edge underline-offset-4 hover:decoration-citrus">
            Log in
          </Link>
        </p>
      </div>
    </form>
  );
}
