
import { NextRequest } from "next/server";
import { forwardAuthPost } from "@/lib/auth-server";

export async function POST(request: NextRequest) {
  return forwardAuthPost(
    request,
    "/api/v1/auth/resend-verification",
    { expectSession: false },
  );
}
