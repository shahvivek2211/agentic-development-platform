import type { Metadata } from "next";

// Browser tab: "Agentic Development Platform | analyst-agent" (absolute: a parent layout with its own title would otherwise drop the prefix). Agent ids are stable; unknown ones show as "Agent".
const NAMES: Record<string, string> = { analyst: "analyst-agent", iris: "inbox-agent", cora: "coding-agent", tess: "testing-agent", data: "data-agent" };

export async function generateMetadata({ params }: { params: Promise<{ id: string }> }): Promise<Metadata> {
  const { id } = await params;
  return { title: { absolute: `Agentic Development Platform | ${NAMES[id] ?? "Agent"}` } };
}

export default function Layout({ children }: { children: React.ReactNode }) {
  return children;
}
