"use client";
import { useParams } from "next/navigation";
import { OrgDetail } from "@/components/business/OrgDetail";

export default function OrgPage() {
  const { slug } = useParams<{ slug: string }>();
  return <OrgDetail slug={slug} />;
}
