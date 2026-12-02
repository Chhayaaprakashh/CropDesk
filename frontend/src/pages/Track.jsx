import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { getMyReports } from "../myReports";

const ID_RE = /^case_[0-9a-f]{12}$/;

export default function Track() {
  const nav = useNavigate();
  const [id, setId] = useState("");
  const [err, setErr] = useState("");
  const mine = getMyReports();

  function go(e) {
    e.preventDefault();
    const v = id.trim().toLowerCase();
    if (!ID_RE.test(v)) return setErr("A reference looks like case_ followed by 12 letters or digits, for example case_0123456789ab.");
    nav(`/advisory/${v}`);
  }

  return (
    <div className="stack">
      <form className="card" onSubmit={go}>
        <h1>Check your report</h1>
        <p className="muted">Enter the reference you were given when you sent your report.</p>
        <label>Reference<input value={id} onChange={(e) => setId(e.target.value)} placeholder="case_0123456789ab" autoComplete="off" /></label>
        {err && <p className="error">{err}</p>}
        <button>Check status</button>
      </form>
      {mine.length > 0 && (
        <div className="card">
          <h2>Reports sent from this device</h2>
          <ul className="list">
            {mine.map((m) => (
              <li key={m.id}>
                <Link to={`/advisory/${m.id}`}>{m.id}</Link>
                <span className="muted">{new Date(m.at).toLocaleString()}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
