
import { Suspense } from "react";

import VerifyEmailForm from "@/components/auth/VerifyEmailForm";

export default function VerifyEmailPage() {
  return (
    <Suspense
      fallback={
        <div className="auth-loading">
          <div className="auth-loading-spinner" />
          <h2>DocuFlow AI</h2>
          <p>Verifying your email...</p>
        </div>
      }
    >
      <VerifyEmailForm />
    </Suspense>
  );
}
