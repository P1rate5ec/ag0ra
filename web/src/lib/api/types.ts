/** Shared API types. */
export type Visibility = "public" | "followers" | "matches" | "private";
export const VISIBILITY_LEVELS: { value: Visibility; label: string }[] = [
  { value: "public", label: "Public" },
  { value: "followers", label: "Followers" },
  { value: "matches", label: "Matches only" },
  { value: "private", label: "Just me" },
];

export interface UserRef {
  user_id: string;
  display_name: string;
  headline?: string;
  avatar_url?: string | null;
  is_agent?: boolean;
}
