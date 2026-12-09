/** Mock of the Chats API (services/agora/modules/chat/router.py). Read markers live in this module's state, so
 * unread counts stay cleared across screens until resetChat() (a page reload resets the whole mock). */
import type { ChatConversation, ChatOverview } from "../chat";

type Res = { hit: false } | { hit: true; out: unknown; status?: number; error?: string };
const ok = (out: unknown): Res => ({ hit: true, out });
const err = (status: number, error: string): Res => ({ hit: true, out: null, status, error });
const ago = (min: number) => new Date(Date.now() - min * 60_000).toISOString();

function conv(c: Partial<ChatConversation> & Pick<ChatConversation, "conversation_id" | "kind" | "title" | "narrow">): ChatConversation {
  return { group_id: null, user_ids: [], membership: "member", available: true, last_message: null, unread: 0,
    unread_capped: false, url: null, latest_narrow: null, latest_url: null, ...c };
}

const fresh = () => ({
  read: {} as Record<string, string>,
  accountStatus: "ready" as ChatOverview["account"]["status"],
  conversations: [
    conv({ conversation_id: "dm:12,31,99", kind: "dm", title: "Lin Haoran", user_ids: ["u_lin"], unread: 2,
      narrow: "#narrow/dm/12,99-group", latest_narrow: "#narrow/dm/12,99-group/near/905",
      last_message: { id: "905", at: ago(12), topic: null, sender_name: "Lin Haoran", sender_is_me: false,
        preview: "Shared the IMEX notebook, the stiff terms converge now", hidden: null } }),
    conv({ conversation_id: "31", kind: "group", title: "Bayesian Methods Reading Group", group_id: "g_bayes", unread: 1,
      narrow: "#narrow/channel/31-bayesian-methods-ab12cd34", latest_narrow: "#narrow/channel/31-bayesian-methods-ab12cd34/topic/week.205/near/880",
      last_message: { id: "880", at: ago(60), topic: "week 5", sender_name: "Sofia Reyes", sender_is_me: false,
        preview: "Chapter 5 notes are up; who wants to lead Thursday?", hidden: null } }),
  ] as ChatConversation[],
});
let st = fresh();
export function resetChat(): void {
  st = fresh();
}

function view(c: ChatConversation): ChatConversation {
  const read = st.read[c.conversation_id];
  return read && c.last_message && read >= c.last_message.id ? { ...c, unread: 0, unread_capped: false } : c;
}
function overview(): ChatOverview {
  const conversations = st.conversations.map(view);
  return { account: { status: st.accountStatus, attempts: 1, last_attempt_at: null, can_retry: st.accountStatus !== "ready" },
    engine: st.accountStatus === "ready" ? "ok" : "no_account", unread_source: "agora", chat_url: null,
    total_unread: conversations.reduce((n, c) => n + c.unread, 0), conversations };
}

export function chatMock(method: string, path: string, body: unknown, _me: string, query: Record<string, unknown>): Res {
  void _me;
  if (!path.startsWith("/chat/")) return { hit: false };
  const b = (body ?? {}) as Record<string, string>;
  if (method === "GET" && path === "/chat/conversations") return ok(overview());
  if (method === "GET" && path === "/chat/conversation") {
    const c = overview().conversations.find((x) => x.conversation_id === query.id);
    return c ? ok({ ...overview(), conversations: [c], conversation: c }) : err(404, "conversation not found");
  }
  if (method === "GET" && path === "/chat/unread") {
    const o = overview();
    return ok({ total: o.total_unread, conversations: o.conversations.filter((c) => c.unread).length, engine: o.engine });
  }
  if (method === "POST" && path === "/chat/conversations/read") {
    if (!st.conversations.some((c) => c.conversation_id === b.conversation_id)) return err(403, "not a conversation you are in");
    st.read[b.conversation_id!] = b.message_id!;
    return ok({ conversation_id: b.conversation_id, message_id: b.message_id });
  }
  if (method === "POST" && path === "/chat/read-all") {
    let marked = 0;
    for (const c of st.conversations) if (c.last_message && view(c).unread) { st.read[c.conversation_id] = c.last_message.id; marked++; }
    return ok({ marked });
  }
  if (method === "GET" && path === "/chat/status") {
    return ok({ account: overview().account, groups: [{ group_id: "g_bayes", title: "Bayesian Methods Reading Group", membership: "member" }] });
  }
  if (method === "POST" && path === "/chat/status/retry") {
    const queued = st.accountStatus !== "ready";
    st.accountStatus = "ready";
    return ok({ account: { queued, retry_after: 0 }, channels_requeued: 0 });
  }
  return { hit: false };
}

/** Tests: put the mock chat account in a provisioning state. */
export function setMockChatAccount(status: ChatOverview["account"]["status"]): void {
  st.accountStatus = status;
}
