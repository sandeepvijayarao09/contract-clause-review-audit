export type Confidence = "high" | "medium" | "low";

export interface ContractSummary {
  id: string;
  title: string;
  chars: number;
  findings: number;
  pending: number;
}

export interface Finding {
  id: number;
  contract_id: string;
  category: string;
  start: number;
  end: number;
  quote: string;
  paragraph: number;
  confidence: Confidence;
  model_confidence: Confidence;
  rationale: string;
  model: string;
  status: "pending" | "accepted" | "rejected";
  reviewer: string | null;
  note: string | null;
}

export interface Contract {
  id: string;
  title: string;
  source: string;
  sha256: string;
  text: string;
  findings: Finding[];
}

export interface Citation {
  paragraph: number;
  start: number;
  end: number;
  quote: string;
}

export interface Answer {
  question: string;
  status: "answered" | "not_supported" | "error";
  answer: string;
  citations: Citation[];
  dropped_citations: number;
}

export interface AuditEvent {
  seq: number;
  ts: string;
  actor: string;
  action: string;
  contract_id: string | null;
  finding_id: number | null;
  payload: Record<string, unknown>;
  prev_hash: string;
  hash: string;
}

async function j<T>(r: Response): Promise<T> {
  if (!r.ok) throw new Error(`${r.status}: ${await r.text()}`);
  return r.json() as Promise<T>;
}

export const api = {
  contracts: () => fetch("/api/contracts").then((r) => j<ContractSummary[]>(r)),
  contract: (id: string) => fetch(`/api/contracts/${id}`).then((r) => j<Contract>(r)),
  decide: (fid: number, decision: string, reviewer: string, note: string) =>
    fetch(`/api/findings/${fid}/decision`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ decision, reviewer, note }),
    }).then((r) => j<Finding>(r)),
  ask: (cid: string, question: string, reviewer: string) =>
    fetch(`/api/contracts/${cid}/ask`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, reviewer }),
    }).then((r) => j<Answer>(r)),
  audit: (cid?: string) =>
    fetch(`/api/audit${cid ? `?contract_id=${cid}` : ""}`).then((r) => j<AuditEvent[]>(r)),
  verify: () =>
    fetch("/api/audit/verify").then((r) => j<{ ok: boolean; events: number; first_bad_seq: number | null }>(r)),
};
