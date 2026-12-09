import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, Answer, AuditEvent, Contract, ContractSummary, Finding } from "./api";

type Span = { start: number; end: number; ids: number[]; cite: boolean };

/** Split the contract text into segments, each tagged with the findings / citations covering it. */
function segments(text: string, findings: Finding[], cites: { start: number; end: number }[]): Span[] {
  const cuts = new Set<number>([0, text.length]);
  for (const f of findings) { cuts.add(f.start); cuts.add(f.end); }
  for (const c of cites) { cuts.add(c.start); cuts.add(c.end); }
  const pts = [...cuts].sort((a, b) => a - b);
  const out: Span[] = [];
  for (let i = 0; i < pts.length - 1; i++) {
    const [s, e] = [pts[i], pts[i + 1]];
    out.push({
      start: s,
      end: e,
      ids: findings.filter((f) => f.start <= s && e <= f.end).map((f) => f.id),
      cite: cites.some((c) => c.start <= s && e <= c.end),
    });
  }
  return out;
}

const CONF_HELP: Record<string, string> = {
  high: "model was confident and the quote verified inside the paragraph it cited",
  medium: "model hedged, or the quote verified but in a different paragraph than cited",
  low: "borderline per the model; read the clause yourself",
};

export default function App() {
  const [list, setList] = useState<ContractSummary[]>([]);
  const [cid, setCid] = useState<string | null>(null);
  const [doc, setDoc] = useState<Contract | null>(null);
  const [active, setActive] = useState<number | null>(null);
  const [reviewer, setReviewer] = useState(() => localStorage.getItem("reviewer") || "reviewer-1");
  const [tab, setTab] = useState<"findings" | "ask" | "audit">("findings");
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [asking, setAsking] = useState(false);
  const [audit, setAudit] = useState<AuditEvent[]>([]);
  const [chain, setChain] = useState<{ ok: boolean; events: number } | null>(null);
  const [filter, setFilter] = useState<string>("all");
  const textRef = useRef<HTMLDivElement>(null);

  const refreshSide = useCallback(() => {
    api.contracts().then(setList);
    api.verify().then(setChain);
  }, []);

  useEffect(() => { refreshSide(); }, [refreshSide]);
  useEffect(() => { localStorage.setItem("reviewer", reviewer); }, [reviewer]);
  useEffect(() => {
    if (!cid && list.length) setCid(new URLSearchParams(location.search).get("c") || list[0].id);
  }, [list, cid]);
  useEffect(() => {
    if (!cid) return;
    setAnswer(null); setActive(null);
    api.contract(cid).then(setDoc);
    api.audit(cid).then(setAudit);
  }, [cid]);

  const findings = useMemo(
    () => (doc?.findings ?? []).filter((f) => filter === "all" || f.status === filter || f.confidence === filter),
    [doc, filter],
  );
  const segs = useMemo(
    () => (doc ? segments(doc.text, doc.findings, answer?.citations ?? []) : []),
    [doc, answer],
  );

  function jump(start: number) {
    const el = textRef.current?.querySelector(`[data-s="${start}"]`);
    el?.scrollIntoView({ behavior: "smooth", block: "center" });
  }

  async function decide(f: Finding, decision: string) {
    const note = decision === "rejected" ? prompt("Why reject? (goes into the audit log)") ?? "" : "";
    const upd = await api.decide(f.id, decision, reviewer, note);
    setDoc((d) => d && { ...d, findings: d.findings.map((x) => (x.id === upd.id ? upd : x)) });
    api.audit(cid!).then(setAudit);
    refreshSide();
  }

  async function ask() {
    if (!cid || question.trim().length < 3) return;
    setAsking(true);
    try {
      const a = await api.ask(cid, question, reviewer);
      setAnswer(a);
      if (a.citations[0]) setTimeout(() => jump(a.citations[0].start), 50);
      api.audit(cid).then(setAudit);
    } catch (e) {
      setAnswer({ question, status: "error", answer: String(e), citations: [], dropped_citations: 0 });
    } finally {
      setAsking(false);
    }
  }

  const counts = (doc?.findings ?? []).reduce(
    (m, f) => ({ ...m, [f.status]: (m[f.status] ?? 0) + 1 }),
    {} as Record<string, number>,
  );

  return (
    <div className="app">
      <header>
        <h1>Contract Clause Review</h1>
        <span className={`chain ${chain?.ok ? "ok" : "bad"}`} title="sha256 hash chain over every audit event">
          audit chain {chain ? (chain.ok ? "verified" : "BROKEN") : "…"} · {chain?.events ?? 0} events
        </span>
        <label className="reviewer">
          reviewer <input value={reviewer} onChange={(e) => setReviewer(e.target.value)} />
        </label>
        <a className="btn" href={`/api/export/findings.csv?reviewer=${reviewer}`}>Export findings CSV</a>
        <a className="btn" href={`/api/export/audit.jsonl?reviewer=${reviewer}`}>Export audit log</a>
      </header>
      <main>
        <nav>
          {list.map((c) => (
            <button key={c.id} className={c.id === cid ? "sel" : ""} onClick={() => setCid(c.id)} title={c.title}>
              <b>{c.id}</b> {c.title.split("_").slice(-1)[0]}
              <small>{c.findings} findings{c.pending ? ` · ${c.pending} to review` : " · reviewed"}</small>
            </button>
          ))}
        </nav>
        <section className="doc" ref={textRef}>
          {doc && (
            <>
              <div className="doc-head">
                <h2>{doc.title}</h2>
                <small>source: {doc.source} · sha256 {doc.sha256.slice(0, 12)}…</small>
              </div>
              <pre>
                {segs.map((s) =>
                  s.ids.length || s.cite ? (
                    <mark
                      key={s.start}
                      data-s={s.start}
                      className={`${s.ids.includes(active ?? -1) ? "active" : ""} ${s.cite ? "cite" : ""}`}
                      onClick={() => s.ids[0] && setActive(s.ids[0])}
                    >
                      {doc.text.slice(s.start, s.end)}
                    </mark>
                  ) : (
                    <span key={s.start} data-s={s.start}>{doc.text.slice(s.start, s.end)}</span>
                  ),
                )}
              </pre>
            </>
          )}
        </section>
        <aside>
          <div className="tabs">
            {(["findings", "ask", "audit"] as const).map((t) => (
              <button key={t} className={tab === t ? "sel" : ""} onClick={() => setTab(t)}>{t}</button>
            ))}
          </div>
          {tab === "findings" && (
            <>
              <div className="summary">
                {doc?.findings.length ?? 0} findings · {counts.accepted ?? 0} accepted · {counts.rejected ?? 0}{" "}
                rejected · {counts.pending ?? 0} pending
                <select value={filter} onChange={(e) => setFilter(e.target.value)}>
                  {["all", "pending", "accepted", "rejected", "high", "medium", "low"].map((o) => (
                    <option key={o}>{o}</option>
                  ))}
                </select>
              </div>
              {findings.map((f) => (
                <div
                  key={f.id}
                  className={`finding ${f.status} ${active === f.id ? "active" : ""}`}
                  onClick={() => { setActive(f.id); jump(f.start); }}
                >
                  <div className="row">
                    <b>{f.category}</b>
                    <span className={`conf ${f.confidence}`} title={CONF_HELP[f.confidence]}>{f.confidence}</span>
                  </div>
                  <blockquote>“{f.quote.length > 260 ? f.quote.slice(0, 260) + "…" : f.quote}”</blockquote>
                  <small>
                    ¶{f.paragraph} · chars {f.start}–{f.end} · {f.model}
                    {f.rationale ? ` · ${f.rationale}` : ""}
                  </small>
                  <div className="row actions">
                    <span className={`status ${f.status}`}>
                      {f.status}{f.reviewer ? ` by ${f.reviewer}` : ""}{f.note ? `: ${f.note}` : ""}
                    </span>
                    <button onClick={(e) => { e.stopPropagation(); decide(f, "accepted"); }}>Accept</button>
                    <button onClick={(e) => { e.stopPropagation(); decide(f, "rejected"); }}>Reject</button>
                  </div>
                </div>
              ))}
            </>
          )}
          {tab === "ask" && (
            <div className="ask">
              <textarea
                placeholder="Ask about this contract, e.g. Can either party terminate without cause?"
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
              />
              <button onClick={ask} disabled={asking}>{asking ? "Asking…" : "Ask"}</button>
              {answer && (
                <div className={`answer ${answer.status}`}>
                  <b>{answer.status === "answered" ? "Answer" : answer.status === "error" ? "Error" : "Not supported"}</b>
                  <p>{answer.answer}</p>
                  {answer.citations.map((c, i) => (
                    <blockquote key={i} onClick={() => jump(c.start)}>¶{c.paragraph}: “{c.quote}”</blockquote>
                  ))}
                  {answer.dropped_citations > 0 && (
                    <small>{answer.dropped_citations} citation(s) removed: not found verbatim in the contract</small>
                  )}
                </div>
              )}
            </div>
          )}
          {tab === "audit" && (
            <div className="audit">
              {[...audit].reverse().map((e) => (
                <div key={e.seq} className="event">
                  <div className="row"><b>#{e.seq} {e.action}</b><small>{e.ts.replace("T", " ").slice(0, 19)}</small></div>
                  <small>
                    {e.actor}{e.finding_id ? ` · finding ${e.finding_id}` : ""} · {JSON.stringify(e.payload).slice(0, 140)}
                  </small>
                  <code>{e.prev_hash.slice(0, 10)} → {e.hash.slice(0, 10)}</code>
                </div>
              ))}
            </div>
          )}
        </aside>
      </main>
    </div>
  );
}
