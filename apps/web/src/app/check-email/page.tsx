
import { Suspense } from "react";

import CheckEmailForm from "@/components/auth/CheckEmailForm";

export default function CheckEmailPage() {
  return (
    <Suspense
      fallback={
        <div className="auth-loading">
          <div className="auth-loading-spinner" />
          <h2>DocuFlow AI</h2>
          <p>Loading...</p>
        </div>
      }
    >
      <CheckEmailForm />
    </Suspense>
  );
}
