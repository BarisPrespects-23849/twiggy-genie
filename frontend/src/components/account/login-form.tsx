"use client";

import Link from "next/link";
import { useState } from "react";

import { TextField } from "@/components/profile/fields";
import { Notice } from "@/components/ui/notice";
import { enter, type Refused } from "@/lib/live/account";

import { SubmitButton, useEarlySubmit } from "./submit";

export function LoginForm({ next, ended }: { next: string; ended: boolean }) {
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState<Refused | null>(null);
  const form = useEarlySubmit();
  return (
    <form
      ref={form}
      method="post"
      suppressHydrationWarning // the mark of an early submit
      className="group/form mt-8 space-y-5"
      onSubmit={async (e) => {
        e.preventDefault();
        if (busy) return;
        const given = new FormData(e.currentTarget);
        setBusy(true);
        const answer = await enter("login", { email: String(given.get("email")).trim(), password: String(given.get("password")) });
        // A full load, so that nothing of an earlier person stays in memory.
        if ("profile" in answer) return window.location.assign(next);
        setRefused(answer);
        setBusy(false);
      }}
    >
      {ended && !refused && (
        <Notice tone="info" title="Log in again to go on">
          Your session has ended. Your cart and your conversations are still there.
        </Notice>
      )}
      <div role="alert">
        {refused && (
          <Notice tone="blocked" title={refused.message}>
            {refused.code === "INVALID_CREDENTIALS" && "Check both, or create an account if you are new."}
          </Notice>
        )}
      </div>
      <TextField label="Email" name="email" type="email" autoComplete="email" required error={refused?.fields.email} />
      <TextField label="Password" name="password" type="password" autoComplete="current-password" required maxLength={128} />
      <SubmitButton text="Log in" doing="Logging in" busy={busy} />
      <p className="text-soft">
        New here?{" "}
        <Link href={next === "/" ? "/signup" : `/signup?next=${encodeURIComponent(next)}`} className="hit inline-block py-1 text-ink underline decoration-edge underline-offset-4 hover:decoration-citrus">
          Create an account
        </Link>
      </p>
    </form>
  );
}
