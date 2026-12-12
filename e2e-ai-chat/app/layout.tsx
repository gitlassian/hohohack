import type { Metadata, Viewport } from "next";
import { Instrument_Sans } from "next/font/google";
import "@/styles/globals.css";

import { TooltipProvider } from "@/components/ui/tooltip";

// Quirky grotesque with ink traps: distinctive in headings, still plain at 12-14px UI sizes.
const sans = Instrument_Sans({ subsets: ["latin"], variable: "--font-instrument" });

export const metadata: Metadata = {
  title: "SafeShip",
  description: "A DevOps agent in a cage: it can be fooled, but it can't get out.",
};

export const viewport: Viewport = {
  themeColor: "#ffffff",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={sans.variable}>
      <body>
        <TooltipProvider>{children}</TooltipProvider>
      </body>
    </html>
  );
}
