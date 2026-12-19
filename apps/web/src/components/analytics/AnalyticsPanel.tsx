"use client";

import { useCallback, useEffect, useState } from "react";

import {
  AlertCircle,
  CheckCircle2,
  Clock3,
  Download,
  RefreshCw,
} from "lucide-react";

import {
  analyticsExportUrl,
  getAnalyticsOverview,
  type AnalyticsDueBucket,
  type AnalyticsOverview,
} from "@/lib/analytics";
import type { DocumentType } from "@/lib/documents";

type AnalyticsPanelProps = {
  organizationId: string;
  canExport?: boolean;
};

const EXPORT_TYPES: { value: DocumentType; label: string }[] = [
  { value: "invoice", label: "Invoices" },
  { value: "purchase_order", label: "Purchase orders" },
  { value: "quote", label: "Quotes" },
  { value: "receipt", label: "Receipts" },
  { value: "contract", label: "Contracts" },
  { value: "other", label: "Other" },
];

function formatMoney(
  value: number | null,
  currency: string | null,
): string {
  if (value === null) {
    return "—";
  }

  if (currency) {
    try {
      return new Intl.NumberFormat("en-US", {
        style: "currency",
        currency,
        maximumFractionDigits: 2,
      }).format(value);
    } catch {
      // Unknown currency codes fall back to a plain number + code.
    }
  }

  const amount = value.toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });

  return currency ? `${amount} ${currency}` : amount;
}

function formatConfidence(value: number | null): string {
  return value === null ? "—" : `${(value * 100).toFixed(1)}%`;
}

function formatSuccessRate(value: number | null): string {
  return value === null ? "—" : `${value.toFixed(1)}%`;
}

function formatAge(hours: number | null): string {
  if (hours === null) {
    return "—";
  }

  if (hours < 24) {
    return `${hours.toFixed(1)} h`;
  }

  return `${(hours / 24).toFixed(1)} days`;
}

function formatTypeLabel(value: string): string {
  return value
    .split("_")
    .map((part) =>
      part ? part[0].toUpperCase() + part.slice(1) : part,
    )
    .join(" ");
}

function bucketAmounts(bucket: AnalyticsDueBucket): string {
  if (bucket.by_currency.length === 0) {
    return "No amounts";
  }

  return bucket.by_currency
    .map(
      (entry) =>
        `${formatMoney(entry.total_amount, entry.currency)} (${entry.document_count})`,
    )
    .join(" · ");
}

function DueBucketRow({
  label,
  bucket,
  tone,
}: {
  label: string;
  bucket: AnalyticsDueBucket;
  tone: "danger" | "neutral" | "warning";
}) {
  return (
    <div className="analytics-bucket-row">
      <div className="analytics-bucket-top">
        <span className={`analytics-bucket-dot ${tone}`} />
        <span>{label}</span>
        <strong>{bucket.document_count}</strong>
      </div>
      <small>{bucketAmounts(bucket)}</small>
    </div>
  );
}

