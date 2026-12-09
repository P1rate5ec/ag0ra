// GET /v1/features (services/agora/core/release_routes.py): the modules this caller may use, with their release
// channel. Navigation is built from it; the server enforces the same rule (a module not listed answers 404).
import { request } from "./http";

export type Channel = "core" | "ga" | "beta" | "alpha" | "labs";
export interface FeatureSet {
  modules: Record<string, Channel>;
  staff: boolean;
}

export const featuresApi = {
  get: () => request<FeatureSet>("GET", "/features"),
};
