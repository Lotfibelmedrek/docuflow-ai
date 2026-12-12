
export type OrganizationRole =
  | "owner"
  | "admin"
  | "operator"
  | "reviewer"
  | "viewer";

export type WorkspaceSummary = {
  id: string;
  name: string;
  slug: string;
  role: string;
  is_active: boolean;
};

export type OrganizationMember = {
  membership_id: string;
  user_id: string;
  email: string;
  full_name: string;
  role: OrganizationRole;
  created_at: string;
};

export type OrganizationDetail = {
  id: string;
  name: string;
  slug: string;
  is_active: boolean;
  created_at: string;
  updated_at: string;
  members: OrganizationMember[];
};

export type OrgActionResponse = {
  status: number;
  message?: string;
  detail?: string;
};

async function requestJson<T>(
  path: string,
  init?: RequestInit,
): Promise<{ status: number; data: T | null }> {
  try {
    const response = await fetch(path, {
      cache: "no-store",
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

export async function listMyOrganizations(): Promise<{
  status: number;
  data: WorkspaceSummary[] | null;
}> {
  const result = await requestJson<WorkspaceSummary[]>("/api/org");

  return { status: result.status, data: result.data };
}

export async function getOrganization(
  organizationId: string,
): Promise<{ status: number; data: OrganizationDetail | null }> {
  const result = await requestJson<OrganizationDetail>(
    `/api/org/${organizationId}`,
  );

  return { status: result.status, data: result.data };
}

export async function addOrganizationMember(
  organizationId: string,
  email: string,
  role: OrganizationRole,
): Promise<OrgActionResponse> {
  const result = await requestJson<{
    message?: string;
  }>(`/api/org/${organizationId}/members`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, role }),
  });

  return { status: result.status, message: result.data?.message };
}

export async function changeOrganizationMemberRole(
  organizationId: string,
  userId: string,
  role: OrganizationRole,
): Promise<OrgActionResponse> {
  const result = await requestJson<{ message?: string }>(
    `/api/org/${organizationId}/members/${userId}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ role }),
    },
  );

  return { status: result.status, message: result.data?.message };
}

export async function removeOrganizationMember(
  organizationId: string,
  userId: string,
): Promise<OrgActionResponse> {
  const result = await requestJson<{ message?: string }>(
    `/api/org/${organizationId}/members/${userId}`,
    { method: "DELETE" },
  );

  return { status: result.status, message: result.data?.message };
}

export async function leaveOrganization(
  organizationId: string,
): Promise<OrgActionResponse> {
  const result = await requestJson<{ message?: string; detail?: string }>(
    `/api/org/${organizationId}/leave`,
    { method: "POST" },
  );

  return {
    status: result.status,
    message: result.data?.message,
    detail: result.data?.detail,
  };
}

export async function transferOrganizationOwnership(
  organizationId: string,
  userId: string,
): Promise<OrgActionResponse> {
  const result = await requestJson<{ message?: string; detail?: string }>(
    `/api/org/${organizationId}/transfer`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ user_id: userId }),
    },
  );

  return {
    status: result.status,
    message: result.data?.message,
    detail: result.data?.detail,
  };
}
