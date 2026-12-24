"use client";

import { MapPin, Plus } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { cn } from "@/lib/cn";
import type { Address, AddressIn } from "@/lib/contracts/rest";

import { CityField, TextField } from "./fields";

/** What the live app can do with addresses. Each returns once the server has answered; false: it did not work. */
export interface AddressActions {
  cities: string[];
  add: (address: AddressIn) => Promise<boolean>;
  choose: (id: string) => Promise<boolean>;
  remove: (id: string) => Promise<boolean>;
}

/** Orders go to the chosen address and nowhere else: no message and no restaurant text can name another. */
export function Addresses({ addresses, disabled, actions }: { addresses: Address[]; disabled: boolean; actions: AddressActions }) {
  const [adding, setAdding] = useState(false);
  const [busy, setBusy] = useState(false);
  const run = async (work: Promise<boolean>) => {
    setBusy(true);
    await work;
    setBusy(false);
  };
  const off = disabled || busy;
  return (
    <section aria-labelledby="address">
      <h2 id="address" className="type-heading text-lead">
        Delivery address
      </h2>
      <p className="mt-1 text-small text-soft">Orders go to the chosen one. Its city decides which restaurants you see.</p>
      <ul className="mt-4 space-y-2.5">
        {addresses.map((a) => (
          <li key={a.id} className={cn("rounded-card bg-panel p-4 ring-2 ring-transparent ring-inset", a.is_default && "bg-raised ring-citrus")}>
            <p className="flex gap-3">
              <MapPin aria-hidden className={cn("mt-1 size-[18px] shrink-0", a.is_default ? "text-citrus" : "text-soft")} />
              <span className="min-w-0 [overflow-wrap:anywhere]">
                <span className="block font-[620]">{a.label}</span>
                <span className="block text-soft">
                  {a.line1}, {a.city}
                </span>
                {a.is_default && <span className="block text-small text-citrus">Orders go here</span>}
              </span>
            </p>
            {!a.is_default && (
              <p className="-mb-2 flex gap-5 pl-[30px]">
                <Button variant="text" size="bare" disabled={off} onClick={() => run(actions.choose(a.id))}>
                  Deliver here<span className="sr-only">: {a.label}</span>
                </Button>
                <Button variant="text" size="bare" disabled={off} onClick={() => run(actions.remove(a.id))}>
                  Remove<span className="sr-only"> {a.label}</span>
                </Button>
              </p>
            )}
          </li>
        ))}
      </ul>
      <Button className="mt-3" disabled={off} onClick={() => setAdding(true)}>
        <Plus aria-hidden className="size-[18px]" />
        Add an address
      </Button>
      {adding && <NewAddress cities={actions.cities} onAdd={actions.add} onClose={() => setAdding(false)} />}
    </section>
  );
}

function NewAddress({ cities, onAdd, onClose }: { cities: string[]; onAdd: AddressActions["add"]; onClose: () => void }) {
  const [address, setAddress] = useState<AddressIn>({ label: "", line1: "", city: "" });
  const [busy, setBusy] = useState(false);
  const set = (change: Partial<AddressIn>) => setAddress({ ...address, ...change });
  return (
    <Dialog open onClose={onClose} title="Add an address">
      <form
        className="mt-4 space-y-4"
        onSubmit={async (e) => {
          e.preventDefault();
          e.stopPropagation(); // it stands inside the preferences form in the React tree
          setBusy(true);
          if (await onAdd(address)) onClose();
          else setBusy(false);
        }}
      >
        <TextField label="Name" placeholder="Work" required maxLength={40} value={address.label} onChange={(e) => set({ label: e.target.value })} />
        <TextField label="Address" placeholder="Flat, building, street" required maxLength={200} autoComplete="street-address" value={address.line1} onChange={(e) => set({ line1: e.target.value })} />
        <CityField cities={cities} value={address.city} onChange={(city) => set({ city })} />
        <p className="text-small text-faint">Delivery times are worked out from the centre of the city.</p>
        <Button type="submit" variant="primary" size="lg" className="w-full" disabled={busy}>
          Deliver here from now on
        </Button>
      </form>
    </Dialog>
  );
}
