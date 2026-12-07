import Link from "next/link";

export default function NotFound() {
  return (
    <main className="centered">
      <div className="card narrow stack">
        <h1>Page not found</h1>
        <p className="muted">This page does not exist, or you do not have access to it.</p>
        <Link className="btn btn-primary" href="/home">Back to Agora</Link>
      </div>
    </main>
  );
}
