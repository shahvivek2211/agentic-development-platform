import type { Metadata } from "next";

// Browser tab: "Agentic Development Platform | REQ-…" (absolute: a parent layout with its own title would otherwise drop the prefix). The title text lives in the API, so the tab shows the ID.
export async function generateMetadata({ params }: { params: Promise<{ id: string }> }): Promise<Metadata> {
  const { id } = await params;
  return { title: { absolute: `Agentic Development Platform | ${decodeURIComponent(id)}` } };
}

export default function Layout({ children }: { children: React.ReactNode }) {
  return children;
}
