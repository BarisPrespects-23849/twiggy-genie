import { notFound } from "next/navigation";

import { screens, type ScreenName } from "@/fixtures/screens";

import { Prototype } from "./prototype";

export const dynamicParams = false;
export const generateStaticParams = () => Object.keys(screens).map((state) => ({ state }));

export default async function Page({ params }: { params: Promise<{ state: string }> }) {
  const { state } = await params;
  if (!(state in screens)) notFound();
  return <Prototype key={state} name={state as ScreenName} />;
}
