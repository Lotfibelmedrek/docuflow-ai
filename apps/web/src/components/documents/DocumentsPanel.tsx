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
  Eye,
  FileText,
  Plus,
  RotateCcw,
  Search,
  ShieldCheck,
  Trash2,
  XCircle,
} from "lucide-react";

import {
  deleteDocument,
  documentDownloadUrl,
  getDocumentText,
  listDocuments,
  reprocessDocument,
  uploadDocument,
  validateDocument,
  type ApiDocument,
  type DocumentRecordStatus,
  type DocumentType,
  type DocumentValidationStatus,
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

type TextViewerState = {
  filename: string;
  text: string;
  loading: boolean;
  error: string;
};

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
  const [textViewer, setTextViewer] = useState<TextViewerState | null>(
    null,
  );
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

      const result = await listDocuments(organizationId, {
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
      });

      if (result.status === 200 && result.data) {
        setDocuments(result.data.documents ?? []);
        setTotal(result.data.total ?? 0);
      } else if (!silent) {
        setError("Unable to load documents for this workspace.");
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
    setTextViewer({
      filename: document.filename,
      text: "",
      loading: true,
      error: "",
    });

    const result = await getDocumentText(organizationId, document.id);

    if (result.status === 200 && result.data) {
      setTextViewer({
        filename: document.filename,
        text: result.data.text,
        loading: false,
        error: "",
      });
    } else {
      setTextViewer({
        filename: document.filename,
        text: "",
        loading: false,
        error: "Unable to load the extracted text.",
      });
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
    );

    setBusyId(null);

    if (result.status >= 200 && result.status < 300) {
      await loadDocuments();
    } else {
      setUploadError("Unable to update the review status.");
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
                            aria-label={`View text of ${document.filename}`}
                            title="View extracted text"
                            onClick={() => void handleViewText(document)}
                          >
                            <Eye size={17} />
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

                        {canReview &&
                        document.status === "processed" &&
                        document.validation_status !== "rejected" ? (
                          <button
                            type="button"
                            className="row-menu"
                            aria-label={`Reject ${document.filename}`}
                            title="Mark as rejected"
                            disabled={busyId === document.id}
                            onClick={() =>
                              void handleValidation(
                                document,
                                "rejected",
                              )
                            }
                          >
                            <XCircle size={17} />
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

      {textViewer ? (
        <div className="document-text-viewer">
          <div className="document-text-viewer-header">
            <strong>{textViewer.filename}</strong>
            <button
              type="button"
              className="text-button"
              onClick={() => setTextViewer(null)}
            >
              Close
            </button>
          </div>

          {textViewer.loading ? (
            <p>Loading extracted text...</p>
          ) : textViewer.error ? (
            <p className="document-text-viewer-error">
              {textViewer.error}
            </p>
          ) : (
            <pre>
              {textViewer.text ||
                "No text could be extracted from this document."}
            </pre>
          )}
        </div>
      ) : null}
    </div>
  );
}
