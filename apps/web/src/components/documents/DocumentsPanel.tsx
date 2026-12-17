"use client";

import {
  type ChangeEvent,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";

import {
  AlertCircle,
  ArrowUpRight,
  CheckCircle2,
  Clock3,
  Download,
  FileText,
  History,
  Pencil,
  Plus,
  RotateCcw,
  Save,
  Search,
  ShieldCheck,
  Trash2,
  XCircle,
} from "lucide-react";

import {
  deleteDocument,
  documentDownloadUrl,
  getDocumentText,
  getReviewEvents,
  getReviewQueue,
  listDocuments,
  reprocessDocument,
  updateStructuredData,
  uploadDocument,
  validateDocument,
  type ApiDocument,
  type DocumentRecordStatus,
  type DocumentType,
  type DocumentValidationStatus,
  type ReviewEvent,
} from "@/lib/documents";

type DocumentsPanelProps = {
  organizationId: string;
  organizationName: string;
  canUpload?: boolean;
  canDelete?: boolean;
  canReview?: boolean;
  compact?: boolean;
  onViewAll?: () => void;
};

type FieldDraftKind = "string" | "number" | "boolean" | "json";

type ReviewFieldDraft = {
  key: string;
  kind: FieldDraftKind;
  raw: string;
  originalRaw: string;
};

type ReviewSession = {
  document: ApiDocument;
  text: string;
  textLoading: boolean;
  textError: string;
  events: ReviewEvent[];
  eventsLoading: boolean;
  drafts: ReviewFieldDraft[];
  note: string;
  saving: boolean;
  error: string;
  notice: string;
};

function buildFieldDrafts(document: ApiDocument): ReviewFieldDraft[] {
  const data = document.structured_data ?? {};
  const drafts: ReviewFieldDraft[] = [];

  for (const key of Object.keys(data).sort()) {
    const value = data[key];

    if (value === null || value === undefined) {
      continue;
    }

    if (typeof value === "number") {
      const raw = String(value);
      drafts.push({ key, kind: "number", raw, originalRaw: raw });
    } else if (typeof value === "boolean") {
      const raw = value ? "true" : "false";
      drafts.push({ key, kind: "boolean", raw, originalRaw: raw });
    } else if (typeof value === "string") {
      drafts.push({
        key,
        kind: "string",
        raw: value,
        originalRaw: value,
      });
    } else {
      const raw = JSON.stringify(value, null, 2);
      drafts.push({ key, kind: "json", raw, originalRaw: raw });
    }
  }

  return drafts;
}

const ACCEPTED_TYPES = [
  "application/pdf",
  "image/png",
  "image/jpeg",
];

const PAGE_SIZE = 25;

type StatusFilter = "all" | DocumentRecordStatus;
type TypeFilter = "all" | DocumentType;
type ValidationFilter = "all" | DocumentValidationStatus;

const DOCUMENT_TYPE_LABELS: Record<DocumentType, string> = {
  invoice: "Invoice",
  purchase_order: "Purchase order",
  quote: "Quote",
  receipt: "Receipt",
  contract: "Contract",
  other: "Other",
};

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) {
    return "0 B";
  }

  const units = ["B", "KB", "MB", "GB"];
  const exponent = Math.min(
    Math.floor(Math.log(bytes) / Math.log(1024)),
    units.length - 1,
  );
  const value = bytes / 1024 ** exponent;

  return `${value.toFixed(exponent === 0 ? 0 : 1)} ${units[exponent]}`;
}

