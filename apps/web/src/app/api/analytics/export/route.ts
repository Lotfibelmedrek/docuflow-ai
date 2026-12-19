import { NextRequest, NextResponse } from "next/server";

import {
  clearSessionCookies,
  forwardBackendText,
  isSameOriginRequest,
  noStore,
  setSessionCookies,
} from "@/lib/auth-server";

export async function GET(request: NextRequest) {
  if (!isSameOriginRequest(request)) {
    return noStore(
      NextResponse.json(
        { detail: "Invalid request origin." },
        { status: 403 },
      ),
    );
  }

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

  const backendParams = new URLSearchParams({
    organization_id: organizationId,
  });
  const documentType = request.nextUrl.searchParams.get(
    "document_type",
  );

  if (documentType) {
    backendParams.set("document_type", documentType);
  }

  const result = await forwardBackendText(
    request,
    `/api/v1/analytics/export?${backendParams.toString()}`,
  );

  if (result.text !== null) {
    const response = new NextResponse(result.text, {
      status: result.status,
      headers: {
        "Content-Type":
          result.contentType ?? "text/csv; charset=utf-8",
        "Content-Disposition":
          result.contentDisposition ??
          'attachment; filename="docuflow-analytics.csv"',
        "X-Export-Rows": result.exportRows ?? "0",
        "X-Export-Truncated": result.exportTruncated ?? "false",
      },
    });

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
