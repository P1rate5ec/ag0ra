/**
 * OpenPGP option for Agora secure messages (mode "openpgp"). The server stores only ASCII-armoured PUBLIC keys
 * and armoured PGP MESSAGE blocks. Members can bring a key from GnuPG, Sequoia, Proton or Thunderbird, or make one here.
 *
 * Defaults: RFC 9580 v6 keys on Curve25519 (Ed25519 + X25519), AEAD (OCB) packets, every message signed then encrypted.
 * Post-quantum OpenPGP (draft-ietf-openpgp-pqc, ML-KEM-768+X25519 / ML-DSA-65+Ed25519) is NOT offered yet:
 * openpgp.js 6.3.3 lists the algorithm ids but cannot generate those keys. Use the agora-e2e/v1 suite for quantum safety.
 */
import * as openpgp from "openpgp";

export const MODE = "openpgp";

const config = { v6Keys: true, aeadProtect: true, preferredAEADAlgorithm: openpgp.enums.aead.ocb };

export async function generateKey(name: string, passphrase: string): Promise<{ publicKey: string; privateKey: string }> {
  if (passphrase.length < 12) throw new Error("use a passphrase of at least 12 characters");
  // No e-mail address in the user id: a pen name only, so the public key does not reveal who you are.
  const { publicKey, privateKey } = await openpgp.generateKey({ type: "curve25519", userIDs: [{ name }], passphrase, format: "armored", config });
  return { publicKey, privateKey };
}

async function unlock(armoredPrivate: string, passphrase: string): Promise<openpgp.PrivateKey> {
  const key = await openpgp.readPrivateKey({ armoredKey: armoredPrivate });
  return key.isDecrypted() ? key : openpgp.decryptKey({ privateKey: key, passphrase });
}

/** Sign with my key and encrypt to every recipient key (include my own public key to read my sent copy). */
export async function encryptTo(text: string, recipientPublicKeys: string[], myPrivate: string, passphrase: string): Promise<string> {
  const encryptionKeys = await Promise.all(recipientPublicKeys.map((k) => openpgp.readKey({ armoredKey: k })));
  const signingKeys = await unlock(myPrivate, passphrase);
  const message = await openpgp.createMessage({ text });
  return (await openpgp.encrypt({ message, encryptionKeys, signingKeys, format: "armored", config })) as string;
}

/** Decrypt and REQUIRE a valid signature from the sender's known key; otherwise throw and show nothing. */
export async function decryptFrom(armored: string, senderPublicKey: string, myPrivate: string, passphrase: string): Promise<string> {
  const message = await openpgp.readMessage({ armoredMessage: armored });
  const verificationKeys = await openpgp.readKey({ armoredKey: senderPublicKey });
  const decryptionKeys = await unlock(myPrivate, passphrase);
  const { data } = await openpgp.decrypt({ message, verificationKeys, decryptionKeys, expectSigned: true, config });
  return data as string;
}

export async function fingerprintOf(armoredPublic: string): Promise<string> {
  return (await openpgp.readKey({ armoredKey: armoredPublic })).getFingerprint().toUpperCase();
}
