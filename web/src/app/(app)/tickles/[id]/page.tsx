"use client";
import { useParams } from "next/navigation";
import { TickleDetail } from "@/components/wave3/Tickles";

export default function TickleDetailPage() {
  const { id } = useParams<{ id: string }>();
  return <TickleDetail id={id} />;
}
