import type { Metadata } from "next";
import { redirect } from "next/navigation";

import { AccountFrame } from "@/components/account/frame";
import { LoginForm } from "@/components/account/login-form";
import { whoIsHere } from "@/server/backend";
import { safeNext } from "@/server/session";

export const metadata: Metadata = { title: "Log in" };

export default async function Page({ searchParams }: PageProps<"/login">) {
  const { next, ended } = await searchParams;
  const goal = safeNext(next);
  if (await whoIsHere().catch(() => null)) redirect(goal);
  return (
    <AccountFrame title="Welcome back" text="Log in to see your conversations, your cart and your orders.">
      <LoginForm next={goal} ended={ended === "1"} />
    </AccountFrame>
  );
}
