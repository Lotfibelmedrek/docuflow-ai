"use client";

import {
  type ChangeEvent,
  useCallback,
  useEffect,
  useMemo,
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
  Plus,
  Search,
  Trash2,
} from "lucide-react";

import {
  deleteDocument,
  documentDownloadUrl,
  listDocuments,
  uploadDocument,
  type ApiDocument,
  type DocumentRecordStatus,
} from "@/lib/documents";

type DocumentsPanelProps = {
  organizationId: string;
  organizationName: string;
  canUpload?: boolean;
  canDelete?: boolean;
  compact?: boolean;
  onViewAll?: () => void;
};

const ACCEPTED_TYPES = [
  "application/pdf",
  "image/png",
  "image/jpeg",
];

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
        label: "Approved",
        className: "status-approved",
        Icon: CheckCircle2,
      };

    case "failed":
      return {
        label: "Review needed",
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
  compact = false,
  onViewAll,
}: DocumentsPanelProps) {
  const [documents, setDocuments] = useState<ApiDocument[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState("");
  const [busyId, setBusyId] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  const loadDocuments = useCallback(async () => {
    if (!organizationId) {
      return;
    }

    setLoading(true);
    setError("");

    const result = await listDocuments(organizationId);

    if (result.status === 200 && result.data) {
      setDocuments(result.data.documents ?? []);
    } else {
      setError("Unable to load documents for this workspace.");
    }

    setLoading(false);
  }, [organizationId]);

  useEffect(() => {
    // Documents are reloaded whenever the active workspace changes.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void loadDocuments();
  }, [loadDocuments]);

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();

    if (!needle) {
      return documents;
    }

    return documents.filter((document) =>
      [document.filename, document.content_type, document.status]
        .join(" ")
        .toLowerCase()
        .includes(needle),
    );
  }, [documents, query]);

  const visible = compact ? filtered.slice(0, 5) : filtered;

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
              {canDelete ? <th></th> : null}
            </tr>
          </thead>

          <tbody>
            {loading ? (
              <tr>
                <td
                  colSpan={canDelete ? 5 : 4}
                  className="empty-state"
                >
                  Loading documents...
                </td>
              </tr>
            ) : error ? (
              <tr>
                <td
                  colSpan={canDelete ? 5 : 4}
                  className="empty-state"
                >
                  {error}
                </td>
              </tr>
            ) : visible.length === 0 ? (
              <tr>
                <td
                  colSpan={canDelete ? 5 : 4}
                  className="empty-state"
                >
                  {documents.length === 0
                    ? "No documents yet. Upload your first file."
                    : "No documents match your search."}
                </td>
              </tr>
            ) : (
              visible.map((document) => {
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
                    </td>

                    <td className="amount-cell">
                      {formatBytes(document.file_size)}
                    </td>

                    {canDelete ? (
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
                        </div>
                      </td>
                    ) : null}
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>

      <div className="table-footer">
        Showing {visible.length} of {documents.length} document
        {documents.length === 1 ? "" : "s"}
      </div>
    </div>
  );
}
