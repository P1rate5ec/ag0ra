"use client";
import Link from "next/link";
import { useState } from "react";
import { byoagent } from "@/lib/api";
import type { Connection, Setup, Usage } from "@/lib/api/byoagent";
import { useApi } from "@/lib/useApi";
import { Async, PageHeader, timeAgo } from "@/components/ui";

type AppKey = "claude" | "chatgpt" | "claude-code" | "ide" | "other";
const APPS: { key: AppKey; label: string }[] = [
  { key: "claude", label: "Claude" },
  { key: "chatgpt", label: "ChatGPT" },
  { key: "claude-code", label: "Claude Code" },
  { key: "ide", label: "Cursor / VS Code" },
  { key: "other", label: "Other AI tools" },
];

/** "Connect your AI": add Agora to the assistant you already use by pasting one link. Free for individuals. */
export default function ConnectAiPage() {
  const setup = useApi(() => byoagent.setup());
  const conns = useApi(() => byoagent.connections());
  const usage = useApi(() => byoagent.usage());
  return (
    <>
      <PageHeader title="Connect your AI"
        subtitle="Use Agora from the AI assistant you already have. Paste one link, approve here, done. Free for individuals." />
      <div className="stack">
        <Async state={setup}>{(s) => <SetupCard setup={s} />}</Async>
        <section className="card stack" aria-labelledby="conn-h">
          <h2 id="conn-h">Connected AI apps</h2>
          <Async state={conns} empty={(d) => d.length === 0}>
            {(list) => <ConnectionList items={list} onChange={conns.reload} />}
          </Async>
        </section>
        <Async state={usage}>{(u) => <UsageCard usage={u} />}</Async>
        <section className="card stack" aria-labelledby="rules-h">
          <h2 id="rules-h">What a connected AI can and cannot do</h2>
          <ul className="small">
            <li>It acts for you and is always labelled as AI. Every call is logged in your audit trail.</li>
            <li>It can search, read and draft. It can never send or accept connect requests, pay, release deal money, vote or sign.
              Anything like that becomes a draft you approve in Agora.</li>
            <li>It sees only the profile fields you chose to share with AI, and other people only by their public profile or pen name.</li>
            <li>Groups decide for themselves: a group set to humans only is never readable by any AI.</li>
            <li>You can disconnect an app at any time below, and it loses access at once.</li>
          </ul>
          <p className="small muted">
            Prefer an assistant inside Agora? Every group can add the free built-in assistant, and you can turn on a personal
            assistant in <Link href="/settings">Settings</Link>.
          </p>
        </section>
      </div>
    </>
  );
}

function CopyField({ id, label, value }: { id: string; label: string; value: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <div className="row">
        <input id={id} type="text" readOnly value={value} style={{ flex: 1, fontFamily: "var(--font-mono, monospace)" }}
          onFocus={(e) => e.currentTarget.select()} />
        <button type="button" className="btn btn-sm" onClick={async () => {
          try { await navigator.clipboard.writeText(value); setCopied(true); setTimeout(() => setCopied(false), 2000); } catch { /* select instead */ }
        }}>{copied ? "Copied" : "Copy"}</button>
      </div>
    </div>
  );
}