function formatDate(value: string): string {
  const date = new Date(value);

  if (Number.isNaN(date.getTime())) {
    return "—";
  }

  return date.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

function formatEventValue(value: unknown): string {
  if (value === null || value === undefined) {
    return "—";
  }

  if (typeof value === "string") {
    return value;
  }

  return JSON.stringify(value);
}

function formatReviewAction(action: string): string {
  switch (action) {
    case "approve":
      return "Approved";
    case "reject":
      return "Rejected";
    case "reset":
      return "Reset";
    case "edit":
      return "Edited";
    default:
      return action;
  }
}

function statusPresentation(status: DocumentRecordStatus) {
  switch (status) {
    case "processed":
      return {
        label: "Processed",
        className: "status-approved",
        Icon: CheckCircle2,
      };

    case "failed":
      return {
        label: "Failed",
        className: "status-review-needed",
        Icon: AlertCircle,
      };

    case "uploaded":
    case "processing":
    default:
      return {
        label: "Processing",
        className: "status-processing",
        Icon: Clock3,
      };
  }
}

export default function DocumentsPanel({
  organizationId,
  organizationName,
  canUpload = false,
  canDelete = false,
  canReview = false,
  compact = false,
  onViewAll,
}: DocumentsPanelProps) {
  const [documents, setDocuments] = useState<ApiDocument[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const [searchTerm, setSearchTerm] = useState("");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [typeFilter, setTypeFilter] = useState<TypeFilter>("all");
  const [validationFilter, setValidationFilter] =
    useState<ValidationFilter>("all");
  const [sort, setSort] = useState("created_at:desc");
  const [offset, setOffset] = useState(0);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState("");
  const [busyId, setBusyId] = useState<string | null>(null);
  const [reviewCount, setReviewCount] = useState<number | null>(null);
  const [review, setReview] = useState<ReviewSession | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  // Debounce the search box so typing does not fire a request per key.
  useEffect(() => {
    const timer = setTimeout(() => {
      setSearchTerm(query.trim());
      setOffset(0);
    }, 350);

    return () => clearTimeout(timer);
  }, [query]);

  const loadDocuments = useCallback(
    async (silent = false) => {
      if (!organizationId) {
        return;
      }

      if (!silent) {
        setLoading(true);
        setError("");
      }

      const [result, queueResult] = await Promise.all([
        listDocuments(organizationId, {
          limit: compact ? 5 : PAGE_SIZE,
          offset: compact ? 0 : offset,
          q: compact ? undefined : searchTerm || undefined,
          status:
            compact || statusFilter === "all"
              ? undefined
              : statusFilter,
          documentType:
            compact || typeFilter === "all" ? undefined : typeFilter,
          validationStatus:
            compact || validationFilter === "all"
              ? undefined
              : validationFilter,
          sort,
        }),
        compact
          ? Promise.resolve(null)
          : getReviewQueue(organizationId, { limit: 1 }),
      ]);

      if (result.status === 200 && result.data) {
        setDocuments(result.data.documents ?? []);
        setTotal(result.data.total ?? 0);
      } else if (!silent) {
        setError("Unable to load documents for this workspace.");
      }

      if (
        queueResult &&
        queueResult.status === 200 &&
        queueResult.data
      ) {
        setReviewCount(queueResult.data.counts.pending);
      }

      if (!silent) {
        setLoading(false);
      }
    },
    [
      organizationId,
      compact,
      offset,
      searchTerm,
      statusFilter,
      typeFilter,
      validationFilter,
      sort,
    ],
  );

  useEffect(() => {
    // Documents are reloaded whenever the active workspace changes.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void loadDocuments();
  }, [loadDocuments]);

  const hasPendingDocuments = documents.some(
    (document) =>
      document.status === "uploaded" || document.status === "processing",
  );

  useEffect(() => {
    if (!hasPendingDocuments) {
      return;
    }

    // Extraction runs server-side in the background: silently refresh
    // the list until every document reaches a final state.
    const timer = setInterval(() => {
      void loadDocuments(true);
    }, 4000);

    return () => clearInterval(timer);
  }, [hasPendingDocuments, loadDocuments]);

  const filtersActive =
    searchTerm.length > 0 ||
    statusFilter !== "all" ||
    typeFilter !== "all" ||
    validationFilter !== "all";

  async function handleFileChange(
    event: ChangeEvent<HTMLInputElement>,
  ) {
    const file = event.target.files?.[0];

    event.target.value = "";

    if (!file) {
      return;
    }

    if (!ACCEPTED_TYPES.includes(file.type)) {
      setUploadError("Only PDF, PNG and JPEG files are supported.");
      return;
    }

    setUploading(true);
    setUploadError("");

    const result = await uploadDocument(organizationId, file);

    setUploading(false);

    if (result.status === 201) {
      await loadDocuments();
    } else {
      setUploadError(
        result.detail ??
          "Upload failed. Check the file type and size (max 15 MB).",
      );
    }
  }

  async function handleDelete(document: ApiDocument) {
    const confirmed = window.confirm(
      `Delete "${document.filename}"? This cannot be undone.`,
    );

    if (!confirmed) {
      return;
    }

    setBusyId(document.id);
    setUploadError("");

    const result = await deleteDocument(
      organizationId,
      document.id,
    );

    setBusyId(null);

    if (result.status >= 200 && result.status < 300) {
      await loadDocuments();
    } else {
      setUploadError("Unable to delete this document.");
    }
  }

  async function handleViewText(document: ApiDocument) {
    setReview({
      document,
      text: "",
      textLoading: true,
      textError: "",
      events: [],
      eventsLoading: true,
      drafts: buildFieldDrafts(document),
      note: "",
      saving: false,
      error: "",
      notice: "",
    });

    const [textResult, eventsResult] = await Promise.all([
      getDocumentText(organizationId, document.id),
      getReviewEvents(organizationId, document.id),
    ]);

    setReview((previous) => {
      if (!previous || previous.document.id !== document.id) {
        return previous;
      }

      return {
        ...previous,
        text:
          textResult.status === 200 && textResult.data
            ? textResult.data.text
            : "",
        textLoading: false,
        textError:
          textResult.status === 200 && textResult.data
            ? ""
            : "Unable to load the extracted text.",
        events:
          eventsResult.status === 200 && eventsResult.data
            ? eventsResult.data.events
            : [],
        eventsLoading: false,
      };
    });
  }

  useEffect(() => {
    if (!review) {
      return;
    }

    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setReview(null);
      }
    }

    window.addEventListener("keydown", handleKeyDown);

    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [review]);

  async function reloadReviewEvents(documentId: string) {
    const result = await getReviewEvents(organizationId, documentId);

    setReview((previous) => {
      if (!previous || previous.document.id !== documentId) {
        return previous;
      }

      return {
        ...previous,
        events:
          result.status === 200 && result.data
            ? result.data.events
            : previous.events,
        eventsLoading: false,
      };
    });
  }

  function updateDraft(key: string, raw: string) {
    setReview((previous) =>
      previous
        ? {
            ...previous,
            notice: "",
            error: "",
            drafts: previous.drafts.map((draft) =>
              draft.key === key ? { ...draft, raw } : draft,
            ),
          }
        : previous,
    );
  }

  async function handleSaveEdits() {
    if (!review) {
      return;
    }

    const payload: Record<string, unknown> = {};
    const problems: string[] = [];

    for (const draft of review.drafts) {
      if (draft.raw === draft.originalRaw) {
        continue;
      }

      const trimmed = draft.raw.trim();

      if (draft.kind === "number") {
        const parsed = Number(trimmed);

        if (!trimmed || !Number.isFinite(parsed)) {
          problems.push(`${draft.key} must be a number`);
          continue;
        }

        payload[draft.key] = parsed;
      } else if (draft.kind === "boolean") {
        if (trimmed !== "true" && trimmed !== "false") {
          problems.push(`${draft.key} must be true or false`);
          continue;
        }

        payload[draft.key] = trimmed === "true";
      } else if (draft.kind === "json") {
        try {
          payload[draft.key] = JSON.parse(draft.raw);
        } catch {
          problems.push(`${draft.key} must be valid JSON`);
        }
      } else {
        payload[draft.key] = draft.raw;
      }
    }

    if (problems.length) {
      setReview((previous) =>
        previous
          ? { ...previous, error: problems.join(". "), notice: "" }
          : previous,
      );
      return;
    }

    if (Object.keys(payload).length === 0) {
      setReview({
        ...review,
        error: "",
        notice: "No changes to save.",
      });
      return;
    }

    setReview({ ...review, saving: true, error: "", notice: "" });

    const result = await updateStructuredData(
      organizationId,
      review.document.id,
      payload,
      undefined,
      review.document.review_version,
    );

    if (result.status >= 200 && result.status < 300 && result.data) {
      const updated = result.data;

      setReview((previous) => {
        if (!previous || previous.document.id !== updated.id) {
          return previous;
        }

        return {
          ...previous,
          document: updated,
          drafts: buildFieldDrafts(updated),
          saving: false,
          error: "",
          notice: "Changes saved.",
        };
      });

      await Promise.all([
        loadDocuments(true),
        reloadReviewEvents(updated.id),
      ]);
    } else {
      setReview((previous) =>
        previous
          ? {
              ...previous,
              saving: false,
              notice: "",
              error:
                result.detail ??
                (result.status === 409
                  ? "This document changed in another session. Refresh and try again."
                  : "Unable to save changes."),
            }
          : previous,
      );
    }
  }

  async function handleReviewDecision(
    status: DocumentValidationStatus,
  ) {
    if (!review) {
      return;
    }

    const note = review.note.trim();

    if (status === "rejected" && !note) {
      setReview({
        ...review,
        error: "A reason is required when rejecting a document.",
        notice: "",
      });
      return;
    }

    setReview({ ...review, saving: true, error: "", notice: "" });

    const result = await validateDocument(
      organizationId,
      review.document.id,
      status,
      note || undefined,
      review.document.review_version,
    );

    if (result.status >= 200 && result.status < 300 && result.data) {
      const updated = result.data;
      const labels: Record<DocumentValidationStatus, string> = {
        validated: "Document approved.",
        rejected: "Document rejected.",
        unvalidated: "Document reopened for review.",
      };

      setReview((previous) =>
        previous
          ? {
              ...previous,
              document: updated,
              note: "",
              saving: false,
              error: "",
              notice: labels[status],
            }
          : previous,
      );

      await Promise.all([
        loadDocuments(true),
        reloadReviewEvents(updated.id),
      ]);
    } else {
      setReview((previous) =>
        previous
          ? {
              ...previous,
              saving: false,
              notice: "",
              error:
                result.detail ??
                (result.status === 409
                  ? "This document changed in another session. Refresh and try again."
                  : "Unable to update the review status."),
            }
          : previous,
      );
    }
  }

  async function handleReprocess(document: ApiDocument) {
    setBusyId(document.id);
    setUploadError("");

    const result = await reprocessDocument(organizationId, document.id);

    setBusyId(null);

    if (result.status >= 200 && result.status < 300) {
      await loadDocuments();
    } else {
      setUploadError("Unable to restart processing for this document.");
    }
  }

  async function handleValidation(
    document: ApiDocument,
    status: DocumentValidationStatus,
  ) {
    setBusyId(document.id);
    setUploadError("");

    const result = await validateDocument(
      organizationId,
      document.id,
      status,
      undefined,
      document.review_version,
    );

    setBusyId(null);

    if (result.status >= 200 && result.status < 300) {
      await loadDocuments();
    } else {
      setUploadError(
        result.detail ?? "Unable to update the review status.",
      );
    }
  }

  return (
    <div className="panel documents-panel">
      <div className="panel-header">
        <div>
          <h2>{compact ? "Recent documents" : "Documents"}</h2>
          <p>{organizationName}</p>
        </div>

        <div className="flex items-center gap-2">
          {onViewAll ? (
            <button
              type="button"
              className="text-button"
              onClick={onViewAll}
            >
              View all
              <ArrowUpRight size={15} />
            </button>
          ) : null}

          {canUpload ? (
            <>
              <input
                ref={inputRef}
                type="file"
                accept=".pdf,.png,.jpg,.jpeg"
                className="hidden-input"
                onChange={(event) =>
                  void handleFileChange(event)
                }
              />
              <button
                type="button"
                className="primary-button"
                disabled={uploading}
                onClick={() => inputRef.current?.click()}
              >
                <Plus size={17} />
                {uploading ? "Uploading..." : "Upload"}
              </button>
            </>
          ) : null}
        </div>
      </div>

      {uploadError ? (
        <p className="px-5 pb-3 text-sm text-[#dc6262]">
          {uploadError}
        </p>
      ) : null}

      {!compact ? (
        <div className="table-toolbar">
          <div className="search-box">
            <Search size={17} />
            <input
              type="text"
              placeholder="Search documents..."
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
          </div>

          <div className="table-filters">
            <button
              type="button"
              className="text-button review-queue-button"
              onClick={() => {
                setStatusFilter("processed");
                setValidationFilter("unvalidated");
                setOffset(0);
              }}
            >
              <ShieldCheck size={15} />
              Review queue
              {reviewCount !== null ? ` (${reviewCount})` : ""}
            </button>

            <label className="filter-control">
              <span>Status</span>
              <select
                value={statusFilter}
                onChange={(event) => {
                  setStatusFilter(
                    event.target.value as StatusFilter,
                  );
                  setOffset(0);
                }}
              >
                <option value="all">All</option>
                <option value="processed">Processed</option>
                <option value="processing">Processing</option>
                <option value="uploaded">Queued</option>
                <option value="failed">Failed</option>
              </select>
            </label>

            <label className="filter-control">
              <span>Type</span>
              <select
                value={typeFilter}
                onChange={(event) => {
                  setTypeFilter(event.target.value as TypeFilter);
                  setOffset(0);
                }}
              >
                <option value="all">All</option>
                <option value="invoice">Invoice</option>
                <option value="purchase_order">Purchase order</option>
                <option value="quote">Quote</option>
                <option value="receipt">Receipt</option>
                <option value="contract">Contract</option>
                <option value="other">Other</option>
              </select>
            </label>

            <label className="filter-control">
              <span>Review</span>
              <select
                value={validationFilter}
                onChange={(event) => {
                  setValidationFilter(
                    event.target.value as ValidationFilter,
                  );
                  setOffset(0);
                }}
              >
                <option value="all">All</option>
                <option value="unvalidated">Unvalidated</option>
                <option value="validated">Validated</option>
                <option value="rejected">Rejected</option>
              </select>
            </label>

            <label className="filter-control">
              <span>Sort</span>
              <select
                value={sort}
                onChange={(event) => {
                  setSort(event.target.value);
                  setOffset(0);
                }}
              >
                <option value="created_at:desc">Newest first</option>
                <option value="created_at:asc">Oldest first</option>
                <option value="filename:asc">Name A–Z</option>
                <option value="file_size:desc">Largest first</option>
              </select>
            </label>
          </div>
        </div>
      ) : null}

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>DOCUMENT</th>
              <th>DATE</th>
              <th>STATUS</th>
              <th>SIZE</th>
              <th></th>
            </tr>
          </thead>

          <tbody>
            {loading ? (
              <tr>
                <td
                  colSpan={5}
                  className="empty-state"
                >
                  Loading documents...
                </td>
              </tr>
            ) : error ? (
              <tr>
                <td
                  colSpan={5}
                  className="empty-state"
                >
                  {error}
                </td>
              </tr>
            ) : documents.length === 0 ? (
              <tr>
                <td
                  colSpan={5}
                  className="empty-state"
                >
                  {total === 0 && !filtersActive
                    ? "No documents yet. Upload your first file."
                    : "No documents match your filters."}
                </td>
              </tr>
            ) : (
              documents.map((document) => {
                const presentation = statusPresentation(
                  document.status,
                );
                const StatusIcon = presentation.Icon;

                return (
                  <tr key={document.id}>
                    <td>
                      <div className="document-cell">
                        <div className="file-icon">
                          <FileText size={19} />
                        </div>

                        <div>
                          <strong>{document.filename}</strong>
                          <span>
                            {document.content_type}
                          </span>
                          {document.document_type ? (
                            <span>
                              {DOCUMENT_TYPE_LABELS[
                                document.document_type
                              ]}
                              {document.language
                                ? ` · ${document.language.toUpperCase()}`
                                : ""}
                            </span>
                          ) : null}
                          {document.page_count ? (
                            <span>
                              {document.page_count} page
                              {document.page_count === 1 ? "" : "s"} ·{" "}
                              {document.word_count ?? 0} words
                              {document.extraction_method === "ocr"
                                ? " · OCR"
                                : document.extraction_method === "mixed"
                                  ? " · partial OCR"
                                  : ""}
                            </span>
                          ) : null}
                        </div>
                      </div>
                    </td>

                    <td className="date-cell">
                      {formatDate(document.created_at)}
                    </td>

                    <td>
                      <span
                        className={`status ${presentation.className}`}
                      >
                        <StatusIcon size={14} />
                        {presentation.label}
                      </span>

                      {document.validation_status === "validated" ? (
                        <span className="status status-approved">
                          <ShieldCheck size={14} />
                          Validated
                        </span>
                      ) : null}

                      {document.validation_status === "rejected" ? (
                        <span className="status status-review-needed">
                          <XCircle size={14} />
                          Rejected
                        </span>
                      ) : null}
                    </td>

                    <td className="amount-cell">
                      {formatBytes(document.file_size)}
                    </td>

                    <td>
                      <div className="flex items-center gap-1">
                        <a
                          className="row-menu"
                          href={documentDownloadUrl(
                            organizationId,
                            document.id,
                          )}
                          aria-label={`Download ${document.filename}`}
                          title="Download"
                        >
                          <Download size={17} />
                        </a>

                        {document.status === "processed" ? (
                          <button
                            type="button"
                            className="row-menu"
                            aria-label={`Review ${document.filename}`}
                            title="Review document"
                            onClick={() => void handleViewText(document)}
                          >
                            <Pencil size={17} />
                          </button>
                        ) : null}

                        {document.status === "failed" ? (
                          <button
                            type="button"
                            className="row-menu"
                            aria-label={`Retry processing ${document.filename}`}
                            title={
                              document.processing_error ??
                              "Retry processing"
                            }
                            disabled={busyId === document.id}
                            onClick={() => void handleReprocess(document)}
                          >
                            <RotateCcw size={17} />
                          </button>
                        ) : null}

                        {canReview &&
                        document.status === "processed" &&
                        document.validation_status !== "validated" ? (
                          <button
                            type="button"
                            className="row-menu"
                            aria-label={`Validate ${document.filename}`}
                            title="Mark as validated"
                            disabled={busyId === document.id}
                            onClick={() =>
                              void handleValidation(
                                document,
                                "validated",
                              )
                            }
                          >
                            <ShieldCheck size={17} />
                          </button>
                        ) : null}

                        {canDelete ? (
                          <button
                            type="button"
                            className="row-menu"
                            aria-label={`Delete ${document.filename}`}
                            title="Delete"
                            disabled={busyId === document.id}
                            onClick={() =>
                              void handleDelete(document)
                            }
                          >
                            <Trash2 size={17} />
                          </button>
                        ) : null}
                      </div>
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>

      <div className="table-footer">
        <span>
          {total === 0
            ? "No documents"
            : `Showing ${offset + 1}–${Math.min(
                offset + documents.length,
                total,
              )} of ${total}`}
        </span>

        {!compact && total > PAGE_SIZE ? (
          <div className="pagination-controls">
            <button
              type="button"
              className="text-button"
              disabled={offset === 0}
              onClick={() =>
                setOffset(Math.max(0, offset - PAGE_SIZE))
              }
            >
              Previous
            </button>
            <button
              type="button"
              className="text-button"
              disabled={offset + PAGE_SIZE >= total}
              onClick={() => setOffset(offset + PAGE_SIZE)}
            >
              Next
            </button>
          </div>
        ) : null}
      </div>

      {review ? (
        <div
          className="review-overlay"
          role="presentation"
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) {
              setReview(null);
            }
          }}
        >
          <div
            className="review-dialog"
            role="dialog"
            aria-modal="true"
            aria-labelledby="review-dialog-title"
          >
            <div className="review-dialog-header">
              <div>
                <span className="eyebrow">HUMAN REVIEW</span>
                <h3 id="review-dialog-title">
                  {review.document.filename}
                </h3>
                <p>
                  {review.document.document_type
                    ? DOCUMENT_TYPE_LABELS[
                        review.document.document_type
                      ]
                    : "Unclassified"}
                  {review.document.language
                    ? ` · ${review.document.language.toUpperCase()}`
                    : ""}
                  {` · Review version ${review.document.review_version}`}
                  {` · ${review.document.validation_status}`}
                </p>
              </div>

              <button
                type="button"
                className="text-button"
                onClick={() => setReview(null)}
              >
                Close
              </button>
            </div>

            {review.error ? (
              <p className="review-message review-message-error">
                {review.error}
              </p>
            ) : null}

            {review.notice ? (
              <p className="review-message review-message-success">
                {review.notice}
              </p>
            ) : null}

            <div className="review-grid">
              <section className="review-pane">
                <h4>
                  <FileText size={16} />
                  Original text
                </h4>

                {review.textLoading ? (
                  <p>Loading extracted text...</p>
                ) : review.textError ? (
                  <p className="document-text-viewer-error">
                    {review.textError}
                  </p>
                ) : (
                  <pre className="review-text">
                    {review.text ||
                      "No text could be extracted from this document."}
                  </pre>
                )}
              </section>

              <section className="review-pane">
                <h4>
                  <Pencil size={16} />
                  Extracted fields
                </h4>

                {review.document.extraction_warnings?.length ? (
                  <div className="review-warnings">
                    <strong>Validation warnings</strong>
                    <ul>
                      {review.document.extraction_warnings.map(
                        (warning, index) => (
                          <li key={`${warning.code}-${index}`}>
                            {warning.message}
                          </li>
                        ),
                      )}
                    </ul>
                  </div>
                ) : null}

                {review.drafts.length === 0 ? (
                  <p className="review-empty">
                    No structured fields were extracted for this
                    document.
                  </p>
                ) : (
                  <div className="review-fields">
                    {review.drafts.map((draft) => {
                      const metadata =
                        review.document.field_metadata?.[draft.key];
                      const useTextarea =
                        draft.kind === "json" ||
                        (draft.kind === "string" &&
                          draft.raw.length > 80);

                      return (
                        <label
                          className="review-field"
                          key={draft.key}
                        >
                          <span className="review-field-label">
                            <strong>{draft.key}</strong>
                            {metadata ? (
                              <small>
                                {metadata.source} ·{" "}
                                {Math.round(
                                  metadata.confidence * 100,
                                )}
                                %
                                {metadata.page
                                  ? ` · page ${metadata.page}`
                                  : ""}
                              </small>
                            ) : (
                              <small>human</small>
                            )}
                          </span>

                          {useTextarea ? (
                            <textarea
                              rows={draft.kind === "json" ? 4 : 2}
                              value={draft.raw}
                              readOnly={!canReview}
                              onChange={(event) =>
                                updateDraft(
                                  draft.key,
                                  event.target.value,
                                )
                              }
                            />
                          ) : (
                            <input
                              type={
                                draft.kind === "number"
                                  ? "number"
                                  : "text"
                              }
                              step={draft.kind === "number" ? "any" : undefined}
                              value={draft.raw}
                              readOnly={!canReview}
                              onChange={(event) =>
                                updateDraft(
                                  draft.key,
                                  event.target.value,
                                )
                              }
                            />
                          )}
                        </label>
                      );
                    })}
                  </div>
                )}

                <label className="review-field">
                  <span className="review-field-label">
                    <strong>Review note</strong>
                    <small>
                      Optional for approval; required to reject
                    </small>
                  </span>
                  <textarea
                    rows={3}
                    value={review.note}
                    readOnly={!canReview}
                    placeholder="Explain a correction or rejection reason..."
                    onChange={(event) =>
                      setReview({
                        ...review,
                        note: event.target.value,
                        error: "",
                        notice: "",
                      })
                    }
                  />
                </label>

                {canReview ? (
                  <div className="review-actions">
                    <button
                      type="button"
                      className="primary-button"
                      disabled={review.saving}
                      onClick={() => void handleSaveEdits()}
                    >
                      <Save size={16} />
                      Save changes
                    </button>

                    <button
                      type="button"
                      className="primary-button"
                      disabled={review.saving}
                      onClick={() =>
                        void handleReviewDecision("validated")
                      }
                    >
                      <ShieldCheck size={16} />
                      Approve
                    </button>

                    <button
                      type="button"
                      className="danger-button"
                      disabled={review.saving}
                      onClick={() =>
                        void handleReviewDecision("rejected")
                      }
                    >
                      <XCircle size={16} />
                      Reject
                    </button>

                    {review.document.validation_status !==
                    "unvalidated" ? (
                      <button
                        type="button"
                        className="text-button"
                        disabled={review.saving}
                        onClick={() =>
                          void handleReviewDecision("unvalidated")
                        }
                      >
                        <RotateCcw size={15} />
                        Reopen
                      </button>
                    ) : null}
                  </div>
                ) : (
                  <p className="review-empty">
                    Your role can view this review but cannot change
                    it.
                  </p>
                )}
              </section>
            </div>

            <section className="review-history">
              <h4>
                <History size={16} />
                Review history
              </h4>

              {review.eventsLoading ? (
                <p>Loading history...</p>
              ) : review.events.length === 0 ? (
                <p className="review-empty">No review actions yet.</p>
              ) : (
                <ol>
                  {review.events.map((event) => (
                    <li key={event.id}>
                      <strong>
                        {formatReviewAction(event.action)}
                        {event.field_name
                          ? ` · ${event.field_name}`
                          : ""}
                      </strong>
                      <span className="review-history-meta">
                        {formatDate(event.created_at)}
                        {event.actor_user_id
                          ? ` · ${event.actor_user_id.slice(0, 8)}`
                          : ""}
                      </span>
                      {event.action === "edit" ? (
                        <code>
                          {formatEventValue(event.previous_value)} →{" "}
                          {formatEventValue(event.new_value)}
                        </code>
                      ) : (
                        <span>
                          {formatEventValue(event.previous_value)} →{" "}
                          {formatEventValue(event.new_value)}
                        </span>
                      )}
                      {event.comment ? (
                        <q>{event.comment}</q>
                      ) : null}
                    </li>
                  ))}
                </ol>
              )}
            </section>
          </div>
        </div>
      ) : null}
    </div>
  );
}
