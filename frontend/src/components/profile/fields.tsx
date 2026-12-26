"use client";

import { Check, X } from "lucide-react";
import { useEffect, useId, useRef, useState, type ComponentProps } from "react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/cn";
import type { Diet } from "@/lib/contracts/rest";
import { allergenName, rupees } from "@/lib/format";

/** The fields of a profile, the same when signing up and later in the preferences. */

const DIETS: [Diet, string, string][] = [
  ["veg", "Vegetarian", "No meat, fish or egg"],
  ["eggetarian", "Vegetarian and egg", "No meat or fish"],
  ["jain", "Jain", "Only dishes marked Jain friendly"],
  ["nonveg", "Everything", "All dishes"],
];
/** The seven the catalogue lists (backend/app/domain/policy.py). */
const ALLERGENS = ["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"];
/** The server's own limit (backend/app/domain/constants.py). */
const MAX_BUDGET = 100_000;
const BUDGETS = [300, 500, 800, 1200];

export const validBudget = (budget: string) => {
  const amount = Number(budget);
  return Number.isInteger(amount) && amount >= 1 && amount <= MAX_BUDGET;
};

export function DietField({ value, onChange }: { value: Diet | null; onChange: (diet: Diet) => void }) {
  return (
    <fieldset>
      <legend className="type-heading text-lead">What you eat</legend>
      <div className="mt-4 grid gap-2.5 sm:grid-cols-2">
        {DIETS.map(([diet, title, text]) => (
          <label
            key={diet}
            className={cn(
              "flex cursor-pointer items-start gap-3 rounded-card bg-panel p-4 ring-2 ring-transparent ring-inset hover:bg-raised has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-citrus",
              value === diet && "bg-raised ring-citrus",
            )}
          >
            <input type="radio" name="diet" value={diet} required checked={value === diet} onChange={() => onChange(diet)} className="sr-only" />
            <span className="min-w-0 flex-1">
              <span className="block font-[620]">{title}</span>
              <span className="block text-small text-soft">{text}</span>
            </span>
            {value === diet && <Check aria-hidden className="mt-0.5 size-5 text-citrus" />}
          </label>
        ))}
      </div>
    </fieldset>
  );
}

const pill = "flex h-11 cursor-pointer items-center gap-2 rounded-full bg-panel px-4 hover:bg-raised has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-citrus";

/** `value` holds both kinds: the seven the catalogue lists and whatever else the person named. */
export function AllergensField({ value, onChange }: { value: string[]; onChange: (allergens: string[]) => void }) {
  const [other, setOther] = useState("");
  const typed = useRef<HTMLInputElement>(null);
  // Written before the scripts ran: the next drawing would empty the box.
  useEffect(() => setOther(typed.current!.value), []);
  const id = useId();
  const own = value.filter((a) => !ALLERGENS.includes(a));
  const add = () => {
    const term = other.trim().toLowerCase();
    if (term && !value.includes(term)) onChange([...value, term]);
    setOther("");
  };
  return (
    <fieldset>
      <legend className="type-heading text-lead">What you avoid</legend>
      <p className="mt-1 text-small text-soft">Dishes that list one of these are never shown or added. Listings come from the restaurants and are not a guarantee.</p>
      <div className="mt-4 flex flex-wrap gap-2.5">
        {ALLERGENS.map((a) => {
          const on = value.includes(a);
          return (
            <label key={a} className={cn(pill, on && "bg-ink font-[620] text-ground hover:bg-soft")}>
              <input type="checkbox" name="allergen" value={a} checked={on} onChange={() => onChange(on ? value.filter((x) => x !== a) : [...value, a])} className="sr-only" />
              {on && <Check aria-hidden className="size-4" strokeWidth={3} />}
              <span className="first-letter:uppercase">{allergenName(a)}</span>
            </label>
          );
        })}
        {own.map((a) => (
          <button key={a} type="button" onClick={() => onChange(value.filter((x) => x !== a))} className={cn(pill, "bg-ink font-[620] text-ground hover:bg-soft")}>
            <span className="first-letter:uppercase">{allergenName(a)}</span>
            <X aria-hidden className="size-4" strokeWidth={3} />
            <span className="sr-only">: remove</span>
          </button>
        ))}
      </div>
      <div className="mt-4 flex max-w-[26rem] items-end gap-2.5">
        <div className="min-w-0 flex-1">
          <label htmlFor={id} className="text-small text-soft">
            Something else
          </label>
          <input
            id={id}
            ref={typed}
            name="other_allergen"
            value={other}
            maxLength={40}
            placeholder="Sesame"
            onChange={(e) => setOther(e.target.value)}
            onKeyDown={(e) => {
              if (e.key !== "Enter") return;
              e.preventDefault(); // it adds the word, it does not send the form
              add();
            }}
            className={box}
          />
        </div>
        <Button className="h-12" disabled={!other.trim()} onClick={add}>
          Add
        </Button>
      </div>
      <p className="mt-2 text-small text-faint">Restaurants don&apos;t list these, so they can only be matched against dish names.</p>
    </fieldset>
  );
}

