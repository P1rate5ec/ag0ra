// Matches services/agora/modules/secondopinion/router.py (POST /secondopinion/escalations).
import { http } from "./http";

export interface EscalateIn {
  question: string;
  context_kind: string;
  context_id?: string;
  group_id?: string;
  max_price_minor?: number;
  deadline_minutes?: number;
  confidential?: boolean;
}
export const secondopinion = {
  escalate: (body: EscalateIn) => http.post<{ id: string; status: string }>("/secondopinion/escalations", body),
  mine: () => http.get<unknown[]>("/secondopinion/escalations/mine"),
};
