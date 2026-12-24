"use client";

import { MotionConfig } from "motion/react";
import type { ReactNode } from "react";

/** Motion ignores the system's "reduce motion" setting unless told to follow it. */
export function MotionSettings({ children }: { children: ReactNode }) {
  return <MotionConfig reducedMotion="user">{children}</MotionConfig>;
}
