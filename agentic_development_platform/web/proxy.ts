import { NextResponse, type NextRequest } from "next/server";
import { COOKIE, verify } from "@/lib/session";

// Next.js 16 calls this file "proxy". It is a default export so the file can be renamed to src/proxy.ts as-is.
// Everything except the login page, the login/logout endpoints and static files needs a valid session.
export default async function proxy(req: NextRequest) {
  const session = await verify(req.cookies.get(COOKIE)?.value, process.env.SESSION_SECRET);
  if (session) return NextResponse.next();
  if (req.nextUrl.pathname.startsWith("/api/")) return NextResponse.json({ detail: "Not signed in" }, { status: 401 });
  const url = req.nextUrl.clone();
  url.pathname = "/login";
  url.search = "";
  return NextResponse.redirect(url);
}

export const config = { matcher: ["/((?!login|api/login|api/logout|_next/static|_next/image|favicon.ico|icon.svg).*)"] };
