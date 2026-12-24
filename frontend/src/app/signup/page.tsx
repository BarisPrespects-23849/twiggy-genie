import type { Metadata } from "next";
import { redirect } from "next/navigation";

import { AccountFrame } from "@/components/account/frame";
import { SignupForm } from "@/components/account/signup-form";
import { Unreachable } from "@/components/account/unreachable";
import { cityNames, whoIsHere } from "@/server/backend";
import { safeNext } from "@/server/session";

export const metadata: Metadata = { title: "Create an account" };

export default async function Page({ searchParams }: PageProps<"/signup">) {
  const goal = safeNext((await searchParams).next);
  let me, cities;
  try {
    [me, cities] = await Promise.all([whoIsHere(), cityNames()]);
  } catch {
    return <Unreachable />;
  }
  if (me) redirect(goal);
  return (
    <AccountFrame title="Tell Genie how you eat" text="Every dish is checked against this before you see it. You can change all of it later.">
      <SignupForm next={goal} cities={cities} />
    </AccountFrame>
  );
}
