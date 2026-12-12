"use client";

import { useCallback, useEffect, useState } from "react";

import {
  AlertCircle,
  CheckCircle2,
  Clock3,
  Download,
  Eye,
  RefreshCw,
  RotateCcw,
} from "lucide-react";

import {
  documentDownloadUrl,
  getDocumentText,
  listDocuments,
  reprocessDocument,
  type ApiDocument,
} from "@/lib/documents";

type ProcessingPanelProps = {
  organizationId: string;
  canManage?: boolean;
};

type TextViewerState = {
  filename: string;
  text: string;
  loading: boolean;
  error: string;
};

function formatRelativeTime(value: string | null): string {
  if (!value) {
    return "";
  }

  const diffMs = Date.now() - new Date(value).getTime();

  if (Number.isNaN(diffMs)) {
    return "";
  }

  const seconds = Math.floor(diffMs / 1000);

  if (seconds < 60) {
    return "just now";
  }

  const minutes = Math.floor(seconds / 60);

  if (minutes < 60) {
    return `${minutes} minute${minutes === 1 ? "" : "s"} ago`;
  }

  const hours = Math.floor(minutes / 60);

  if (hours < 24) {
    return `${hours} hour${hours === 1 ? "" : "s"} ago`;
  }

  const days = Math.floor(hours / 24);

  return `${days} day${days === 1 ? "" : "s"} ago`;
}

function byCreatedAsc(a: ApiDocument, b: ApiDocument): number {
  return a.created_at.localeCompare(b.created_at);
}

function byFinishedDesc(a: ApiDocument, b: ApiDocument): number {
  const aTime = a.processed_at ?? a.created_at;
  const bTime = b.processed_at ?? b.created_at;

  return bTime.localeCompare(aTime);
}

