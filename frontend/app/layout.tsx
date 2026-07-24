import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Stock Broker Agent",
  description: "AI-powered portfolio signals dashboard",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en">
      <body className="min-h-screen antialiased">{children}</body>
    </html>
  );
}
