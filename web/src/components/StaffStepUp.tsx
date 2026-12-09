"use client";
import { startFreshSignIn, STAFF_STEP_UP_TEXT } from "@/lib/auth/stepUp";

/** Shown on a staff page when the API withheld the staff role: the sign-in has no recent second factor (N10). */
export function StaffStepUp() {
  return (
    <div role="alert" className="alert spread">
      <span>{STAFF_STEP_UP_TEXT}</span>
      <button type="button" className="btn btn-sm btn-primary" onClick={() => void startFreshSignIn()}>Sign in again</button>
    </div>
  );
}
