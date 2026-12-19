export type DocumentRecordStatus =
  | "uploaded"
  | "processing"
  | "processed"
  | "failed";

export type DocumentType =
  | "invoice"
  | "purchase_order"
  | "quote"
  | "receipt"
  | "contract"
  | "other";

export type DocumentValidationStatus =
  | "unvalidated"
  | "validated"
  | "rejected";

export type ExtractionWarning = {
  code: string;
  severity: string;
  fields: string[];
  message: string;
};

export type FieldMetadata = {
  source: string;
  confidence: number;
  page?: number;
  bbox?: [number, number, number, number];
};

export type ApiDocument = {
  id: string;
  organization_id: string;
  uploaded_by: string | null;
  filename: string;
  content_type: string;
  file_size: number;
  status: DocumentRecordStatus;
  page_count: number | null;
  word_count: number | null;
  extraction_method: string | null;
  text_preview: string | null;
  document_type: DocumentType | null;
  language: string | null;
  classification_confidence: number | null;
  structured_data: Record<string, unknown> | null;
  extraction_warnings: ExtractionWarning[] | null;
  field_metadata: Record<string, FieldMetadata> | null;
  validation_status: DocumentValidationStatus;
  validated_by: string | null;
  validated_at: string | null;
  review_version: number;
  processing_error: string | null;
  processed_at: string | null;
  created_at: string;
};

export type DocumentTextResponse = {
  id: string;
  status: DocumentRecordStatus;
  page_count: number | null;
  word_count: number | null;
  extraction_method: string | null;
  text: string;
};

export type DocumentStats = {
  organization_id: string;
  total: number;
  by_status: {
    uploaded: number;
    processing: number;
    processed: number;
    failed: number;
  };
  processed_percentage: number;
  total_pages: number;
  total_words: number;
  total_size_bytes: number;
  ocr_count: number;
  native_count: number;
  mixed_count: number;
  avg_processing_seconds: number | null;
  median_processing_seconds: number | null;
  daily_activity: {
    date: string;
    uploaded: number;
    processed: number;
  }[];
  top_documents_by_words: {
    id: string;
    filename: string;
    status: DocumentRecordStatus;
    word_count: number;
    page_count: number;
  }[];
  recent_documents: {
    id: string;
    filename: string;
    status: DocumentRecordStatus;
    created_at: string;
    processed_at: string | null;
  }[];
};

export type DocumentListResponse = {
  total: number;
  limit?: number;
  offset?: number;
  documents: ApiDocument[];
};

export type DocumentListOptions = {
  limit?: number;
  offset?: number;
  q?: string;
  status?: DocumentRecordStatus;
  documentType?: DocumentType;
  validationStatus?: DocumentValidationStatus;
  sort?: string;
};

export type ReviewEvent = {
  id: string;
  document_id: string;
  actor_user_id: string | null;
  action: string;
  field_name: string | null;
  previous_value: unknown;
  new_value: unknown;
  comment: string | null;
  created_at: string;
};

export type ReviewQueueResponse = {
  organization_id: string;
  total: number;
  limit: number;
  offset: number;
  counts: {
    pending: number;
    validated: number;
    rejected: number;
  };
  documents: ApiDocument[];
};

export type DocumentActionResult = {
  status: number;
  message?: string;
  detail?: string;
};

function errorDetail(payload: unknown): string | undefined {
  if (!payload || typeof payload !== "object" || !("detail" in payload)) {
    return undefined;
  }

  const detail = (payload as { detail?: unknown }).detail;

  if (typeof detail === "string") {
    return detail;
  }

  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) => {
        if (item && typeof item === "object" && "msg" in item) {
          const msg = (item as { msg?: unknown }).msg;
          return typeof msg === "string" ? msg : null;
        }

        return typeof item === "string" ? item : null;
      })
      .filter((item): item is string => Boolean(item));

    return messages.length ? messages.join("; ") : undefined;
  }

  return undefined;
}

async function requestJson<T>(
  path: string,
  init?: RequestInit,
): Promise<{ status: number; data: T | null }> {
  try {
    const response = await fetch(path, {
      cache: "no-store",
      credentials: "same-origin",
      ...init,
    });

    const data = (await response.json().catch(() => null)) as
      | T
      | null;

    return { status: response.status, data };
  } catch {
    return { status: 503, data: null };
  }
}

export async function listDocuments(
  organizationId: string,
  options: DocumentListOptions = {},
): Promise<{ status: number; data: DocumentListResponse | null }> {
  const params = new URLSearchParams({
    organization_id: organizationId,
  });

  if (typeof options.limit === "number") {
    params.set("limit", String(options.limit));
  }

  if (typeof options.offset === "number" && options.offset > 0) {
    params.set("offset", String(options.offset));
  }

  if (options.q) {
    params.set("q", options.q);
  }

  if (options.status) {
    params.set("status", options.status);
  }

  if (options.documentType) {
    params.set("document_type", options.documentType);
  }

  if (options.validationStatus) {
    params.set("validation_status", options.validationStatus);
  }

  if (options.sort) {
    params.set("sort", options.sort);
  }

  const result = await requestJson<DocumentListResponse>(
    `/api/documents?${params.toString()}`,
  );

  return { status: result.status, data: result.data };
}

