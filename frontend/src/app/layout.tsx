import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";
import { preload } from "react-dom";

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

/** The font of the greeting. Found only in the style sheet, it came after the first drawing and the line broke anew. */
const DISPLAY = new URL("@fontsource/rozha-one/files/rozha-one-latin-400-normal.woff2", import.meta.url).pathname;

export default function RootLayout({ children }: { children: ReactNode }) {
  preload(DISPLAY, { as: "font", type: "font/woff2", crossOrigin: "anonymous" });
  return (
    <html lang="en-IN">
      <body>{children}</body>
    </html>
  );
}
