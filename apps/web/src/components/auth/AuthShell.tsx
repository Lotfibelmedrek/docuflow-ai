
import type { ReactNode } from "react";
import {
  FileText,
  ShieldCheck,
  Sparkles,
} from "lucide-react";

export default function AuthShell({
  children,
}: {
  children: ReactNode;
}) {
  return (
    <main className="auth-page">
      <section className="auth-brand-panel">
        <div className="auth-brand">
          <div className="auth-brand-icon">
            <FileText size={23} />
          </div>

          <div>
            <div className="auth-brand-name">
              docuflow<span>.ai</span>
            </div>
            <div className="auth-brand-subtitle">
              DOCUMENT INTELLIGENCE
            </div>
          </div>
        </div>

        <div className="auth-brand-content">
          <div className="auth-tag">
            <Sparkles size={14} />
            AI-POWERED DOCUMENT WORKSPACE
          </div>

          <h1>
            Turn documents
            <br />
            into <span>intelligence.</span>
          </h1>

          <p>
            Process, understand and manage your business documents
            with intelligent automation.
          </p>

          <div className="auth-feature-list">
            <div>
              <ShieldCheck size={19} />
              <span>Secure document management</span>
            </div>

            <div>
              <Sparkles size={19} />
              <span>Intelligent data extraction</span>
            </div>

            <div>
              <FileText size={19} />
              <span>Multilingual document processing</span>
            </div>
          </div>
        </div>

        <div className="auth-brand-footer">
          © 2026 DocuFlow AI. All rights reserved.
        </div>
      </section>

      <section className="auth-form-panel">
        <div className="auth-form-container">
          <div className="auth-mobile-brand">
            <div className="auth-brand-icon">
              <FileText size={21} />
            </div>
            <span className="auth-brand-name">
              docuflow<span>.ai</span>
            </span>
          </div>

          {children}
        </div>
      </section>
    </main>
  );
}
