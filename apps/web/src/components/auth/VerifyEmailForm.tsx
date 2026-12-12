
"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";

import AuthShell from "./AuthShell";

type VerificationState = "verifying" | "success" | "error";

export default function VerifyEmailForm() {
  const router = useRouter();
  const searchParams = useSearchParams();

  const token = searchParams.get("token");

  const startedRef = useRef(false);

  const [state, setState] = useState<VerificationState>(
    token ? "verifying" : "error"
  );
  const [error, setError] = useState(
    token ? "" : "This verification link is missing its token."
  );

  useEffect(() => {
    if (!token || startedRef.current) {
      return;
    }

    startedRef.current = true;

    async function verify() {
      try {
        const response = await fetch(
          "/api/auth/verify-email",
          {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
            },
            body: JSON.stringify({ token }),
            cache: "no-store",
          },
        );

        const data = await response.json().catch(() => null);

        if (!response.ok) {
          const detail = data?.detail;

          throw new Error(
            typeof detail === "string"
              ? detail
              : "Unable to verify this email address."
          );
        }

        setState("success");

        router.replace("/");
        router.refresh();
      } catch (err) {
        setState("error");

        setError(
          err instanceof Error
            ? err.message
            : "Unable to verify this email address."
        );
      }
    }

    void verify();
  }, [token, router]);

  return (
    <AuthShell>
      <div className="auth-heading">
        <div className="auth-eyebrow">EMAIL VERIFICATION</div>

        <h2>
          {state === "success"
            ? "Email verified"
            : state === "error"
              ? "Verification failed"
              : "Verifying your email"}
        </h2>

        <p>
          {state === "success"
            ? "Your email address is confirmed. Redirecting to your workspace..."
            : state === "error"
              ? "This link may be invalid, expired, or already used."
              : "Please wait while we confirm your email address."}
        </p>
      </div>

      {state === "verifying" && (
        <div className="auth-hint">
          This will only take a moment.
        </div>
      )}

      {state === "success" && (
        <div className="auth-success" role="status">
          Your email is verified. You can now use your workspace.
        </div>
      )}

      {state === "error" && (
        <>
          <div className="auth-error" role="alert">
            {error}
          </div>

          <div className="auth-switch">
            <Link href="/check-email">
              Request a new verification link
            </Link>
          </div>
        </>
      )}
    </AuthShell>
  );
}
