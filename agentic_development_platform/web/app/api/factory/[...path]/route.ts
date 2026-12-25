import { cookies } from "next/headers";
import { NextResponse } from "next/server";
import { COOKIE, verify } from "@/lib/session";

// Same-origin proxy to the Agentic Development Platform API. The browser never sees the API URL or key.
async function forward(req: Request, ctx: { params: Promise<{ path: string[] }> }) {
  const session = await verify((await cookies()).get(COOKIE)?.value, process.env.SESSION_SECRET);
  if (!session) return NextResponse.json({ detail: "Not signed in" }, { status: 401 });
  const base = process.env.FACTORY_API_URL;
  if (!base) return NextResponse.json({ detail: "FACTORY_API_URL is not set" }, { status: 503 });
  const { path } = await ctx.params;
  const url = `${base.replace(/\/$/, "")}/api/${path.map(encodeURIComponent).join("/")}${new URL(req.url).search}`;
  const hasBody = req.method !== "GET" && req.method !== "HEAD";
  try {
    const r = await fetch(url, {
      method: req.method,
      // The browser's own Content-Type is passed on, so a file upload keeps its multipart boundary. One file per request
      // (2 MB), far below the proxy's default 10 MB body limit.
      headers: { "Content-Type": req.headers.get("content-type") ?? "application/json", "X-API-Key": process.env.FACTORY_API_KEY ?? "", "X-Reviewer": session.name },
      body: hasBody ? await req.arrayBuffer() : undefined,
      cache: "no-store",
    });
    // Bytes, not text: attached images and documents come back through here too. The API's safety headers travel with them.
    const headers: Record<string, string> = { "Content-Type": r.headers.get("content-type") ?? "application/json" };
    for (const h of ["content-disposition", "x-content-type-options", "content-security-policy", "cache-control"]) {
      const v = r.headers.get(h);
      if (v) headers[h] = v;
    }
    return new NextResponse(r.status === 204 ? null : await r.arrayBuffer(), { status: r.status, headers });
  } catch {
    return NextResponse.json({ detail: "The Agentic Development Platform API is not reachable." }, { status: 502 });
  }
}

export { forward as GET, forward as POST, forward as DELETE };
