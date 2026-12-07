"use client";
import { useParams } from "next/navigation";
import { MeetRedirect } from "./MeetRedirect";

/** `/meet/<kind>/<ref>`: the token-free call link; see MeetRedirect. */
const replace = (url: string) => window.location.replace(url);

export default function MeetPage() {
  const { kind, ref } = useParams<{ kind: string; ref: string }>();
  return <MeetRedirect kind={kind} callRef={ref} go={replace} />;
}
