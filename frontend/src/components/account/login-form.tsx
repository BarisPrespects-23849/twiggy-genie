"use client";

import Link from "next/link";
import { useState } from "react";

import { TextField } from "@/components/profile/fields";
import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";
import { enter, type Refused } from "@/lib/live/account";

export function LoginForm({ next, ended }: { next: string; ended: boolean }) {
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState<Refused | null>(null);
  return (
    <form
      method="post"
      className="mt-8 space-y-5"
      onSubmit={async (e) => {
        e.preventDefault();
        if (busy) return;
        const form = new FormData(e.currentTarget);
        setBusy(true);
        const answer = await enter("login", { email: String(form.get("email")).trim(), password: String(form.get("password")) });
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
      <Button type="submit" variant="primary" size="lg" className="w-full" disabled={busy}>
        {busy ? "Logging in" : "Log in"}
      </Button>
      <p className="text-soft">
        New here?{" "}
        <Link href={next === "/" ? "/signup" : `/signup?next=${encodeURIComponent(next)}`} className="hit inline-block py-1 text-ink underline decoration-edge underline-offset-4 hover:decoration-citrus">
          Create an account
        </Link>
      </p>
    </form>
  );
}