export default function AnalyticsPanel({
  organizationId,
  canExport = false,
}: AnalyticsPanelProps) {
  const [data, setData] = useState<AnalyticsOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [exportType, setExportType] = useState<string>("");

  const loadOverview = useCallback(
    async (silent = false) => {
      if (!organizationId) {
        return;
      }

      if (!silent) {
        setLoading(true);
      }

      setError("");

      const result = await getAnalyticsOverview(organizationId);

      if (result.status === 200 && result.data) {
        setData(result.data);
      } else if (!silent) {
        setData(null);
        setError(
          "Unable to load business analytics. Check your permissions or try again.",
        );
      }

      if (!silent) {
        setLoading(false);
      }
    },
    [organizationId],
  );

  useEffect(() => {
    // Reload whenever the active workspace changes.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void loadOverview();
  }, [loadOverview]);

  const overdue = data?.due_dates.overdue;
  const upcoming = data?.due_dates.upcoming;
  const withoutDueDate = data?.due_dates.without_due_date;
  const workload = data?.review_workload;
  const confidence = data?.confidence;
  const actionEntries = Object.entries(
    workload?.actions_last_7_days ?? {},
  ).sort((a, b) => b[1] - a[1]);

  const currencyBuckets = data
    ? new Set(
        data.invoice_totals_by_month_currency.map(
          (row) => row.currency ?? "none",
        ),
      ).size
    : 0;

  return (
    <section className="analytics-business">
      <div className="analytics-business-head">
        <div>
          <div className="eyebrow">
            <span className="eyebrow-dot" />
            BUSINESS ANALYTICS
          </div>
          <h2>Extracted document insights</h2>
          <p className="analytics-business-copy">
            Aggregated from processed documents with
            schema-validated fields. Amounts are never summed
            across currencies.
          </p>
        </div>

        <div className="analytics-actions">
          <label className="analytics-export-filter">
            <span>Export type</span>
            <select
              value={exportType}
              onChange={(event) =>
                setExportType(event.target.value)
              }
              aria-label="Document type to export"
            >
              <option value="">All documents</option>
              {EXPORT_TYPES.map((item) => (
                <option key={item.value} value={item.value}>
                  {item.label}
                </option>
              ))}
            </select>
          </label>

          {canExport ? (
            <a
              className="analytics-button primary"
              href={analyticsExportUrl(
                organizationId,
                exportType || undefined,
              )}
              download
            >
              <Download size={15} />
              Export CSV
            </a>
          ) : (
            <span
              className="analytics-hint"
              title="Export is available to reviewers, operators, admins and owners."
            >
              View only · export needs reviewer role
            </span>
          )}

          <button
            type="button"
            className="analytics-button"
            onClick={() => void loadOverview(true)}
            disabled={loading}
          >
            <RefreshCw size={15} />
            Refresh
          </button>
        </div>
      </div>

      {error ? (
        <div className="panel analytics-message error">
          <div className="analytics-message-title">
            <AlertCircle size={16} />
            <strong>{error}</strong>
          </div>
          <div>
            <button
              type="button"
              className="analytics-button"
              onClick={() => void loadOverview()}
            >
              Try again
            </button>
          </div>
        </div>
      ) : null}

      {loading && !data && !error ? (
        <div className="panel analytics-message">
          Loading business analytics…
        </div>
      ) : null}

      {data && !data.has_data ? (
        <div className="panel analytics-message">
          <div className="analytics-message-title">
            <Clock3 size={16} />
            <strong>No analytics yet</strong>
          </div>
          <p>
            Upload and process documents to populate invoice
            totals, supplier concentration, due-date exposure,
            extraction confidence and review workload. Missing
            fields are shown as empty rather than guessed.
          </p>
        </div>
      ) : null}

      {data && data.has_data ? (
        <>
          <section className="stats-grid analytics-kpi-grid">
            <div className="stat-card">
              <div className="stat-top">
                <span>Invoices with totals</span>
                <div className="stat-icon blue">
                  <CheckCircle2 size={19} />
                </div>
              </div>
              <div className="stat-value">
                {data.invoice_document_count.toLocaleString(
                  "en-US",
                )}
              </div>
              <div className="stat-footer">
                <span className="trend-neutral">
                  {currencyBuckets} currency bucket
                  {currencyBuckets === 1 ? "" : "s"}
                </span>
                <span>
                  {data.invoice_totals_by_month_currency.length}{" "}
                  month rows
                </span>
              </div>
            </div>

            <div className="stat-card">
              <div className="stat-top">
                <span>Overdue invoices</span>
                <div className="stat-icon orange">
                  <AlertCircle size={19} />
                </div>
              </div>
              <div className="stat-value">
                {(overdue?.document_count ?? 0).toLocaleString(
                  "en-US",
                )}
              </div>
              <div className="stat-footer">
                <span className="trend-neutral">
                  as of {data.due_dates.as_of}
                </span>
                <span>
                  {(upcoming?.document_count ?? 0).toLocaleString(
                    "en-US",
                  )}{" "}
                  upcoming
                </span>
              </div>
            </div>

            <div className="stat-card">
              <div className="stat-top">
                <span>Pending review</span>
                <div className="stat-icon purple">
                  <Clock3 size={19} />
                </div>
              </div>
              <div className="stat-value">
                {(workload?.pending ?? 0).toLocaleString("en-US")}
              </div>
              <div className="stat-footer">
                <span className="trend-neutral">
                  {workload
                    ? `${workload.validated.toLocaleString("en-US")} validated`
                    : "—"}
                </span>
                <span>
                  {workload
                    ? `${workload.total_processed.toLocaleString("en-US")} processed`
                    : "—"}
                </span>
              </div>
            </div>

            <div className="stat-card">
              <div className="stat-top">
                <span>Classification confidence</span>
                <div className="stat-icon green">
                  <CheckCircle2 size={19} />
                </div>
              </div>
              <div className="stat-value">
                {formatConfidence(
                  confidence?.average_classification_confidence ??
                    null,
                )}
              </div>
              <div className="stat-footer">
                <span className="trend-neutral">
                  field avg{" "}
                  {formatConfidence(
                    confidence?.average_field_confidence ?? null,
                  )}
                </span>
                <span>
                  {(
                    confidence?.classification_confidence_count ?? 0
                  ).toLocaleString("en-US")}{" "}
                  scored
                </span>
              </div>
            </div>
          </section>

          <section className="content-grid">
            <div>
              <div className="panel analytics-panel">
                <div className="panel-header">
                  <div>
                    <h2>Invoice totals by month &amp; currency</h2>
                    <p>
                      Processed, non-rejected invoices with an
                      extracted total amount.
                    </p>
                  </div>
                </div>

                <div className="analytics-panel-body">
                  {data.invoice_totals_by_month_currency.length ===
                  0 ? (
                    <p className="analytics-empty">
                      No invoices with an extracted total
                      amount yet.
                    </p>
                  ) : (
                    <table className="analytics-table">
                      <thead>
                        <tr>
                          <th>Month</th>
                          <th>Currency</th>
                          <th className="num">Docs</th>
                          <th className="num">Total</th>
                          <th className="num">Subtotal</th>
                          <th className="num">Tax</th>
                        </tr>
                      </thead>
                      <tbody>
                        {data.invoice_totals_by_month_currency.map(
                          (row, index) => (
                            <tr
                              key={`${row.month ?? "unknown"}-${row.currency ?? "none"}-${index}`}
                            >
                              <td>{row.month ?? "Unknown"}</td>
                              <td>{row.currency ?? "—"}</td>
                              <td className="num">
                                {row.document_count}
                              </td>
                              <td className="num">
                                {formatMoney(
                                  row.total_amount,
                                  row.currency,
                                )}
                              </td>
                              <td className="num">
                                {formatMoney(
                                  row.subtotal,
                                  row.currency,
                                )}
                              </td>
                              <td className="num">
                                {formatMoney(
                                  row.tax_amount,
                                  row.currency,
                                )}
                              </td>
                            </tr>
                          ),
                        )}
                      </tbody>
                    </table>
                  )}
                </div>
              </div>

              <div className="panel analytics-panel">
                <div className="panel-header">
                  <div>
                    <h2>Supplier distribution</h2>
                    <p>
                      Invoice volume by vendor and currency.
                    </p>
                  </div>
                </div>

                <div className="analytics-panel-body">
                  {data.supplier_distribution.length === 0 ? (
                    <p className="analytics-empty">
                      No vendor names extracted from processed
                      documents yet.
                    </p>
                  ) : (
                    <table className="analytics-table">
                      <thead>
                        <tr>
                          <th>Vendor</th>
                          <th>Currency</th>
                          <th className="num">Docs</th>
                          <th className="num">Total</th>
                        </tr>
                      </thead>
                      <tbody>
                        {data.supplier_distribution.map(
                          (row, index) => (
                            <tr
                              key={`${row.vendor}-${row.currency ?? "none"}-${index}`}
                            >
                              <td>{row.vendor}</td>
                              <td>{row.currency ?? "—"}</td>
                              <td className="num">
                                {row.document_count}
                              </td>
                              <td className="num">
                                {formatMoney(
                                  row.total_amount,
                                  row.currency,
                                )}
                              </td>
                            </tr>
                          ),
                        )}
                      </tbody>
                    </table>
                  )}
                </div>
              </div>

              <div className="panel analytics-panel">
                <div className="panel-header">
                  <div>
                    <h2>Overdue documents</h2>
                    <p>
                      Invoices past due date, most overdue first.
                    </p>
                  </div>
                </div>

                <div className="analytics-panel-body">
                  {data.due_dates.overdue_documents.length ===
                  0 ? (
                    <p className="analytics-empty">
                      No overdue invoices in processed
                      documents.
                    </p>
                  ) : (
                    <div className="analytics-rows">
                      {data.due_dates.overdue_documents.map(
                        (document) => (
                          <div
                            className="analytics-list-row"
                            key={document.id}
                          >
                            <div className="analytics-row-main">
                              <strong>{document.filename}</strong>
                              <span>
                                {[
                                  document.document_number,
                                  document.vendor,
                                ]
                                  .filter(Boolean)
                                  .join(" · ") ||
                                  "No number or vendor extracted"}
                              </span>
                            </div>
                            <div className="analytics-row-side">
                              <span className="analytics-badge danger">
                                {document.days_overdue} day
                                {document.days_overdue === 1
                                  ? ""
                                  : "s"}{" "}
                                overdue
                              </span>
                              <span>
                                due {document.due_date} ·{" "}
                                {formatMoney(
                                  document.total_amount,
                                  document.currency,
                                )}
                              </span>
                            </div>
                          </div>
                        ),
                      )}
                    </div>
                  )}
                </div>
              </div>
            </div>

            <div className="right-column">
              <div className="panel analytics-panel">
                <div className="panel-header">
                  <div>
                    <h2>Due date exposure</h2>
                    <p>
                      Invoices grouped by due-date position.
                    </p>
                  </div>
                </div>

                <div className="analytics-panel-body">
                  {overdue && upcoming && withoutDueDate ? (
                    <div className="analytics-buckets">
                      <DueBucketRow
                        label="Overdue"
                        bucket={overdue}
                        tone="danger"
                      />
                      <DueBucketRow
                        label="Upcoming"
                        bucket={upcoming}
                        tone="neutral"
                      />
                      <DueBucketRow
                        label="Without due date"
                        bucket={withoutDueDate}
                        tone="warning"
                      />
                    </div>
                  ) : null}
                </div>
              </div>

              <div className="panel analytics-panel">
                <div className="panel-header">
                  <div>
                    <h2>Extraction confidence</h2>
                    <p>
                      Classification and per-field averages.
                    </p>
                  </div>
                </div>

                <div className="analytics-panel-body">
                  <div className="analytics-stat-line">
                    <span>Classification average</span>
                    <strong>
                      {formatConfidence(
                        confidence?.average_classification_confidence ??
                          null,
                      )}
                    </strong>
                  </div>
                  <div className="analytics-stat-line">
                    <span>Field average</span>
                    <strong>
                      {formatConfidence(
                        confidence?.average_field_confidence ??
                          null,
                      )}
                    </strong>
                  </div>
                  <div className="analytics-stat-line">
                    <span>Scored fields</span>
                    <strong>
                      {(
                        confidence?.field_confidence_count ?? 0
                      ).toLocaleString("en-US")}
                    </strong>
                  </div>

                  {confidence &&
                  confidence.by_document_type.length > 0 ? (
                    <div className="analytics-rows analytics-rows-spaced">
                      {confidence.by_document_type.map((row) => (
                        <div
                          className="analytics-list-row"
                          key={row.document_type}
                        >
                          <div className="analytics-row-main">
                            <strong>
                              {formatTypeLabel(
                                row.document_type,
                              )}
                            </strong>
                            <span>
                              {row.processed_count} processed
                              {" · "}
                              {row.field_count} fields
                            </span>
                          </div>
                          <div className="analytics-row-side">
                            <span>
                              {formatConfidence(
                                row.average_classification_confidence,
                              )}
                            </span>
                            <small>
                              field{" "}
                              {formatConfidence(
                                row.average_field_confidence,
                              )}
                            </small>
                          </div>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <p className="analytics-empty">
                      No processed documents to score yet.
                    </p>
                  )}
                </div>
              </div>

              <div className="panel analytics-panel">
                <div className="panel-header">
                  <div>
                    <h2>Review workload</h2>
                    <p>
                      Human validation status of processed
                      documents.
                    </p>
                  </div>
                </div>

                <div className="analytics-panel-body">
                  {workload ? (
                    <>
                      <div className="analytics-stat-line">
                        <span>Pending</span>
                        <strong>{workload.pending}</strong>
                      </div>
                      <div className="analytics-stat-line">
                        <span>Validated</span>
                        <strong>{workload.validated}</strong>
                      </div>
                      <div className="analytics-stat-line">
                        <span>Rejected</span>
                        <strong>{workload.rejected}</strong>
                      </div>
                      <div className="analytics-stat-line">
                        <span>Oldest pending age</span>
                        <strong>
                          {formatAge(
                            workload.oldest_pending_age_hours,
                          )}
                        </strong>
                      </div>

                      <div className="analytics-subsection">
                        <h3>Actions · last 7 days</h3>
                        {actionEntries.length === 0 ? (
                          <p className="analytics-empty">
                            No review actions in the last 7
                            days.
                          </p>
                        ) : (
                          <div className="analytics-chip-row">
                            {actionEntries.map(([action, count]) => (
                              <span
                                className="analytics-chip"
                                key={action}
                              >
                                {formatTypeLabel(action)}:{" "}
                                {count}
                              </span>
                            ))}
                          </div>
                        )}
                      </div>

                      <div className="analytics-subsection">
                        <h3>Decisions by reviewer</h3>
                        {workload.decisions_by_reviewer
                          .length === 0 ? (
                          <p className="analytics-empty">
                            No approve or reject decisions yet.
                          </p>
                        ) : (
                          workload.decisions_by_reviewer.map(
                            (reviewer) => (
                              <div
                                className="analytics-list-row"
                                key={reviewer.user_id}
                              >
                                <div className="analytics-row-main">
                                  <strong>
                                    {reviewer.full_name ??
                                      "Unnamed reviewer"}
                                  </strong>
                                </div>
                                <div className="analytics-row-side">
                                  <span>
                                    {reviewer.decision_count}{" "}
                                    decision
                                    {reviewer.decision_count ===
                                    1
                                      ? ""
                                      : "s"}
                                  </span>
                                </div>
                              </div>
                            ),
                          )
                        )}
                      </div>
                    </>
                  ) : null}
                </div>
              </div>
            </div>
          </section>

          <div className="panel analytics-panel">
            <div className="panel-header">
              <div>
                <h2>Extraction success by document type</h2>
                <p>
                  Processing outcome for every uploaded
                  document.
                </p>
              </div>
            </div>

            <div className="analytics-panel-body">
              {data.extraction_by_type.length === 0 ? (
                <p className="analytics-empty">
                  No documents uploaded yet.
                </p>
              ) : (
                <table className="analytics-table">
                  <thead>
                    <tr>
                      <th>Document type</th>
                      <th className="num">Total</th>
                      <th className="num">Processed</th>
                      <th className="num">Failed</th>
                      <th className="num">In progress</th>
                      <th className="num">Success rate</th>
                      <th className="num">Avg confidence</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.extraction_by_type.map((row) => (
                      <tr key={row.document_type}>
                        <td>
                          {formatTypeLabel(row.document_type)}
                        </td>
                        <td className="num">{row.total}</td>
                        <td className="num">{row.processed}</td>
                        <td className="num">{row.failed}</td>
                        <td className="num">{row.in_progress}</td>
                        <td className="num">
                          {formatSuccessRate(row.success_rate)}
                        </td>
                        <td className="num">
                          {formatConfidence(
                            row.average_classification_confidence,
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </div>
        </>
      ) : null}
    </section>
  );
}
