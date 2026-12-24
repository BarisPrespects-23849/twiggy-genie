import type { Metadata } from "next";

import { DemoClient } from "./demo-client";

export const metadata: Metadata = { title: { absolute: "Twiggy Genie" } };

export default function Page() {
  return <DemoClient />;
}
