import type { Metadata } from "next";
import { cookies } from "next/headers";
import { Shell } from "@/components/shell";
import { COOKIE, verify } from "@/lib/session";

export const dynamic = "force-dynamic";

// A plain-string title here would stop the "Agentic Development Platform | %s" template from reaching the pages below, so this
// layout repeats the template. `default` is the overview's tab; the root layout's template adds "Agentic Development Platform | ".
export const metadata: Metadata = { title: { default: "Overview", template: "Agentic Development Platform | %s" } };

export default async function AppLayout({ children }: { children: React.ReactNode }) {
  const session = await verify((await cookies()).get(COOKIE)?.value, process.env.SESSION_SECRET);
  return <Shell userName={session?.name ?? "Reviewer"}>{children}</Shell>;
}
