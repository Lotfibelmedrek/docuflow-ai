
import { NextRequest, NextResponse } from "next/server";
import {
  REFRESH_COOKIE,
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

  const refreshToken = request.cookies.get(REFRESH_COOKIE)?.value;

  if (refreshToken) {
    try {
      await fetch(getBackendUrl("/api/v1/auth/logout"), {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          refresh_token: refreshToken,
        }),
        cache: "no-store",
      });
    } catch {
      // Clear the local session even if the backend is unreachable.
    }
  }

  const response = NextResponse.json({
    message: "Logged out successfully.",
  });

  clearSessionCookies(response);

  return noStore(response);
}
