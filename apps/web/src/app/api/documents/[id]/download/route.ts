import { NextRequest, NextResponse } from "next/server";

import {
  clearSessionCookies,
  forwardBackendRedirect,
  isSameOriginRequest,
  noStore,
  setSessionCookies,
} from "@/lib/auth-server";

type RouteContext = {
  params: Promise<{ id: string }>;
};

export async function GET(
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

  const result = await forwardBackendRedirect(
    request,
    `/api/v1/documents/${params.id}/download?organization_id=${encodeURIComponent(
      organizationId,
    )}`,
  );

  if (result.location) {
    const response = NextResponse.redirect(result.location, {
      status: 307,
    });

    if (result.sessionPayload) {
      setSessionCookies(response, result.sessionPayload);
    }

    return noStore(response);
  }

  const response = NextResponse.json(
    { detail: "Document download is unavailable." },
    { status: result.status || 502 },
  );

  if (result.sessionPayload && result.status !== 401) {
    setSessionCookies(response, result.sessionPayload);
  }

  if (result.status === 401) {
    clearSessionCookies(response);
  }

  return noStore(response);
}
