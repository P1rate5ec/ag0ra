import { describe, expect, it } from "vitest";
import { fingerprint, formatFingerprint, safetyNumber } from "../fingerprint";

// Vectors from the Python reference (services/agora/modules/vault/keys.py).
const A = "3p8bXbLCQqQfE5zBQnqWJdB3KqC8Z3d8Fh3n5r0uVnE=";
const B = "hSDwCYkwp1R0i33ctD73Wg2/Og0mOBr066SpjqqbTmo=";

describe("vault fingerprints", () => {
  it("matches the Python fingerprint", () => {
    expect(fingerprint(A)).toBe("2d915ae6bf4974da83dfcd53734f48dc9a573508a14776d490f6adddf6bd325c");
    expect(fingerprint(B)).toBe("67e1fefb7971358fe2060c299cd3a3d6e49f5cf36a796e7152a780c51d6e5f8e");
    expect(formatFingerprint("2d915ae6bf4974da", 2)).toBe("2d91 5ae6");
  });
  it("gives both people the same safety number", () => {
    const want = "02709 41520 17184 63994 33118 49953 42558 29602 29818 91667 30289 74096";
    expect(safetyNumber(A, B)).toBe(want);
    expect(safetyNumber(B, A)).toBe(want);
  });
});
