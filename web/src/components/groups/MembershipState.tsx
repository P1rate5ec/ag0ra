"use client";
// Clear membership states (Kimi plan Phase 2 item 5): invited, pending approval, member, removed, banned.
import Link from "next/link";
import { groups, type MembershipState } from "@/lib/api/groups";
import { useApi } from "@/lib/useApi";

export const STATE_LABELS: Record<MembershipState, string> = {
  member: "Member",
  invited: "Invited",
  pending: "Request pending",
  removed: "Removed",
  banned: "Banned",
  none: "Not a member",
};

/** One sentence that says what the state means and what the person can do next. */
export const STATE_HELP: Record<MembershipState, string> = {
  member: "You are in this group.",
  invited: "You have an invitation to this group. Accept or decline it under Invitations.",
  pending: "You asked to join. A group admin will answer.",
  removed: "An admin removed you from this group. Only an admin can invite you back.",
  banned: "You cannot join this group.",
  none: "You are not in this group yet.",
};

/** A small text tag (never colour alone: the label says the state). */
export function MembershipBadge({ state }: { state: MembershipState }) {
  if (state === "none") return null;
  return <span className={`tag tag-state tag-state-${state}`} data-state={state}>{STATE_LABELS[state]}</span>;
}

/** The person's groups that are not plain memberships: invited, pending, removed, banned. Renders nothing when there
 * are none, so the chats page stays quiet for most people. */
export function MyMembershipStates() {
  const st = useApi(() => groups.myMemberships(), []);
  if (st.error) {
    return (
      <div className="row" style={{ marginBottom: 16 }}>
        <p role="alert" className="alert alert-error flush">Could not load your group requests: {st.error}</p>
        <button type="button" className="btn btn-sm" onClick={st.reload}>Try again</button>
      </div>
    );
  }
  const rows = (st.data ?? []).filter((r) => r.state !== "member" && r.state !== "invited" && r.state !== "none");
  if (!rows.length) return null;
  return (
    <section className="card stack" aria-labelledby="mystates-h" style={{ marginBottom: 16 }}>
      <h2 id="mystates-h">Your requests and past groups</h2>
      <ul className="stack" style={{ listStyle: "none", padding: 0, margin: 0 }}>
        {rows.map((r) => (
          <li key={r.group_id} className="spread">
            <span>
              {r.state === "pending"
                ? <Link href={`/join/${encodeURIComponent(r.group_id)}`}>{r.group_name}</Link>
                : <strong>{r.group_name}</strong>}
              <span className="small muted"> {STATE_HELP[r.state]}</span>
            </span>
            <MembershipBadge state={r.state} />
          </li>
        ))}
      </ul>
    </section>
  );
}
