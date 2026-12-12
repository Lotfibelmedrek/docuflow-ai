
import { NextRequest, NextResponse } from "next/server";
import {
  REFRESH_COOKIE,
  clearSessionCookies,
  isSameOriginRequest,
  noStore,
  refreshBackendSession,
  setSessionCookies,
} from "@/lib/auth-server";

function invalidSession(): NextResponse {
  const response = NextResponse.json(
    { detail: "Session expired. Please sign in again." },
    { status: 401 },
  );

  clearSessionCookies(response);

  return noStore(response);
}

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

  if (!refreshToken) {
    const response = NextResponse.json(
      { detail: "Not authenticated." },
      { status: 401 },
    );

    clearSessionCookies(response);

    return noStore(response);
  }

  const result = await refreshBackendSession(refreshToken);

  if (!result.ok) {
    if (result.status === 409) {
      const response = NextResponse.json(
        { detail: "Refresh token rotation already in progress. Please retry." },
        { status: 409 },
      );

      return noStore(response);
    }

    if (
      result.status === 400 ||
      result.status === 401 ||
      result.status === 403
    ) {
      return invalidSession();
    }

    return noStore(
      NextResponse.json(
        { detail: "Authentication service is unavailable." },
        { status: 503 },
      ),
    );
  }

  const response = NextResponse.json({
    token_type: result.payload.token_type ?? "bearer",
    expires_in: result.payload.expires_in,
  });

  setSessionCookies(response, result.payload);

  return noStore(response);
}
