import type { Metadata } from "next";
import { notFound, redirect } from "next/navigation";

import { LiveApp } from "@/components/live/live-app";
import { Unreachable } from "@/components/account/unreachable";
import { hereAt } from "@/lib/live/places";
import { cityNames, firstAnswers, whoIsHere } from "@/server/backend";

export const metadata: Metadata = { title: { absolute: "Twiggy Genie" } };

/** Every page of the signed-in app. From here on the browser changes pages by itself (LiveApp). */
export default async function Page({ params }: PageProps<"/[[...path]]">) {
  const { path = [] } = await params;
  const here = `/${path.join("/")}`;
  if (!hereAt(here)) notFound();
  let me, cities, first;
  try {
    const who = whoIsHere();
    [me, cities, first] = await Promise.all([who, cityNames(), firstAnswers(who)]);
  } catch {
    return <Unreachable />;
  }
  if (!me) redirect(`/session/ended${here === "/" ? "" : `?next=${encodeURIComponent(here)}`}`);
  // Another person's data never survives in the page of the next one: a new id is a new app.
  return (
    <div className="h-dvh overflow-hidden">
      <LiveApp key={me.id} me={me} cities={cities} start={serverTime()} first={first} />
    </div>
  );
}

const serverTime = () => Date.now();
