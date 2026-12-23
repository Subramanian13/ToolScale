import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "./styles.css";

type Tool = {
  id: string; service: string; title: string; method: string; path: string;
  executable: boolean; mock_supported: boolean; synthetic: boolean; origin: string;
};
type Run = {
  run_id: string; trace_id: string; status: string;
  outcome: { message: string; evidence: string[] } | null;
  confirmation: { id: string; title: string; arguments: object } | null;
};
type Candidate = { id: string; semantic?: number; bm25?: number; rrf?: number; rerank?: number };
type Event = { seq: number; data: {
  type: string; status?: string; tool?: string; status_code?: number;
  duration_ms?: number; tools?: string[]; selected?: string[]; candidates?: Candidate[];
}};
type Benchmark = {
  size: number; strategy: string; status: string; recall_at_k: number | null;
  task_success_rate: number | null; p50_ms: number | null; p95_ms: number | null; cases_scored: number;
};

type Dashboard = { status: string; mode?: string; rows: Benchmark[] };
type Demo = { mode: string; environment: string; prompts: string[] };
const rate = (value: number | null | undefined) => value == null ? "—" : (100 * value).toFixed(1) + "%";
const number = (value: number | null | undefined) => value == null ? "—" : value.toFixed(2);

function App() {
  const [token, setToken] = useState(sessionStorage.getItem("toolscale-token") ?? "toolscale-local-review");
  const [prompt, setPrompt] = useState("");
  const [run, setRun] = useState<Run | null>(null);
  const [events, setEvents] = useState<Event[]>([]);
  const [tools, setTools] = useState<Tool[]>([]);
  const [demo, setDemo] = useState<Demo>();
  const [dashboard, setDashboard] = useState<Dashboard>();
  const [tab, setTab] = useState("Chat");
  const [filter, setFilter] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function api<T>(path: string, body?: object): Promise<T> {
    const response = await fetch("/api" + path, {
      method: body ? "POST" : "GET",
      headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
      body: body && JSON.stringify(body),
    });
    if (!response.ok) throw new Error("API returned " + response.status);
    return response.json();
  }

  useEffect(() => {
    sessionStorage.setItem("toolscale-token", token);
    let active = true;
    Promise.all([api<Demo>("/demos"), api<Tool[]>("/catalogue"), api<Dashboard>("/evaluation")])
      .then(([demoData, catalogue, results]) => {
        if (active) { setDemo(demoData); setTools(catalogue); setDashboard(results); setError(""); }
      }).catch((reason: Error) => { if (active) setError(reason.message); });
    return () => { active = false; };
  }, [token]);

  async function perform(path: string, body: object) {
    setBusy(true);
    setError("");
    try {
      const result = await api<Run>(path, body);
      setRun(result);
      setEvents(await api<Event[]>("/runs/" + result.run_id + "/events"));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Request failed");
    } finally { setBusy(false); }
  }

  function send(message: string, reply = false) {
    if (!message.trim()) return;
    void perform(reply && run ? "/runs/" + run.run_id + "/reply" : "/runs", {message});
    setPrompt("");
  }

  function confirm(approve: boolean) {
    if (run?.confirmation) void perform("/runs/" + run.run_id + "/confirmations/" + run.confirmation.id, {approve});
  }

  const titles = new Map(tools.map(tool => [tool.id, tool.title]));
  const shownTools = tools.filter(tool =>
    [tool.title, tool.path, tool.service].join(" ").toLowerCase().includes(filter.toLowerCase()));

  return <main>
    <header>
      <div><h1>ToolScale</h1><p>{demo ? demo.mode + " · " + demo.environment : "Reviewer workspace"}</p></div>
      <label>Reviewer token <input type="password" value={token} onChange={event => setToken(event.target.value)} /></label>
    </header>
    <nav aria-label="Workspace">{["Chat", "Catalogue", "Evaluation"].map(name =>
      <button key={name} aria-current={tab === name ? "page" : undefined} onClick={() => setTab(name)}>{name}</button>)}</nav>
    {error && <p role="alert" className="error">{error}</p>}
    {tab === "Chat" && <div className="workarea">
      <section>
        <h2>Chat</h2>
        <div className="samples">{demo?.prompts.map(sample =>
          <button key={sample} disabled={busy} onClick={() => send(sample)}>{sample}</button>)}</div>
        <form onSubmit={event => { event.preventDefault(); send(prompt, run?.status === "clarification_required"); }}>
          <label htmlFor="prompt">Message</label>
          <textarea id="prompt" value={prompt} onChange={event => setPrompt(event.target.value)} rows={3} />
          <button className="primary" disabled={busy || !prompt.trim()}>{busy ? "Running…" : "Send"}</button>
          {run?.status === "clarification_required" && <button type="button" disabled={busy}
            onClick={() => send(prompt)}>Start a new run</button>}
        </form>
        {run && <div className="outcome" aria-live="polite">
          <h3>{run.status.replaceAll("_", " ")}</h3>
          <p>{run.outcome?.message}</p>
          {run.outcome?.evidence.map(reference => <div key={reference}>{reference.startsWith("https://")
            ? <a href={reference}>{reference}</a> : <code>{reference}</code>}</div>)}
          {run.confirmation && <>
            <p>{run.confirmation.title}</p><pre>{JSON.stringify(run.confirmation.arguments, null, 2)}</pre>
            <button className="primary" disabled={busy} onClick={() => confirm(true)}>Approve</button>{" "}
            <button disabled={busy} onClick={() => confirm(false)}>Decline</button>
          </>}
        </div>}
      </section>
      <section>
        <h2>Execution timeline</h2>
        {run && <p className="quiet">Trace <code>{run.trace_id}</code></p>}
        {!events.length && <p className="quiet">Run a request to see schema exposure, rankings and API calls.</p>}
        {events.map(({seq, data}) => <details key={seq} open={data.type === "discovery"}>
          <summary>{data.type} {data.tool && (titles.get(data.tool) ?? data.tool)}
            {data.status && " · " + data.status}{data.status_code && " · HTTP " + data.status_code}
            {data.duration_ms != null && " · " + number(data.duration_ms) + " ms"}</summary>
          {data.tools && <ul>{data.tools.map(tool => <li key={tool}><code>{tool}</code></li>)}</ul>}
          {data.candidates && <div className="scroll"><table><thead><tr>
            <th>Candidate</th><th>Semantic</th><th>BM25</th><th>RRF</th><th>Rerank</th></tr></thead>
            <tbody>{data.candidates.map(row => <tr key={row.id}>
              <td>{titles.get(row.id) ?? row.id}{data.selected?.includes(row.id) && " ✓"}</td>
              <td>{number(row.semantic)}</td><td>{number(row.bm25)}</td><td>{number(row.rrf)}</td>
              <td>{number(row.rerank)}</td></tr>)}</tbody></table></div>}
        </details>)}
      </section>
    </div>}
    {tab === "Catalogue" && <section>
      <h2>Tool catalogue</h2>
      <p>{tools.length} registered · {tools.filter(tool => tool.executable).length} executable · {tools.filter(tool => tool.mock_supported).length} mock-supported</p>
      <label>Filter <input value={filter} onChange={event => setFilter(event.target.value)} /></label>
      <div className="scroll"><table><thead><tr><th>Tool</th><th>Service</th><th>Operation</th><th>Source</th><th>Availability</th></tr></thead>
        <tbody>{shownTools.map(tool => <tr key={tool.id}><td>{tool.title}</td><td>{tool.service}</td>
          <td><code>{tool.method} {tool.path}</code></td><td>{tool.origin}</td>
          <td>{tool.executable ? "Executable" : "Inventory only"}</td></tr>)}</tbody></table></div>
    </section>}
    {tab === "Evaluation" && <section>
      <h2>Evaluation</h2>
      <p>{dashboard?.mode ?? "Results"} · {dashboard?.status.replaceAll("_", " ") ?? "loading"}</p>
      <div className="scroll"><table><thead><tr><th>Catalogue</th><th>Strategy</th><th>Status</th>
        <th>Recall@K</th><th>Task success</th><th>Cases</th><th>P50 (ms)</th><th>P95 (ms)</th></tr></thead>
        <tbody>{dashboard?.rows.map(row => <tr key={row.size + row.strategy}>
          <td>{row.size}</td><td>{row.strategy}</td><td>{row.status.replaceAll("_", " ")}</td>
          <td>{rate(row.recall_at_k)}</td><td>{rate(row.task_success_rate)}</td><td>{row.cases_scored}</td>
          <td>{number(row.p50_ms)}</td><td>{number(row.p95_ms)}</td></tr>)}</tbody></table></div>
    </section>}
  </main>;
}

createRoot(document.getElementById("root")!).render(<App />);
