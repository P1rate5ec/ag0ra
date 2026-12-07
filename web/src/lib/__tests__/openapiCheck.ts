// Tiny OpenAPI 3.1 / JSON Schema checker for the registry contract test (contract.test.ts). Covers what FastAPI +
// pydantic emit for request bodies: $ref, type, enum/const, required, properties, additionalProperties, items,
// anyOf/oneOf/allOf, string length/pattern, numeric bounds. Unknown keywords are ignored.

export type Schema = Record<string, unknown>;
export interface OpenApi {
  paths: Record<string, Record<string, Operation>>;
  components: { schemas: Record<string, Schema> };
}
export interface Operation {
  parameters?: { name: string; in: string; required?: boolean; schema?: Schema }[];
  requestBody?: { required?: boolean; content: Record<string, { schema: Schema }> };
}

export function resolve(api: OpenApi, s: Schema): Schema {
  let cur = s;
  for (let i = 0; i < 20 && typeof cur.$ref === "string"; i++) {
    const name = (cur.$ref as string).replace("#/components/schemas/", "");
    cur = api.components.schemas[name] ?? {};
  }
  return cur;
}

function typeOf(v: unknown): string {
  if (v === null) return "null";
  if (Array.isArray(v)) return "array";
  if (typeof v === "number") return Number.isInteger(v) ? "integer" : "number";
  return typeof v;
}

function typeMatches(want: string, got: string): boolean {
  return want === got || (want === "number" && got === "integer");
}

/** Returns a list of problems ("" path = root). Empty list means valid. */
export function validate(api: OpenApi, schema: Schema, value: unknown, path = "body"): string[] {
  const s = resolve(api, schema);
  const errs: string[] = [];
  for (const key of ["anyOf", "oneOf"] as const) {
    const alts = s[key] as Schema[] | undefined;
    if (alts) {
      const results = alts.map((a) => validate(api, a, value, path));
      if (!results.some((r) => r.length === 0)) errs.push(`${path}: matches none of ${key} (${results.map((r) => r[0]).join(" | ")})`);
    }
  }
  for (const a of (s.allOf as Schema[] | undefined) ?? []) errs.push(...validate(api, a, value, path));
  if ("const" in s && s.const !== value) errs.push(`${path}: must be ${JSON.stringify(s.const)}, got ${JSON.stringify(value)}`);
  if (Array.isArray(s.enum) && !s.enum.includes(value)) errs.push(`${path}: ${JSON.stringify(value)} not in ${JSON.stringify(s.enum)}`);
  const t = s.type;
  const got = typeOf(value);
  if (typeof t === "string" && !typeMatches(t, got)) return [...errs, `${path}: expected ${t}, got ${got}`];
  if (Array.isArray(t) && !t.some((x) => typeMatches(String(x), got))) return [...errs, `${path}: expected ${t.join("|")}, got ${got}`];
  if (got === "string") {
    const str = value as string;
    if (typeof s.minLength === "number" && str.length < s.minLength) errs.push(`${path}: shorter than ${s.minLength}`);
    if (typeof s.maxLength === "number" && str.length > s.maxLength) errs.push(`${path}: longer than ${s.maxLength}`);
    if (typeof s.pattern === "string" && !new RegExp(s.pattern).test(str)) errs.push(`${path}: does not match ${s.pattern}`);
  }
  if (got === "integer" || got === "number") {
    const n = value as number;
    if (typeof s.minimum === "number" && n < s.minimum) errs.push(`${path}: below ${s.minimum}`);
    if (typeof s.maximum === "number" && n > s.maximum) errs.push(`${path}: above ${s.maximum}`);
    if (typeof s.exclusiveMinimum === "number" && n <= s.exclusiveMinimum) errs.push(`${path}: not above ${s.exclusiveMinimum}`);
    if (typeof s.exclusiveMaximum === "number" && n >= s.exclusiveMaximum) errs.push(`${path}: not below ${s.exclusiveMaximum}`);
  }
  if (got === "array") {
    const arr = value as unknown[];
    if (typeof s.minItems === "number" && arr.length < s.minItems) errs.push(`${path}: fewer than ${s.minItems} items`);
    if (typeof s.maxItems === "number" && arr.length > s.maxItems) errs.push(`${path}: more than ${s.maxItems} items`);
    if (s.items) arr.forEach((v, i) => errs.push(...validate(api, s.items as Schema, v, `${path}[${i}]`)));
  }
  if (got === "object") {
    const obj = value as Record<string, unknown>;
    const props = (s.properties as Record<string, Schema> | undefined) ?? {};
    for (const r of (s.required as string[] | undefined) ?? []) if (!(r in obj)) errs.push(`${path}.${r}: required`);
    for (const [k, v] of Object.entries(obj)) {
      if (props[k]) errs.push(...validate(api, props[k], v, `${path}.${k}`));
      else if (s.additionalProperties === false || (s.properties && s.additionalProperties === undefined && path === "body"))
        errs.push(`${path}.${k}: not a field of this request`);
      else if (s.additionalProperties && typeof s.additionalProperties === "object")
        errs.push(...validate(api, s.additionalProperties as Schema, v, `${path}.${k}`));
    }
    if (typeof s.minProperties === "number" && Object.keys(obj).length < s.minProperties) errs.push(`${path}: fewer than ${s.minProperties} keys`);
  }
  return errs;
}

/** Find the OpenAPI operation for a registry path like `/ledger/groups/{group_id}/x?y=1` (relative to /v1). */
export function findOperation(api: OpenApi, method: string, registryPath: string): { op: Operation; key: string } | null {
  const bare = registryPath.split("?")[0]!;
  const norm = (p: string) => p.replace(/\{[^}]+\}/g, "{}");
  const want = norm(`/v1${bare}`);
  for (const [key, ops] of Object.entries(api.paths)) {
    if (norm(key) !== want) continue;
    const op = ops[method.toLowerCase()];
    if (op) return { op, key };
  }
  return null;
}

/** Query parameter names given in a registry path (`?a=..&b=..`). */
export function queryNames(registryPath: string): string[] {
  const q = registryPath.split("?")[1];
  return q ? q.split("&").map((kv) => kv.split("=")[0]!) : [];
}
