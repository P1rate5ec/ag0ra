/** ORCID iD format and ISO 7064 mod 11-2 check digit (the server checks again; this only gives quick feedback). */
export function normalizeOrcid(raw: string): string | null {
  const m = /^(?:https?:\/\/orcid\.org\/)?(\d{4})-?(\d{4})-?(\d{4})-?(\d{3}[\dXx])$/.exec(raw.trim());
  if (!m) return null;
  const digits = m.slice(1).join("").toUpperCase();
  let total = 0;
  for (const ch of digits.slice(0, 15)) total = (total + Number(ch)) * 2;
  const result = (12 - (total % 11)) % 11;
  if ((result === 10 ? "X" : String(result)) !== digits[15]) return null;
  return `${digits.slice(0, 4)}-${digits.slice(4, 8)}-${digits.slice(8, 12)}-${digits.slice(12)}`;
}

/** An OpenAlex author id typed or pasted (A123… or the openalex.org URL), else null. */
export function normalizeAuthorId(raw: string): string | null {
  const m = /^(?:https?:\/\/openalex\.org\/)?(A\d{3,15})$/.exec(raw.trim());
  return m ? m[1]! : null;
}
