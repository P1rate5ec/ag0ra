"use client";
import { useEffect, useState } from "react";
import { Glyph } from "@/components/Glyph";
import { useAuth } from "@/lib/auth/AuthProvider";
import { vaultBackup, type StoredBackup } from "@/lib/api/vaultbackup";
import { loadTempIdentity } from "@/lib/crypto/recovery";
import { IncomingRecovery } from "./IncomingRecovery";
import { RecoveryKeySetup } from "./RecoveryKeySetup";
import { RecoveryRestore } from "./RecoveryRestore";
import { TrustedContacts } from "./TrustedContacts";

/**
 * Settings > Vault recovery (card id "vault-recovery"). Recovery key backup, trusted contacts, restore on a new
 * device, and requests from people who chose you. All key material stays on the device; Agora stores ciphertext only.
 * `iterations` lowers the passphrase KDF cost in tests only.
 */
export function VaultRecoverySection({ iterations }: { iterations?: number } = {}) {
  const { session } = useAuth();
  const userId = session?.userId ?? "anon";
  const [backup, setBackup] = useState<StoredBackup | null | undefined>(undefined);
  const [freshKey, setFreshKey] = useState<Uint8Array | null>(null);
  const [foreignRequest, setForeignRequest] = useState(false);

  useEffect(() => {
    let live = true;
    vaultBackup.getBackup()
      .then((b) => { if (live) setBackup(b); })
      .catch(() => { if (live) setBackup(null); });
    Promise.all([vaultBackup.myRequest(), loadTempIdentity(userId)])
      .then(([r, t]) => { if (live) setForeignRequest(r?.status === "open" && r.temp_public_key !== t?.publicKeyB64); })
      .catch(() => undefined);
    return () => { live = false; };
  }, [userId]);

  return (
    <section id="vault-recovery" className="card stack" aria-labelledby="vault-recovery-h">
      <h2 id="vault-recovery-h" className="gh"><Glyph k="key" />Vault recovery</h2>
      <p className="small muted">Your vault is encrypted on your device (not independently reviewed yet): Agora stores only ciphertext and cannot reset your key for you. Set up a way back in
        before you need it, in case you lose this device.</p>
      {foreignRequest && (
        <p role="alert" className="alert alert-error">A vault recovery request for your account is open. If you did not start it,
          cancel it under &quot;Lost your device?&quot; below and change your sign-in details.</p>
      )}
      {backup === undefined ? <p className="small muted" aria-busy="true">Loading…</p> : (
        <>
          <h3>Recovery key</h3>
          <RecoveryKeySetup userId={userId} backup={backup}
            onChange={(b, key) => { setBackup(b); setFreshKey(key ?? null); }} />
          <h3>Trusted contacts (optional)</h3>
          <TrustedContacts backup={backup} recoveryKey={freshKey} userId={userId} />
          <h3>Lost your device?</h3>
          <RecoveryRestore userId={userId} iterations={iterations} />
        </>
      )}
      <IncomingRecovery userId={userId} />
    </section>
  );
}
