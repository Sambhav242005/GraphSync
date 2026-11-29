import type { Metadata } from "next";
import type { ReactNode } from "react";
import "./tokens.css";
import "./workspace.css";

export const metadata: Metadata = {
  title: "GraphSync",
  description: "A branch-aware software factory",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return <html lang="en"><body>{children}</body></html>;
}
