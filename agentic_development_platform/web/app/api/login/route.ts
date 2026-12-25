import { NextResponse } from "next/server";
import { COOKIE, MAX_AGE, safeEqual, sign } from "@/lib/session";

export async function POST(req: Request) {
  const { name, password } = (await req.json().catch(() => ({}))) as { name?: string; password?: string };
  const expected = process.env.FACTORY_WEB_PASSWORD;
  const secret = process.env.SESSION_SECRET;
  if (!expected || !secret) return NextResponse.json({ detail: "Sign-in is not configured on the server." }, { status: 503 });
  if (!name?.trim()) return NextResponse.json({ detail: "Enter your name so decisions show who made them." }, { status: 422 });
  if (!password || !safeEqual(password, expected)) return NextResponse.json({ detail: "That password is not right." }, { status: 401 });
  const token = await sign({ name: name.trim().slice(0, 80), exp: Date.now() + MAX_AGE * 1000 }, secret);
  const res = NextResponse.json({ ok: true });
  res.cookies.set(COOKIE, token, { httpOnly: true, sameSite: "lax", secure: process.env.NODE_ENV === "production", path: "/", maxAge: MAX_AGE });
  return res;
}
