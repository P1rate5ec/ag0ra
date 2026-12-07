/**
 * Shamir secret sharing over GF(2^8) with the AES polynomial x^8 + x^4 + x^3 + x + 1 (0x11B), byte-exact with
 * services/agora/modules/vault/recovery_protocol.py. A share is [x, y_0, ..., y_{len-1}] with x = 1..n.
 * Needs an external security review before real use (docs/NEEDS_HUMAN.md).
 */
type Bytes = Uint8Array<ArrayBuffer>;

export function gfMul(a: number, b: number): number {
  let r = 0;
  while (b) {
    if (b & 1) r ^= a;
    a = a & 0x80 ? ((a << 1) ^ 0x11b) & 0xff : (a << 1) & 0xff;
    b >>= 1;
  }
  return r;
}

export function gfInv(a: number): number {
  if (a === 0) throw new Error("0 has no inverse");
  let r = 1;
  for (let i = 0; i < 254; i++) r = gfMul(r, a); // a^254 = a^-1
  return r;
}

const defaultRand = (n: number): Bytes => globalThis.crypto.getRandomValues(new Uint8Array(n));

/** Split `secret` into n shares; any t of them recover it. `rand` is injectable for test vectors only. */
export function split(secret: Uint8Array, n: number, t: number, rand: (n: number) => Uint8Array = defaultRand): Bytes[] {
  if (!(Number.isInteger(n) && Number.isInteger(t) && 2 <= t && t <= n && n <= 255)) throw new Error("Need 2 <= t <= n <= 255");
  const coeffs = Array.from(secret, (s) => {
    const c = new Uint8Array(t);
    c[0] = s;
    c.set(rand(t - 1).subarray(0, t - 1), 1);
    return c;
  });
  const shares: Bytes[] = [];
  for (let x = 1; x <= n; x++) {
    const share = new Uint8Array(secret.length + 1);
    share[0] = x;
    coeffs.forEach((c, i) => {
      let acc = 0;
      for (let k = c.length - 1; k >= 0; k--) acc = gfMul(acc, x) ^ c[k]!; // Horner
      share[i + 1] = acc;
    });
    shares.push(share);
  }
  for (const c of coeffs) c.fill(0);
  return shares;
}

/** Recover the secret from t or more shares (fewer gives a wrong value, not an error: check it afterwards). */
export function combine(shares: Uint8Array[]): Bytes {
  if (shares.length < 2) throw new Error("Need at least two shares");
  const xs = shares.map((s) => s[0]!);
  const len = shares[0]!.length;
  if (new Set(xs).size !== xs.length || xs.includes(0) || shares.some((s) => s.length !== len)) {
    throw new Error("Shares must have distinct non-zero x and equal length");
  }
  // Lagrange basis at 0: l_j = prod_{m != j} x_m / (x_m - x_j); subtraction is XOR in GF(2^8).
  const basis = xs.map((xj, j) => {
    let num = 1;
    let den = 1;
    xs.forEach((xm, m) => {
      if (m !== j) {
        num = gfMul(num, xm);
        den = gfMul(den, xm ^ xj);
      }
    });
    return gfMul(num, gfInv(den));
  });
  const out = new Uint8Array(len - 1);
  for (let i = 1; i < len; i++) {
    let acc = 0;
    shares.forEach((s, j) => { acc ^= gfMul(s[i]!, basis[j]!); });
    out[i - 1] = acc;
  }
  return out;
}

/** Suggested threshold: 2 of 3, 3 of 4, 3 of 5. */
export function defaultThreshold(n: number): number {
  return Math.floor(n / 2) + 1;
}
