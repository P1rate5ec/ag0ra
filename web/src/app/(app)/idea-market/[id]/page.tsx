"use client";
import { useParams } from "next/navigation";
import { IdeaDetail } from "@/components/wave3/IdeaMarket";

export default function IdeaDetailPage() {
  const { id } = useParams<{ id: string }>();
  return <IdeaDetail id={id} />;
}
