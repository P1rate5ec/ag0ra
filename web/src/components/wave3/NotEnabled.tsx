"use client";
import { notEnabled } from "@/lib/api/wave3";

/** Shows a friendly state for feature-off / 403 / 404 errors, else the raw error. */
export function ApiProblem({ error, what }: { error: string; what: string }) {
  if (notEnabled(error)) return <p className="notice" role="status">{what} is not enabled yet, or you do not have access to it.</p>;
  return <p role="alert" className="alert alert-error">{error}</p>;
}
