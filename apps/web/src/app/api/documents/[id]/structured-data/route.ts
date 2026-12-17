import { NextRequest, NextResponse } from "next/server";

import {
  clearSessionCookies,
  setSessionCookies,
  forwardBackendCall,
  isSameOriginRequest,
  noStore,
} from "@/lib/auth-server";

type RouteContext = {
  params: Promise<{ id: string }>;
};

export async function PATCH(
  request: NextRequest,
  context: RouteContext,
) {
  if (!isSameOriginRequest(request)) {
    return noStore(
      NextResponse.json(
        { detail: "Invalid request origin." },
        { status: 403 },
      ),
    );
  }

  const params = await context.params;
  const organizationId = request.nextUrl.searchParams.get(
    "organization_id",
  );

  if (!organizationId) {
    return noStore(
      NextResponse.json(
        { detail: "organization_id is required." },
        { status: 400 },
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
    `/api/v1/documents/${params.id}/structured-data?organization_id=${encodeURIComponent(
      organizationId,
    )}`,
    { method: "PATCH", body },
  );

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
