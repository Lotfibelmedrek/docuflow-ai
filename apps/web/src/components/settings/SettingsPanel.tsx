"use client";

import { useCallback, useEffect, useState } from "react";

import {
  addOrganizationMember,
  changeOrganizationMemberRole,
  getOrganization,
  leaveOrganization,
  listMyOrganizations,
  removeOrganizationMember,
  transferOrganizationOwnership,
  type OrganizationMember,
  type OrganizationRole,
  type WorkspaceSummary,
} from "@/lib/org";

import GoogleSignInButton from "@/components/auth/GoogleSignInButton";

const memberRoles: OrganizationRole[] = [
  "owner",
  "admin",
  "operator",
  "reviewer",
  "viewer",
];

type SettingsPanelProps = {
  activeOrganizationId?: string;
};

export default function SettingsPanel({
  activeOrganizationId,
}: SettingsPanelProps) {
  const [workspaces, setWorkspaces] = useState<WorkspaceSummary[]>([]);
  const [workspace, setWorkspace] = useState<WorkspaceSummary | null>(
    null,
  );
  const [members, setMembers] = useState<OrganizationMember[]>([]);
  const [membersRestricted, setMembersRestricted] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const [memberEmail, setMemberEmail] = useState("");
  const [memberRole, setMemberRole] =
    useState<OrganizationRole>("viewer");
  const [actionLoading, setActionLoading] = useState(false);
  const [actionMessage, setActionMessage] = useState("");
  const [actionError, setActionError] = useState("");

  const loadWorkspace = useCallback(async () => {
    setLoading(true);
    setError("");

    const organizations = await listMyOrganizations();

    if (organizations.status !== 200 || !organizations.data) {
      setError(
        "Unable to load your workspaces. Please try again.",
      );
      setLoading(false);

      return;
    }

    const activeWorkspace =
      (activeOrganizationId
        ? organizations.data.find(
            (item) => item.id === activeOrganizationId,
          )
        : undefined) ??
      organizations.data.find(
        (item) => item.is_active !== false,
      ) ??
      organizations.data[0] ??
      null;

    setWorkspaces(organizations.data);
    setWorkspace(activeWorkspace);

    if (!activeWorkspace) {
      setMembers([]);
      setMembersRestricted(false);
      setLoading(false);

      return;
    }

    const canManageMembers =
      activeWorkspace.role === "owner" ||
      activeWorkspace.role === "admin";

    setMembersRestricted(!canManageMembers);

    if (!canManageMembers) {
      setMembers([]);
      setLoading(false);

      return;
    }

    const detail = await getOrganization(activeWorkspace.id);

    if (detail.status === 200 && detail.data) {
      setMembers(detail.data.members ?? []);
      setError("");
    } else {
      setError("Unable to load the workspace members.");
    }

    setLoading(false);
  }, [activeOrganizationId]);

  useEffect(() => {
    // The workspace and its members are loaded from the backend on mount.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void loadWorkspace();
  }, [loadWorkspace]);

  async function handleAddMember() {
    const email = memberEmail.trim().toLowerCase();

    if (!workspace || !email) {
      return;
    }

    setActionLoading(true);
    setActionError("");
    setActionMessage("");

    const result = await addOrganizationMember(
      workspace.id,
      email,
      memberRole,
    );

    setActionLoading(false);

    if (result.status >= 200 && result.status < 300) {
      setActionMessage("Member added successfully.");
      setMemberEmail("");
      await loadWorkspace();
    } else {
      setActionError(
        "Unable to add this member. Please try again.",
      );
    }
  }

  async function handleChangeMemberRole(
    userId: string,
    role: OrganizationRole,
  ) {
    if (!workspace) {
      return;
    }

    setActionLoading(true);
    setActionError("");
    setActionMessage("");

    const result = await changeOrganizationMemberRole(
      workspace.id,
      userId,
      role,
    );

    setActionLoading(false);

    if (result.status >= 200 && result.status < 300) {
      setActionMessage("Member role updated successfully.");
      await loadWorkspace();
    } else {
      setActionError(
        "Unable to update this member. Please try again.",
      );
    }
  }

  async function handleRemoveMember(userId: string) {
    if (!workspace) {
      return;
    }

    setActionLoading(true);
    setActionError("");
    setActionMessage("");

    const result = await removeOrganizationMember(
      workspace.id,
      userId,
    );

    setActionLoading(false);

    if (result.status >= 200 && result.status < 300) {
      setActionMessage("Member removed successfully.");
      await loadWorkspace();
    } else {
      setActionError(
        "Unable to remove this member. Please try again.",
      );
    }
  }

  async function handleLeaveWorkspace() {
    if (!workspace) {
      return;
    }

    if (
      !window.confirm(
        `Leave "${workspace.name}"? You will lose access to its documents.`,
      )
    ) {
      return;
    }

    setActionLoading(true);
    setActionError("");
    setActionMessage("");

    const result = await leaveOrganization(workspace.id);

    setActionLoading(false);

    if (result.status >= 200 && result.status < 300) {
      setActionMessage("You have left this workspace.");
      await loadWorkspace();
    } else {
      setActionError(
        result.detail ??
          "Unable to leave this workspace. Transfer ownership first if you are the last owner.",
      );
    }
  }

  async function handleTransferOwnership(userId: string) {
    if (!workspace) {
      return;
    }

    if (
      !window.confirm(
        "Transfer ownership? You will become an admin of this workspace.",
      )
    ) {
      return;
    }

    setActionLoading(true);
    setActionError("");
    setActionMessage("");

    const result = await transferOrganizationOwnership(
      workspace.id,
      userId,
    );

    setActionLoading(false);

    if (result.status >= 200 && result.status < 300) {
      setActionMessage("Ownership transferred successfully.");
      await loadWorkspace();
    } else {
      setActionError(
        result.detail ?? "Unable to transfer ownership.",
      );
    }
  }

  return (
    <div className="page-content">
      <div className="welcome-row">
        <div>
          <div className="eyebrow">
            <span className="eyebrow-dot" />
            ORGANIZATION
          </div>
          <h1>Settings</h1>
          <p className="page-description">
            Manage your workspace and organization members.
          </p>
        </div>
      </div>

      <section className="panel">
        <div className="panel-header">
          <h2>Workspace</h2>
          <p>Your organization and its current access level.</p>
        </div>

        <div className="px-5 py-4">
          <div className="flex items-center justify-between gap-4">
            <div>
              <div className="text-lg font-semibold">
                {workspace?.name}
              </div>
              <div className="text-sm text-[#778197]">
                {workspace?.slug} · Role:{" "}
                {workspace?.role ?? "unknown"}
              </div>
            </div>
            <div className="flex items-center gap-3">
              <div className="text-sm text-[#778197]">
                {workspaces.length} workspace
                {workspaces.length > 1 ? "s" : ""}
              </div>

              {workspace ? (
                <button
                  type="button"
                  className="text-button"
                  disabled={actionLoading}
                  onClick={() => void handleLeaveWorkspace()}
                >
                  Leave workspace
                </button>
              ) : null}
            </div>
          </div>
        </div>
      </section>

      <section className="panel">
        <div className="panel-header">
          <h2>Members</h2>
          <p>People with access to this workspace.</p>
        </div>

        <div className="px-5 py-4">
          {loading ? (
            <div className="empty-state">Loading members...</div>
          ) : error ? (
            <div className="empty-state">{error}</div>
          ) : membersRestricted ? (
            <div className="empty-state">
              Only workspace owners and admins can view or manage
              members.
            </div>
          ) : members.length === 0 ? (
            <div className="empty-state">
              No members found for this workspace.
            </div>
          ) : (
            <ul className="flex flex-col gap-3">
              {members.map((member) => (
                <li
                  key={member.membership_id}
                  className="flex items-center justify-between gap-4 rounded-lg border border-[#e9ecf2] px-4 py-3"
                >
                  <div>
                    <div className="font-semibold">
                      {member.full_name}
                    </div>
                    <div className="text-sm text-[#778197]">
                      {member.email}
                    </div>
                  </div>

                  <div className="flex items-center gap-3">
                    <select
                      value={member.role}
                      disabled={member.role === "owner" || actionLoading}
                      onChange={(event) =>
                        void handleChangeMemberRole(
                          member.user_id,
                          event.target.value as OrganizationRole,
                        )
                      }
                      className="h-9 rounded-lg border border-[#e9ecf2] bg-white px-2 text-sm"
                    >
                      {memberRoles.map((role) => (
                        <option
                          key={role}
                          value={role}
                        >
                          {role}
                        </option>
                      ))}
                    </select>

                    {workspace?.role === "owner" &&
                    member.role !== "owner" ? (
                      <button
                        type="button"
                        className="text-button"
                        disabled={actionLoading}
                        onClick={() =>
                          void handleTransferOwnership(
                            member.user_id,
                          )
                        }
                      >
                        Make owner
                      </button>
                    ) : null}

                    {member.role !== "owner" ? (
                      <button
                        type="button"
                        className="text-button"
                        disabled={actionLoading}
                        onClick={() =>
                          void handleRemoveMember(member.user_id)
                        }
                      >
                        Remove
                      </button>
                    ) : null}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      </section>

      <section className="panel">
        <div className="panel-header">
          <h2>Add member</h2>
          <p>Invite someone by email to this workspace.</p>
        </div>

        <div className="flex items-center gap-3 px-5 py-4">
          <input
            type="email"
            value={memberEmail}
            onChange={(event) => setMemberEmail(event.target.value)}
            placeholder="teammate@company.com"
            className="h-10 flex-1 rounded-lg border border-[#e9ecf2] bg-white px-3 text-sm outline-none focus:border-[#4169e1]"
          />
          <select
            value={memberRole}
            onChange={(event) =>
              setMemberRole(event.target.value as OrganizationRole)
            }
            className="h-10 rounded-lg border border-[#e9ecf2] bg-white px-3 text-sm"
          >
            {memberRoles
              .filter((role) => role !== "owner")
              .map((role) => (
                <option
                  key={role}
                  value={role}
                >
                  {role}
                </option>
              ))}
          </select>
          <button
            type="button"
            className="primary-button"
            disabled={actionLoading}
            onClick={() => void handleAddMember()}
          >
            Add member
          </button>
        </div>

        {actionMessage ? (
          <p className="px-5 pb-4 text-sm text-[#159b70]">
            {actionMessage}
          </p>
        ) : null}

        {actionError ? (
          <p className="px-5 pb-4 text-sm text-[#dc6262]">
            {actionError}
          </p>
        ) : null}
      </section>

      <section className="panel">
        <div className="panel-header">
          <h2>Sign-in &amp; security</h2>
          <p>
            Link your Google account to sign in with one click. The
            Google address must match your DocuFlow email address.
          </p>
        </div>

        <div className="px-5 py-4">
          <GoogleSignInButton
            mode="link"
            width={280}
            onLinked={() =>
              setActionMessage("Google account linked successfully.")
            }
          />
        </div>
      </section>
    </div>
  );
}
