import { NextRequest, NextResponse } from "next/server";

import {
  clearSessionCookies,
  forwardBackendCall,
  isSameOriginRequest,
  noStore,
  setSessionCookies,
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

  const body = await request.json().catch(() => null);

  if (!body || typeof body !== "object" || Array.isArray(body)) {
    return noStore(
      NextResponse.json(
        { detail: "Invalid JSON request." },
        { status: 400 },
      ),
    );
  }

  const result = await forwardBackendCall(
    request,
    "/api/v1/auth/google/link",
    { method: "POST", body },
  );

  if (result.status === 204) {
    const response = new NextResponse(null, { status: 204 });

    if (result.sessionPayload) {
      setSessionCookies(response, result.sessionPayload);
    }

    return noStore(response);
  }

  const response = NextResponse.json(
    result.payload ?? { detail: "Invalid backend response." },
    { status: result.status },
  );

  if (result.sessionPayload && result.status !== 401) {
    setSessionCookies(response, result.sessionPayload);
  }

  if (result.status === 401) {
    clearSessionCookies(response);
  }

  return noStore(response);
}