function SetupCard({ setup }: { setup: Setup }) {
  const [app, setApp] = useState<AppKey>("claude");
  const url = setup.mcp_url;
  return (
    <section className="card stack" aria-labelledby="setup-h">
      <h2 id="setup-h">Add Agora to your AI</h2>
      <CopyField id="mcp-url" label="Your Agora link for AI apps" value={url} />
      <div className="tabs" role="tablist" aria-label="Choose your AI app">
        {APPS.map((a) => (
          <button key={a.key} type="button" role="tab" id={`tab-${a.key}`} aria-selected={app === a.key} aria-controls="app-steps"
            onClick={() => setApp(a.key)}>{a.label}</button>
        ))}
      </div>
      <div id="app-steps" role="tabpanel" aria-labelledby={`tab-${app}`} className="stack small">
        {app === "claude" && (
          <ol>
            <li>In Claude (web, desktop or mobile), open <strong>Settings</strong>, then <strong>Connectors</strong>.</li>
            <li>Choose <strong>Add custom connector</strong>, name it Agora and paste the link above.</li>
            <li>Select <strong>Connect</strong>. Agora opens and asks what Claude may do. Approve, and you are done.</li>
          </ol>
        )}
        {app === "chatgpt" && (
          <ol>
            <li>On chatgpt.com, open <strong>Plugins</strong>, select the plus button, then <strong>Add custom MCP server</strong>.</li>
            <li>Name it Agora, paste the link above as the server URL and choose OAuth sign-in.</li>
            <li>Create and install it, then sign in. Agora asks what ChatGPT may do. Approve, and you are done.</li>
            <li className="muted">ChatGPT asks you before each action that changes something, such as a draft.</li>
          </ol>
        )}
        {app === "claude-code" && (
          <>
            <p>Run this in your terminal, then type <code>/mcp</code> in Claude Code and choose Agora to sign in:</p>
            <CopyField id="cc-cmd" label="Command" value={`claude mcp add --transport http agora ${url}`} />
          </>
        )}
        {app === "ide" && (
          <>
            <p>Cursor: add this to <code>~/.cursor/mcp.json</code>. VS Code: add it to <code>.vscode/mcp.json</code> under
              <code> servers</code> with <code>&quot;type&quot;: &quot;http&quot;</code>. The editor opens Agora to sign in the first time.</p>
            <CopyField id="ide-json" label="Configuration" value={JSON.stringify({ mcpServers: { agora: { url } } })} />
          </>
        )}
        {app === "other" && (
          <p>
            Any AI tool that supports remote MCP servers with sign-in works with the link above. For tools that only accept a
            fixed key, create an agent and a personal access token in <Link href="/own-agent">Bring your own agent</Link>,
            pick only the permissions it needs, and send it as <code>Authorization: Bearer &lt;token&gt;</code>.
          </p>
        )}
      </div>
      <details className="small">
        <summary>Permissions an AI app asks for</summary>
        <ul>
          {setup.scopes.map((s) => (
            <li key={s.scope}>{s.text}{s.default ? "" : " (off unless you turn it on)"}</li>
          ))}
        </ul>
      </details>
    </section>
  );
}

function ConnectionList({ items, onChange }: { items: Connection[]; onChange: () => void }) {
  const [busy, setBusy] = useState<string | null>(null);
  return (
    <ul className="stack" style={{ listStyle: "none", padding: 0, margin: 0 }}>
      {items.map((c) => (
        <li key={c.agent_id} className="spread">
          <div>
            <strong>{c.app}</strong> <span className="tag tag-ai">AI</span>
            <p className="small muted" style={{ margin: 0 }}>
              Connected {timeAgo(c.connected_at)}
              {c.last_used_at ? `, last used ${timeAgo(c.last_used_at)}` : ", not used yet"} · {c.scopes.length} permissions
            </p>
          </div>
          <button type="button" className="btn btn-sm btn-danger" disabled={busy === c.agent_id}
            onClick={async () => { setBusy(c.agent_id); try { await byoagent.disconnect(c.agent_id); onChange(); } finally { setBusy(null); } }}>
            Disconnect
          </button>
        </li>
      ))}
    </ul>
  );
}

function UsageCard({ usage }: { usage: Usage }) {
  return (
    <section className="card stack" aria-labelledby="usage-h">
      <h2 id="usage-h">Usage</h2>
      <p className="small">
        Plan: <strong>{usage.limits.label}</strong>. Your AI apps made {usage.calls} calls in the last 30 days.
        {usage.metered ? " Business plans are billed by use." : ` Free plan: up to ${usage.limits.owner_per_day.toLocaleString()} calls a day.`}
      </p>
    </section>
  );
}
