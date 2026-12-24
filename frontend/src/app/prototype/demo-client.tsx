"use client";

import dynamic from "next/dynamic";
import { useState } from "react";

/** Only in the browser: the demo starts at the visitor's own time of day. */
const Demo = dynamic(() => import("./demo").then((m) => m.Demo), { ssr: false });

export function DemoClient() {
  const [run, setRun] = useState(0);
  return <Demo key={run} onRestart={() => setRun(run + 1)} />;
}
