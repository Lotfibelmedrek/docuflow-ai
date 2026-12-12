
import { NextRequest, NextResponse } from "next/server";

export const SESSION_COOKIE = "docuflow_session";
export const REFRESH_COOKIE = "docuflow_refresh";

const DEFAULT_SESSION_DURATION = 30 * 60;
const REFRESH_DURATION = 30 * 24 * 60 * 60;

export type SessionPayload = {
  access_token: string;
  refresh_token: string;
  token_type?: string;
  expires_in?: number;
  user?: unknown;
  workspace?: unknown;
};

export type RefreshResult =
  | { ok: true; payload: SessionPayload }
  | { ok: false; status: number };

type ForwardAuthOptions = {
  expectSession?: boolean;
};

export function isSameOriginRequest(request: NextRequest): boolean {
  const origin = request.headers.get("origin");

  if (!origin) {
    // Browsers omit Origin on same-origin GET/HEAD fetches. Those safe
    // methods never mutate state, so a missing header is fine;
    // state-changing methods still require an exact origin match.
    return request.method === "GET" || request.method === "HEAD";
  }

  return origin === request.nextUrl.origin;
}

export function getBackendUrl(path: string): string {
  const baseUrl = process.env.DOCUFLOW_API_URL;

  if (!baseUrl) {
    throw new Error("DOCUFLOW_API_URL is not configured.");
  }

  return `${baseUrl.replace(/\/+$/, "")}${path}`;
}

function isSessionPayload(payload: unknown): payload is SessionPayload {
  if (!payload || typeof payload !== "object") {
    return false;
  }

  const value = payload as Record<string, unknown>;

  return (
    typeof value.access_token === "string" &&
    typeof value.refresh_token === "string"
  );
}

function cookieOptions(maxAge: number) {
  return {
    httpOnly: true,
    secure: process.env.NODE_ENV === "production",
    sameSite: "lax" as const,
    path: "/",
    maxAge,
  };
}

export function noStore(response: NextResponse): NextResponse {
  response.headers.set("Cache-Control", "no-store");
  response.headers.set("Pragma", "no-cache");

  return response;
}

function forwardedRequestHeaders(
  request: NextRequest,
): Record<string, string> {
  const headers: Record<string, string> = {};

  // Use the right-most address from the proxy chain: it is the one
  // added by the closest trusted proxy, not a client-supplied prefix.
  const forwardedFor = request.headers.get("x-forwarded-for");
  const realIp = request.headers.get("x-real-ip");

  const clientAddress =
    realIp?.trim() ||
    forwardedFor
      ?.split(",")
      .map((part) => part.trim())
      .filter(Boolean)
      .at(-1);

  if (clientAddress) {
    headers["X-Real-IP"] = clientAddress;
  }

  const proxySecret = process.env.DOCUFLOW_PROXY_SECRET;

  if (proxySecret) {
    headers["X-DocuFlow-Proxy-Secret"] = proxySecret;
  }

  const userAgent = request.headers.get("user-agent");

  if (userAgent) {
    headers["User-Agent"] = userAgent;
  }

  return headers;
}

export function setSessionCookies(
  response: NextResponse,
  payload: SessionPayload,
): void {
  const sessionDuration =
    typeof payload.expires_in === "number"
      ? payload.expires_in
      : DEFAULT_SESSION_DURATION;

  response.cookies.set(
    SESSION_COOKIE,
    payload.access_token,
    cookieOptions(sessionDuration),
  );

  response.cookies.set(
    REFRESH_COOKIE,
    payload.refresh_token,
    cookieOptions(REFRESH_DURATION),
  );
}

export function clearSessionCookies(response: NextResponse): void {
  response.cookies.set(SESSION_COOKIE, "", cookieOptions(0));
  response.cookies.set(REFRESH_COOKIE, "", cookieOptions(0));
}

export async function forwardAuthPost(
  request: NextRequest,
  endpoint: string,
  options: ForwardAuthOptions = {},
): Promise<NextResponse> {
  if (!isSameOriginRequest(request)) {
    return noStore(
      NextResponse.json(
        { detail: "Invalid request origin." },
        { status: 403 },
      ),
    );
  }

  const body = await request.json().catch(() => null);

  if (!body || typeof body !== "object" || Array.isArray(body)) {
    return noStore(
      NextResponse.json(
        { detail: "Invalid JSON request." },
        { status: 400 },
      ),
    );
  }

  try {
    const backendResponse = await fetch(getBackendUrl(endpoint), {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...forwardedRequestHeaders(request),
      },
      body: JSON.stringify(body),
      cache: "no-store",
    });

    const payload: unknown = await backendResponse
      .json()
      .catch(() => null);

    if (!backendResponse.ok) {
      return noStore(
        NextResponse.json(
          payload ?? { detail: "Authentication request failed." },
          { status: backendResponse.status },
        ),
      );
    }

    if (options.expectSession === false) {
      return noStore(
        NextResponse.json(
          payload ?? { message: "Request accepted." },
          { status: backendResponse.status },
        ),
      );
    }

    if (
      !isSessionPayload(payload) ||
      !payload.user ||
      !payload.workspace
    ) {
      return noStore(
        NextResponse.json(
          { detail: "Invalid authentication response from backend." },
          { status: 502 },
        ),
      );
    }

    // Never expose backend tokens in the browser response.
    const response = NextResponse.json(
      {
        token_type: payload.token_type ?? "bearer",
        user: payload.user,
        workspace: payload.workspace,
      },
      { status: backendResponse.status },
    );

    setSessionCookies(response, payload);

    return noStore(response);
  } catch {
    return noStore(
      NextResponse.json(
        { detail: "Authentication service is unavailable." },
        { status: 503 },
      ),
    );
  }
}

