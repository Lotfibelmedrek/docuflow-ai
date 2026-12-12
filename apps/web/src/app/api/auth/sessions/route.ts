
import { NextRequest, NextResponse } from "next/server";
import {
  REFRESH_COOKIE,
  SESSION_COOKIE,
  clearSessionCookies,
  getBackendUrl,
  noStore,
  refreshBackendSession,
  setSessionCookies,
  type SessionPayload,
} from "@/lib/auth-server";

function invalidSession(): NextResponse {
  const response = NextResponse.json(
    { detail: "Not authenticated." },
    { status: 401 },
  );

  clearSessionCookies(response);

  return noStore(response);
}

function unavailable(): NextResponse {
  return noStore(
    NextResponse.json(
      { detail: "Authentication service is unavailable." },
      { status: 503 },
    ),
  );
}

export async function GET(request: NextRequest) {
  const refreshToken = request.cookies.get(REFRESH_COOKIE)?.value;
  let accessToken = request.cookies.get(SESSION_COOKIE)?.value;

  let refreshed: SessionPayload | null = null;

  try {
    if (!accessToken && refreshToken) {
      const result = await refreshBackendSession(refreshToken);

      if (!result.ok) {
        if (result.status === 409) {
          const response = NextResponse.json(
            {
              detail:
                "Refresh token rotation already in progress. Please retry.",
            },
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

        return unavailable();
      }

      refreshed = result.payload;
      accessToken = refreshed.access_token;
    }

    if (!accessToken) {
      return invalidSession();
    }

    const fetchSessions = async (token: string) => {
      const backendResponse = await fetch(
        getBackendUrl("/api/v1/auth/sessions"),
        {
          method: "GET",
          headers: {
            Authorization: `Bearer ${token}`,
          },
          cache: "no-store",
        },
      );

      const payload: unknown = await backendResponse
        .json()
        .catch(() => null);

      return { status: backendResponse.status, payload };
    };

    let result = await fetchSessions(accessToken);

    if (result.status === 401 && refreshToken && !refreshed) {
      const refreshResult =
        await refreshBackendSession(refreshToken);

      if (!refreshResult.ok) {
        if (refreshResult.status === 409) {
          const response = NextResponse.json(
            {
              detail:
                "Refresh token rotation already in progress. Please retry.",
            },
            { status: 409 },
          );

          return noStore(response);
        }

        if (
          refreshResult.status === 400 ||
          refreshResult.status === 401 ||
          refreshResult.status === 403
        ) {
          return invalidSession();
        }

        return unavailable();
      }

      refreshed = refreshResult.payload;
      accessToken = refreshed.access_token;
      result = await fetchSessions(accessToken);
    }

    const nextResponse = NextResponse.json(
      result.payload ?? { detail: "Invalid backend response." },
      { status: result.status },
    );

    if (refreshed && result.status !== 401) {
      setSessionCookies(nextResponse, refreshed);
    }

    if (result.status === 401) {
      clearSessionCookies(nextResponse);
    }

    return noStore(nextResponse);
  } catch {
    return unavailable();
  }
}
