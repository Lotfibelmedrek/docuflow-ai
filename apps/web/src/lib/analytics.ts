export type AnalyticsCurrencyTotal = {
  month: string | null;
  currency: string | null;
  document_count: number;
  total_amount: number | null;
  subtotal: number | null;
  subtotal_count: number;
  tax_amount: number | null;
};

export type AnalyticsSupplier = {
  vendor: string;
  currency: string | null;
  document_count: number;
  total_amount: number | null;
};

export type AnalyticsCurrencyBucketEntry = {
  currency: string | null;
  document_count: number;
  total_amount: number | null;
};

export type AnalyticsDueBucket = {
  document_count: number;
  by_currency: AnalyticsCurrencyBucketEntry[];
};

export type AnalyticsOverdueDocument = {
  id: string;
  filename: string;
  document_number: string | null;
  vendor: string | null;
  due_date: string | null;
  currency: string | null;
  total_amount: number | null;
  validation_status: string;
  days_overdue: number;
};

export type AnalyticsConfidenceByType = {
  document_type: string;
  processed_count: number;
  average_classification_confidence: number | null;
  average_field_confidence: number | null;
  field_count: number;
};

export type AnalyticsReviewWorkload = {
  pending: number;
  validated: number;
  rejected: number;
  total_processed: number;
  oldest_pending_created_at: string | null;
  oldest_pending_age_hours: number | null;
  actions_last_7_days: Record<string, number>;
  decisions_by_reviewer: {
    user_id: string;
    full_name: string | null;
    decision_count: number;
  }[];
};

export type AnalyticsExtractionByType = {
  document_type: string;
  total: number;
  processed: number;
  failed: number;
  in_progress: number;
  success_rate: number | null;
  average_classification_confidence: number | null;
};

export type AnalyticsOverview = {
  organization_id: string;
  generated_at: string;
  has_data: boolean;
  invoice_totals_by_month_currency: AnalyticsCurrencyTotal[];
  invoice_document_count: number;
  supplier_distribution: AnalyticsSupplier[];
  due_dates: {
    as_of: string;
    overdue: AnalyticsDueBucket;
    upcoming: AnalyticsDueBucket;
    without_due_date: AnalyticsDueBucket;
    overdue_documents: AnalyticsOverdueDocument[];
  };
  confidence: {
    average_classification_confidence: number | null;
    classification_confidence_count: number;
    average_field_confidence: number | null;
    field_confidence_count: number;
    by_document_type: AnalyticsConfidenceByType[];
  };
  review_workload: AnalyticsReviewWorkload;
  extraction_by_type: AnalyticsExtractionByType[];
};

export async function getAnalyticsOverview(
  organizationId: string,
): Promise<{ status: number; data: AnalyticsOverview | null }> {
  try {
    const response = await fetch(
      `/api/analytics/overview?organization_id=${encodeURIComponent(
        organizationId,
      )}`,
      {
        cache: "no-store",
        credentials: "same-origin",
      },
    );
    const data = (await response.json().catch(() => null)) as
      | AnalyticsOverview
      | null;

    return { status: response.status, data };
  } catch {
    return { status: 503, data: null };
  }
}

export function analyticsExportUrl(
  organizationId: string,
  documentType?: string,
): string {
  const params = new URLSearchParams({
    organization_id: organizationId,
  });

  if (documentType) {
    params.set("document_type", documentType);
  }

  return `/api/analytics/export?${params.toString()}`;
}
