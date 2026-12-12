
import { NextRequest, NextResponse } from "next/server";
import {
  SESSION_COOKIE,
  clearSessionCookies,
  getBackendUrl,
  isSameOriginRequest,
  noStore,
} from "@/lib/auth-server";

export async function POST(request: NextRequest) {
  if (!isSameOriginRequest(request)) {
    return noStore(
      NextResponse.json(
        { detail: "Invalid request origin." },
        { status: 403 },
      ),
    );
  }

  const accessToken = request.cookies.get(SESSION_COOKIE)?.value;

  const backendUrl = getBackendUrl("/api/v1/auth/logout-all");

  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };

  if (accessToken) {
    headers.Authorization = `Bearer ${accessToken}`;
  }

  try {
    await fetch(backendUrl, {
      method: "POST",
      headers,
      cache: "no-store",
    });
  } catch {
    // Clear the local session even if the backend is unreachable.
  }

  const response = NextResponse.json({
    message: "Logged out successfully.",
  });

  clearSessionCookies(response);

  return noStore(response);
}
