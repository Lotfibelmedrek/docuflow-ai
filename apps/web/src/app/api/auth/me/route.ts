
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

type BackendResult = {
  status: number;
  payload: unknown;
};

async function fetchMe(accessToken: string): Promise<BackendResult> {
  const response = await fetch(
    getBackendUrl("/api/v1/auth/me"),
    {
      method: "GET",
      headers: {
        Authorization: `Bearer ${accessToken}`,
      },
      cache: "no-store",
    },
  );

  const payload: unknown = await response
    .json()
    .catch(() => null);

  return {
    status: response.status,
    payload,
  };
}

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

    let result = await fetchMe(accessToken);

    if (result.status === 401 && refreshToken) {
      const refreshResult = await refreshBackendSession(refreshToken);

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
      result = await fetchMe(accessToken);
    }

    const response = NextResponse.json(
      result.payload ?? { detail: "Invalid backend response." },
      { status: result.status },
    );

    if (refreshed) {
      setSessionCookies(response, refreshed);
    }

    if (result.status === 401 || result.status === 403) {
      clearSessionCookies(response);
    }

    return noStore(response);
  } catch {
    return unavailable();
  }
}
