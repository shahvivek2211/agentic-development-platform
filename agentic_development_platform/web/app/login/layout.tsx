import type { Metadata } from "next";

// Tab reads "Agentic Development Platform | Sign in" (absolute: a parent layout with its own title would otherwise drop the prefix).
export const metadata: Metadata = { title: { absolute: "Agentic Development Platform | Sign in" } };

export default function LoginLayout({ children }: { children: React.ReactNode }) {
  return children;
}