export type BackendCallResult = {
  status: number;
  payload: unknown;
};

export async function forwardBackendCall(
  request: NextRequest,
  endpoint: string,
  options: { method?: string; body?: unknown } = {},
): Promise<BackendCallResult> {
  const accessToken = request.cookies.get(SESSION_COOKIE)?.value;
  const refreshToken = request.cookies.get(REFRESH_COOKIE)?.value;

  let token = accessToken;
  const shouldRefresh = !token && Boolean(refreshToken);

  if (shouldRefresh && refreshToken) {
    const result = await refreshBackendSession(refreshToken);

    if (result.ok) {
      token = result.payload.access_token;
    }
  }

  const headers: Record<string, string> = {
    ...forwardedRequestHeaders(request),
  };

  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
  }

  const send = async (bearer: string | null) => {
    const backendResponse = await fetch(getBackendUrl(endpoint), {
      method: options.method ?? "GET",
      headers: {
        ...headers,
        ...(bearer ? { Authorization: `Bearer ${bearer}` } : {}),
      },
      body:
        options.body === undefined
          ? undefined
          : JSON.stringify(options.body),
      cache: "no-store",
    });

    const payload: unknown = await backendResponse
      .json()
      .catch(() => null);

    return { status: backendResponse.status, payload };
  };

  let outcome = await send(token ?? null);

  // When an access token had to be rotated during this request and the
  // backend still answers 401, retry once with the freshly rotated token.
  if (
    shouldRefresh &&
    token &&
    token !== accessToken &&
    outcome.status === 401
  ) {
    const retry = await send(token);

    if (retry.status !== 401) {
      outcome = retry;
    }
  }

  return outcome;
}

async function resolveAccessToken(
  request: NextRequest,
): Promise<string | null> {
  const accessToken = request.cookies.get(SESSION_COOKIE)?.value;

  if (accessToken) {
    return accessToken;
  }

  const refreshToken = request.cookies.get(REFRESH_COOKIE)?.value;

  if (!refreshToken) {
    return null;
  }

  const result = await refreshBackendSession(refreshToken);

  return result.ok ? result.payload.access_token : null;
}

export async function forwardBackendMultipart(
  request: NextRequest,
  endpoint: string,
): Promise<BackendCallResult> {
  const token = await resolveAccessToken(request);

  let formData: FormData;

  try {
    formData = await request.formData();
  } catch {
    return {
      status: 400,
      payload: { detail: "Invalid multipart request." },
    };
  }

  try {
    const backendResponse = await fetch(getBackendUrl(endpoint), {
      method: "POST",
      headers: {
        ...forwardedRequestHeaders(request),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: formData,
      cache: "no-store",
    });

    const payload: unknown = await backendResponse
      .json()
      .catch(() => null);

    return { status: backendResponse.status, payload };
  } catch {
    return {
      status: 503,
      payload: { detail: "Document service is unavailable." },
    };
  }
}

export async function forwardBackendRedirect(
  request: NextRequest,
  endpoint: string,
): Promise<{ status: number; location: string | null }> {
  const token = await resolveAccessToken(request);

  try {
    const backendResponse = await fetch(getBackendUrl(endpoint), {
      method: "GET",
      headers: {
        ...forwardedRequestHeaders(request),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      // The backend answers with a presigned storage URL. Do not follow
      // it here, or the BFF would download the whole file.
      redirect: "manual",
      cache: "no-store",
    });

    return {
      status: backendResponse.status,
      location: backendResponse.headers.get("location"),
    };
  } catch {
    return { status: 503, location: null };
  }
}

const refreshInFlight = new Map<string, Promise<RefreshResult>>();

async function performRefresh(
  refreshToken: string,
): Promise<RefreshResult> {
  try {
    const response = await fetch(
      getBackendUrl("/api/v1/auth/refresh"),
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          refresh_token: refreshToken,
        }),
        cache: "no-store",
      },
    );

    if (!response.ok) {
      return { ok: false, status: response.status };
    }

    const payload: unknown = await response.json();

    if (!isSessionPayload(payload)) {
      return { ok: false, status: 502 };
    }

    return { ok: true, payload };
  } catch {
    return { ok: false, status: 503 };
  }
}

export function refreshBackendSession(
  refreshToken: string,
): Promise<RefreshResult> {
  // Coalesce concurrent refreshes for the same token. Without this,
  // two tabs can rotate the same token and trigger reuse detection.
  const existing = refreshInFlight.get(refreshToken);

  if (existing) {
    return existing;
  }

  const pending = performRefresh(refreshToken).finally(() => {
    refreshInFlight.delete(refreshToken);
  });

  refreshInFlight.set(refreshToken, pending);

  return pending;
}
