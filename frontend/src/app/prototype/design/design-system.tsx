"use client";

import { Plus } from "lucide-react";
import { useState, type ReactNode } from "react";

import { Logo, Mark } from "@/components/brand/logo";
import { ChatActionsProvider } from "@/components/chat/actions";
import { Activity } from "@/components/chat/activity";
import { Composer } from "@/components/chat/composer";
import { Contains, Numbers, Receipt, VegMark } from "@/components/food/dish-facts";
import { DishPicture } from "@/components/food/dish-picture";
import { OrderCard } from "@/components/order/order-card";
import { Progress } from "@/components/order/progress";
import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";
import { Stepper } from "@/components/ui/stepper";
import { KINDS } from "@/fixtures/kinds";
import { screens } from "@/fixtures/screens";
import { foldEvents } from "@/lib/chat/reducer";
import { fromTimeline } from "@/lib/orders";

const COLOURS: [name: string, className: string, use: string][] = [
  ["Ground", "bg-ground", "The page"],
  ["Panel", "bg-panel", "Sidebar, order, sheets"],
  ["Raised", "bg-raised", "Cards, your messages, the message box"],
  ["Lifted", "bg-lifted", "Controls on a card"],
  ["Ink", "bg-ink", "Text"],
  ["Soft", "bg-soft", "Supporting text"],
  ["Faint", "bg-faint", "Labels"],
  ["Citrus", "bg-citrus", "The next step, and what is happening now"],
  ["Leaf", "bg-leaf", "A protection is on, or a step is done"],
  ["Saffron", "bg-saffron", "Needs your attention"],
  ["Chilli", "bg-chilli", "Blocked, failed or cancelled"],
];

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="py-10">
      <h2 className="type-heading mb-6 text-title">{title}</h2>
      {children}
    </section>
  );
}

const spicy = foldEvents(screens.recommendations.events);
const none = foldEvents(screens.alternatives.events);
const working = foldEvents(screens.working.events);
const way = foldEvents(screens["on-the-way"].events);
const stopped = foldEvents(screens.cancelled.events);
const dish = Object.values(spicy.dishes)[0]!;
const nothing = () => {};

export function DesignSystem() {
  const [count, setCount] = useState(2);
  return (
    <ChatActionsProvider value={{ send: nothing, startWith: nothing, setQuantity: nothing, addDish: nothing, cancelOrder: nothing, go: nothing }}>
      <main className="scroll-quiet h-full overflow-y-auto" tabIndex={0} aria-label="Design system">
        <div className="mx-auto max-w-[76rem] px-5 pb-16 md:px-10">
          <header className="py-12">
            <Logo />
            <h1 className="type-display mt-8 text-display">Design system</h1>
            <p className="mt-2 max-w-[60ch] text-soft">Charcoal, one orange, and food. The reasons for each choice are in docs/frontend-plan.md.</p>
          </header>

          <Section title="Colour">
            <ul className="grid grid-cols-2 gap-x-5 gap-y-7 md:grid-cols-4">
              {COLOURS.map(([name, className, use]) => (
                <li key={name}>
                  <div className={`h-20 rounded-control ring-1 ring-line ${className}`} />
                  <p className="mt-2 font-[620]">{name}</p>
                  <p className="text-small text-soft">{use}</p>
                </li>
              ))}
            </ul>
          </Section>

          <Section title="Type">
            <div className="space-y-5">
              <p className="type-display text-display">Good evening</p>
              <p className="type-display text-page">Page title, Rozha One 36</p>
              <p className="type-heading text-title">Panel heading or total, 26</p>
              <p className="type-heading text-lead">Section or dish name, 20</p>
              <p>What Genie says, 17</p>
              <p className="text-small">Facts and controls, 15</p>
              <p className="text-caption text-soft">Labels only, 14</p>
            </div>
          </Section>

          <Section title="Dishes">
            <p className="mb-7 max-w-[62ch] text-soft">All kinds of dish in the catalogue. One without a fitting photo is a tile with its name, never a picture of something else. The last one here does not exist, to show it.</p>
            <ul className="grid grid-cols-2 gap-x-4 gap-y-5 sm:grid-cols-4 lg:grid-cols-6">
              {[...KINDS, "Moonlight Pancakes"].map((d) => (
                <li key={d} className="text-small text-soft">
                  <DishPicture dish={d} sizes="200px" className="mb-1.5 aspect-[4/3] rounded-card" />
                  {d}
                </li>
              ))}
            </ul>
          </Section>

          <Section title="Buttons and quantity">
            <div className="flex flex-wrap items-center gap-3">
              <Button variant="primary" size="lg">
                Review order
              </Button>
              <Button>Add to cart</Button>
              <Button variant="outline">Send it again</Button>
              <Button variant="quiet">All orders</Button>
              <Button variant="text">Edit items</Button>
              <Button variant="danger">Cancel order</Button>
              <Button variant="primary" size="lg" disabled>
                Place order
              </Button>
              <Button size="icon" aria-label="Add">
                <Plus aria-hidden className="size-5" />
              </Button>
              <Stepper value={count} label="Aloo Paratha" onChange={(n) => setCount(Math.max(1, n))} />
            </div>
          </Section>

          <Section title="Message box">
            <div className="max-w-[44rem]">
              <Composer onSend={nothing} />
            </div>
          </Section>

          <Section title="Safety and facts">
            <div className="grid gap-10 md:grid-cols-2">
              <div className="space-y-3">
                <Notice tone="attention" title="No match for hakka noodles; nothing was added." />
                <Notice tone="blocked">This dish lists peanut, so it can&apos;t be added.</Notice>
                <Notice tone="info">No desserts deliver to you tonight.</Notice>
              </div>
              <div className="space-y-4">
                <p className="flex flex-wrap items-center gap-3 text-small">
                  <VegMark type="veg" /> Vegetarian <VegMark type="egg" /> Egg <VegMark type="nonveg" /> Not vegetarian
                </p>
                <Numbers dish={dish} />
                <Contains dish={dish} />
                <Receipt receipt={dish.receipt} />
              </div>
            </div>
          </Section>

          <Section title="Genie at work">
            <div className="grid gap-10 md:grid-cols-3">
              {[working, spicy, none].map((chat, i) => (
                <Activity key={i} turn={chat.turns[0]!} latest more={[]} />
              ))}
            </div>
          </Section>

          <Section title="Following an order">
            <div className="@container space-y-5">
              <OrderCard order={way.order!} />
              {[way, stopped].map((chat, i) => (
                <div key={i} className="rounded-stage bg-panel p-7">
                  <Progress order={fromTimeline(chat.order!, null)} />
                </div>
              ))}
            </div>
          </Section>

          <Section title="Brand">
            <div className="flex flex-wrap items-center gap-12">
              <Logo />
              {["size-24", "size-10", "size-6", "size-4"].map((size) => (
                <Mark key={size} className={size} />
              ))}
              <Mark lit className="size-10" />
            </div>
          </Section>
        </div>
      </main>
    </ChatActionsProvider>
  );
}
