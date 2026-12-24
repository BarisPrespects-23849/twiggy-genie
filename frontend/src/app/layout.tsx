import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";

import { MotionSettings } from "@/components/motion";

import "./globals.css";

export const metadata: Metadata = {
  title: { default: "Twiggy Genie", template: "%s | Twiggy Genie" },
  description: "Order food by saying what you want. Every dish is checked against your diet, allergies and budget.",
};

export const viewport: Viewport = {
  themeColor: "#141211",
  viewportFit: "cover",
  // Android Chrome shrinks the page above the keyboard; iOS is handled in the shell.
  interactiveWidget: "resizes-content",
};

/** Every page is made on request: its scripts carry the nonce of the content security policy (src/proxy.ts). */
export const dynamic = "force-dynamic";

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en-IN">
      <body>
        <MotionSettings>{children}</MotionSettings>
      </body>
    </html>
  );
}
