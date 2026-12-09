"use client";
import { useState } from "react";
import { PageHeader } from "@/components/ui";
import { Notices, PreviewTag } from "@/components/FeatureScreen";
import { VaultKeyPanel } from "@/components/vault/VaultKeyPanel";
import { VaultEntries } from "@/components/vault/VaultEntries";
import { SharedWithMe } from "@/components/vault/SharedWithMe";
import { featureBySlug } from "@/lib/features";
import type { Identity } from "@/lib/vault/crypto";

export default function VaultPage() {
  const [identity, setIdentity] = useState<Identity | null>(null);
  const [tab, setTab] = useState<"mine" | "shared">("mine");
  const f = featureBySlug("vault")!;
  return (
    <>
      <PageHeader title="Idea Vault" subtitle={f.description} actions={<PreviewTag />} />
      <Notices items={[...(f.notices ?? []), "Encrypted on your device: only ciphertext leaves this browser. The encryption has not been independently reviewed yet. If you lose your key and its backup, nobody (including Agora) can recover your entries."]} />
      <VaultKeyPanel identity={identity} onIdentity={setIdentity} />
      {identity && (
        <>
          <div className="tabs" role="tablist" style={{ marginTop: 16 }}>
            <button role="tab" aria-selected={tab === "mine"} onClick={() => setTab("mine")}>My entries</button>
            <button role="tab" aria-selected={tab === "shared"} onClick={() => setTab("shared")}>Shared with me</button>
          </div>
          {tab === "mine" ? <VaultEntries identity={identity} /> : <SharedWithMe identity={identity} />}
        </>
      )}
    </>
  );
}