export default function ProcessingPanel({
  organizationId,
  canManage = false,
}: ProcessingPanelProps) {
  const [documents, setDocuments] = useState<ApiDocument[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [busyId, setBusyId] = useState<string | null>(null);
  const [textViewer, setTextViewer] =
    useState<TextViewerState | null>(null);

  const loadDocuments = useCallback(
    async (silent = false) => {
      if (!organizationId) {
        return;
      }

      if (!silent) {
        setLoading(true);
        setError("");
      }

      const result = await listDocuments(organizationId);

      if (result.status === 200 && result.data) {
        setDocuments(result.data.documents ?? []);
      } else if (!silent) {
        setError("Unable to load the processing queue.");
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
    void loadDocuments();
  }, [loadDocuments]);

  const pending = documents
    .filter(
      (document) =>
        document.status === "uploaded" ||
        document.status === "processing",
    )
    .sort(byCreatedAsc);

  const failed = documents
    .filter((document) => document.status === "failed")
    .sort(byFinishedDesc);

  const recentProcessed = documents
    .filter((document) => document.status === "processed")
    .sort(byFinishedDesc)
    .slice(0, 5);

  const hasPending = pending.length > 0;

  useEffect(() => {
    if (!hasPending) {
      return;
    }

    // Extraction runs in the background: silently refresh the queue
    // until every document reaches a final state.
    const timer = setInterval(() => {
      void loadDocuments(true);
    }, 4000);

    return () => clearInterval(timer);
  }, [hasPending, loadDocuments]);

  async function handleRetry(document: ApiDocument) {
    setBusyId(document.id);
    setError("");

    const result = await reprocessDocument(
      organizationId,
      document.id,
    );

    setBusyId(null);

    if (result.status >= 200 && result.status < 300) {
      await loadDocuments(true);
    } else {
      setError("Unable to restart processing for this document.");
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

  function renderActions(document: ApiDocument) {
    return (
      <div className="flex items-center gap-1">
        <a
          className="row-menu"
          href={documentDownloadUrl(organizationId, document.id)}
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

        {canManage &&
        (document.status === "failed" ||
          document.status === "uploaded") ? (
          <button
            type="button"
            className="row-menu"
            aria-label={`Retry processing ${document.filename}`}
            title={
              document.processing_error ??
              "Restart processing"
            }
            disabled={busyId === document.id}
            onClick={() => void handleRetry(document)}
          >
            <RotateCcw size={17} />
          </button>
        ) : null}
      </div>
    );
  }

  return (
    <div className="panel documents-panel">
      <div className="panel-header">
        <div>
          <h2>Extraction queue</h2>
          <p>
            Background text extraction, oldest documents first.
          </p>
        </div>

        <button
          type="button"
          className="text-button"
          onClick={() => void loadDocuments()}
          disabled={loading}
        >
          <RefreshCw size={15} />
          Refresh
        </button>
      </div>

      {error ? (
        <p className="px-5 pt-4 text-sm text-[#dc6262]">{error}</p>
      ) : null}

      {loading ? (
        <p className="px-5 py-4 text-sm text-[#778197]">
          Loading processing queue...
        </p>
      ) : (
        <>
          <div className="px-5 pt-5">
            <h3>
              In queue ({pending.length})
            </h3>
          </div>

          <div className="activity-list">
            {pending.map((document, index) => (
              <div className="activity-item" key={document.id}>
                <div className="activity-icon blue">
                  <Clock3 size={16} />
                </div>

                <div className="activity-copy">
                  <strong>
                    #{index + 1} {document.filename}
                  </strong>
                  <span>
                    {document.status === "processing"
                      ? "Processing"
                      : "Waiting"}{" "}
                    · {formatRelativeTime(document.created_at)}
                  </span>
                </div>

                {renderActions(document)}
              </div>
            ))}

            {pending.length === 0 ? (
              <p className="px-5 pb-4 text-sm text-[#778197]">
                Nothing is waiting. New uploads enter the queue
                here automatically.
              </p>
            ) : null}
          </div>

          <div className="px-5 pt-2">
            <h3>
              Needs attention ({failed.length})
            </h3>
          </div>

          <div className="activity-list">
            {failed.map((document) => (
              <div className="activity-item" key={document.id}>
                <div className="activity-icon orange">
                  <AlertCircle size={16} />
                </div>

                <div className="activity-copy">
                  <strong>{document.filename}</strong>
                  <span>
                    Failed ·{" "}
                    {formatRelativeTime(
                      document.processed_at ?? document.created_at,
                    )}
                  </span>
                  {document.processing_error ? (
                    <small title={document.processing_error}>
                      {document.processing_error.slice(0, 140)}
                    </small>
                  ) : null}
                </div>

                {renderActions(document)}
              </div>
            ))}

            {failed.length === 0 ? (
              <p className="px-5 pb-4 text-sm text-[#778197]">
                No failures. Documents whose extraction fails
                appear here with a retry option.
              </p>
            ) : null}
          </div>

          <div className="px-5 pt-2">
            <h3>Recently processed</h3>
          </div>

          <div className="activity-list">
            {recentProcessed.map((document) => (
              <div className="activity-item" key={document.id}>
                <div className="activity-icon green">
                  <CheckCircle2 size={16} />
                </div>

                <div className="activity-copy">
                  <strong>{document.filename}</strong>
                  <span>
                    {document.page_count ?? 0} page
                    {document.page_count === 1 ? "" : "s"} ·{" "}
                    {document.word_count ?? 0} words
                    {document.extraction_method === "ocr"
                      ? " · OCR"
                      : document.extraction_method === "mixed"
                        ? " · partial OCR"
                        : ""}
                  </span>
                  <small>
                    {formatRelativeTime(
                      document.processed_at ?? document.created_at,
                    )}
                  </small>
                </div>

                {renderActions(document)}
              </div>
            ))}

            {recentProcessed.length === 0 ? (
              <p className="px-5 pb-4 text-sm text-[#778197]">
                No processed documents yet.
              </p>
            ) : null}
          </div>
        </>
      )}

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