const box =
  "mt-1.5 h-12 w-full rounded-control border border-edge/70 bg-panel px-4 outline-none placeholder:text-faint focus:border-citrus aria-invalid:border-chilli";

export function BudgetField({ value, onChange }: { value: string; onChange: (budget: string) => void }) {
  const valid = validBudget(value);
  return (
    <fieldset>
      <legend className="type-heading text-lead">Usual budget for one order</legend>
      <p className="mt-1 text-small text-soft">Above it, Genie asks you before it orders. Above ₹2,000 it always asks.</p>
      <div className="mt-4 flex flex-wrap items-center gap-2.5">
        <label className="flex h-12 items-center gap-1 rounded-control border border-edge/70 bg-panel px-4 focus-within:border-citrus">
          <span aria-hidden>₹</span>
          <span className="sr-only">Usual budget in rupees</span>
          <input
            inputMode="numeric"
            name="budget"
            value={value}
            onChange={(e) => onChange(e.target.value.replace(/\D/g, "").slice(0, 6))}
            aria-invalid={!valid}
            aria-describedby={valid ? undefined : "budget-hint"}
            className="figures w-24 bg-transparent font-[620] outline-none"
          />
        </label>
        {BUDGETS.map((b) => (
          <Button key={b} variant={Number(value) === b ? "secondary" : "quiet"} onClick={() => onChange(String(b))} className="figures">
            {rupees(b)}
          </Button>
        ))}
      </div>
      {!valid && (
        <p id="budget-hint" className="mt-2 text-small text-saffron">
          Enter an amount from ₹1 to {rupees(MAX_BUDGET)}.
        </p>
      )}
    </fieldset>
  );
}

/** One line of text with its name above it and what is wrong below. */
export function TextField({ label, hint, error, className, ...input }: { label: string; hint?: string; error?: string } & ComponentProps<"input">) {
  const id = useId();
  const below = error ?? hint;
  return (
    <div className={className}>
      <label htmlFor={id} className="text-small font-[620]">
        {label}
      </label>
      <input id={id} aria-invalid={error ? true : undefined} aria-describedby={below ? `${id}-below` : undefined} className={box} {...input} />
      {below && (
        <p id={`${id}-below`} className={cn("mt-1.5 text-small", error ? "text-chilli" : "text-faint")}>
          {below}
        </p>
      )}
    </div>
  );
}

export function CityField({ cities, value, onChange }: { cities: string[]; value: string; onChange: (city: string) => void }) {
  const id = useId();
  return (
    <div>
      <label htmlFor={id} className="text-small font-[620]">
        City
      </label>
      <select id={id} name="city" required value={value} onChange={(e) => onChange(e.target.value)} className={cn(box, "appearance-auto")}>
        <option value="" disabled>
          Choose a city
        </option>
        {cities.map((c) => (
          <option key={c}>{c}</option>
        ))}
      </select>
    </div>
  );
}
