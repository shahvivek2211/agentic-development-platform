import type { Metadata } from "next";

// Browser tab: "Agentic Development Platform | Review approval" (absolute: a parent layout with its own title would otherwise drop the prefix).
export const metadata: Metadata = { title: { absolute: "Agentic Development Platform | Review approval" } };

export default function Layout({ children }: { children: React.ReactNode }) {
  return children;
}
