import type { Metadata } from "next";
import { DM_Mono, DM_Sans, Heebo } from "next/font/google";
import "./globals.css";

const dmSans = DM_Sans({
  variable: "--font-dm-sans",
  subsets: ["latin", "latin-ext"],
});
const dmMono = DM_Mono({
  variable: "--font-dm-mono",
  subsets: ["latin"],
  weight: ["400", "500"],
});
// DM Sans has no Hebrew letters, so Hebrew text falls back to this.
const heebo = Heebo({ variable: "--font-heebo", subsets: ["hebrew"] });

export const metadata: Metadata = {
  title: "DocLens: ask any PDF, with receipts",
  description:
    "Ask questions about your PDFs. Every answer carries a quote you can check.",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html
      lang="en"
      dir="ltr"
      className={`${dmSans.variable} ${dmMono.variable} ${heebo.variable}`}
      suppressHydrationWarning
    >
      <body>{children}</body>
    </html>
  );
}
