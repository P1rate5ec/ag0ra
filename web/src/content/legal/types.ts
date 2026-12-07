import type { Block } from "../help/types";

export const DRAFT_NOTICE = "Draft for legal review. Not yet in force.";
export const COMPANY = "Agora [TBD by lawyer: legal company name], a Canadian corporation incorporated in Ontario [TBD by lawyer: confirm province]";

export interface LegalSection { id: string; heading: string; body: Block[] }
export interface LegalDoc { slug: "terms" | "privacy" | "rules"; title: string; updated: string; intro: Block[]; sections: LegalSection[] }