export async function uploadDocument(
  organizationId: string,
  file: File,
): Promise<DocumentActionResult> {
  const formData = new FormData();

  formData.append("organization_id", organizationId);
  formData.append("file", file);

  const result = await requestJson<{
    message?: string;
    detail?: unknown;
  }>("/api/documents", {
    method: "POST",
    body: formData,
  });

  return {
    status: result.status,
    message: result.data?.message,
    detail:
      typeof result.data?.detail === "string"
        ? result.data.detail
        : undefined,
  };
}

export async function deleteDocument(
  organizationId: string,
  documentId: string,
): Promise<DocumentActionResult> {
  const result = await requestJson<{
    message?: string;
    detail?: unknown;
  }>(
    `/api/documents/${documentId}?organization_id=${encodeURIComponent(
      organizationId,
    )}`,
    { method: "DELETE" },
  );

  return {
    status: result.status,
    message: result.data?.message,
    detail:
      typeof result.data?.detail === "string"
        ? result.data.detail
        : undefined,
  };
}

export function documentDownloadUrl(
  organizationId: string,
  documentId: string,
): string {
  return `/api/documents/${documentId}/download?organization_id=${encodeURIComponent(
    organizationId,
  )}`;
}

export async function getDocumentText(
  organizationId: string,
  documentId: string,
): Promise<{
  status: number;
  data: DocumentTextResponse | null;
}> {
  return requestJson<DocumentTextResponse>(
    `/api/documents/${documentId}/text?organization_id=${encodeURIComponent(
      organizationId,
    )}`,
  );
}

export async function reprocessDocument(
  organizationId: string,
  documentId: string,
): Promise<DocumentActionResult> {
  const result = await requestJson<{
    message?: string;
    detail?: unknown;
  }>(
    `/api/documents/${documentId}/reprocess?organization_id=${encodeURIComponent(
      organizationId,
    )}`,
    { method: "POST" },
  );

  return {
    status: result.status,
    message: result.data?.message,
    detail:
      typeof result.data?.detail === "string"
        ? result.data.detail
        : undefined,
  };
}

export async function validateDocument(
  organizationId: string,
  documentId: string,
  status: DocumentValidationStatus,
  note?: string,
  expectedVersion?: number,
): Promise<{
  status: number;
  data: ApiDocument | null;
  detail?: string;
}> {
  const result = await requestJson<ApiDocument & { detail?: unknown }>(
    `/api/documents/${documentId}/validate?organization_id=${encodeURIComponent(
      organizationId,
    )}`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        status,
        note,
        expected_version: expectedVersion,
      }),
    },
  );
  const succeeded = result.status >= 200 && result.status < 300;

  return {
    status: result.status,
    data: succeeded ? result.data : null,
    detail: succeeded ? undefined : errorDetail(result.data),
  };
}

export async function updateStructuredData(
  organizationId: string,
  documentId: string,
  structuredData: Record<string, unknown>,
  documentType?: DocumentType,
  expectedVersion?: number,
): Promise<{
  status: number;
  data: ApiDocument | null;
  detail?: string;
}> {
  const result = await requestJson<ApiDocument & { detail?: unknown }>(
    `/api/documents/${documentId}/structured-data?organization_id=${encodeURIComponent(
      organizationId,
    )}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        document_type: documentType,
        structured_data: structuredData,
        expected_version: expectedVersion,
      }),
    },
  );
  const succeeded = result.status >= 200 && result.status < 300;

  return {
    status: result.status,
    data: succeeded ? result.data : null,
    detail: succeeded ? undefined : errorDetail(result.data),
  };
}

export async function getReviewEvents(
  organizationId: string,
  documentId: string,
): Promise<{
  status: number;
  data: { document_id: string; events: ReviewEvent[] } | null;
}> {
  return requestJson<{ document_id: string; events: ReviewEvent[] }>(
    `/api/documents/${documentId}/review-events?organization_id=${encodeURIComponent(
      organizationId,
    )}`,
  );
}

export async function getReviewQueue(
  organizationId: string,
  options: { limit?: number; offset?: number } = {},
): Promise<{ status: number; data: ReviewQueueResponse | null }> {
  const params = new URLSearchParams({
    organization_id: organizationId,
  });

  if (typeof options.limit === "number") {
    params.set("limit", String(options.limit));
  }

  if (typeof options.offset === "number" && options.offset > 0) {
    params.set("offset", String(options.offset));
  }

  return requestJson<ReviewQueueResponse>(
    `/api/reviews/queue?${params.toString()}`,
  );
}

export async function getDocumentStats(
  organizationId: string,
): Promise<{ status: number; data: DocumentStats | null }> {
  return requestJson<DocumentStats>(
    `/api/documents/stats?organization_id=${encodeURIComponent(
      organizationId,
    )}`,
  );
}

export type AskSource = {
  document_id: string;
  filename: string;
  excerpt: string;
  score: number;
  page: number | null;
  chunk_index?: number | null;
};

export type AskResponse = {
  answer: string;
  mode: "llm" | "extractive" | "refusal";
  model: string | null;
  sources: AskSource[];
  warnings?: string[];
};

export async function askDocuments(
  organizationId: string,
  question: string,
): Promise<{ status: number; data: AskResponse | null }> {
  return requestJson<AskResponse>("/api/documents/ask", {
    method: "POST",
    body: JSON.stringify({ question, organization_id: organizationId }),
  });
}
