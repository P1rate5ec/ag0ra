"use client";
import { useState } from "react";
import { useAuth } from "@/lib/auth/AuthProvider";
import { account } from "@/lib/api";
import { securemsg } from "@/lib/api/securemsg";
import type { SecureDevice } from "@/lib/securemsg/client";
import { useApi } from "@/lib/useApi";
import { Async, PageHeader } from "@/components/ui";
import { Notices, PreviewTag } from "@/components/FeatureScreen";
import { DeviceSetup } from "@/components/securemsg/DeviceSetup";
import { SecureInbox } from "@/components/securemsg/SecureInbox";

const NOTICES = [
  "Encrypted on your device: messages are encrypted in this browser and only your recipients' devices can open them. Agora stores ciphertext until it is picked up, then deletes it.",
  "Agora can still see who messages whom and when, and roughly how long a message is. Prototype: not yet reviewed by outside cryptographers.",
];

export default function SecureMessagesPage() {
  const { session, ready } = useAuth();
  // The Agora user id (what the server puts in sender_user_id), not the sign-in subject, which can differ with OIDC.
  const me = useApi(() => (session ? account.me() : Promise.resolve(null)), [session?.userId]);
  const userId = me.data?.user_id ?? "";
  const config = useApi(() => securemsg.config(), []);
  const [device, setDevice] = useState<SecureDevice | null>(null);
  return (
    <>
      <PageHeader title="Secure messages" subtitle="Private one-to-one and small-group messages that Agora cannot read." actions={<PreviewTag />} />
      <Notices items={NOTICES} />
      {!ready || (session && me.loading) ? <p className="muted">Loading…</p> : !userId ? <p className="muted">Sign in to use secure messages.</p> : (
        <Async state={config}>
          {(cfg) => device
            ? <SecureInbox device={device} onLock={() => setDevice(null)} />
            : <DeviceSetup userId={userId} config={cfg} store={window.localStorage} onReady={setDevice} />}
        </Async>
      )}
    </>
  );
}
