'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { readPreview } from '../lib/preview.mjs';

interface Hypothesis {
  id: number;
  title: string;
  statement: string;
  null_hypothesis: string;
  alt_hypothesis: string;
  domain: string;
  metric_name: string | null;
  metric_value: number | null;
  p_value: number | null;
  status: string;
  summary_findings: string | null;
  pdf_path: string | null;
  similarity_score?: number;
  match?: string;
}

interface Table {
  id: string;
  title: string | null;
  domain: string | null;
  freq: string | null;
  rows: number | null;
  from: string | null;
  to: string | null;
  stale?: boolean | null;
}

interface Report {
  id: string;
  title: string;
  decision: string | null;
  pdf_path: string;
  size_kb: number;
  updated: string;
}

/** The table that somebody clicked, and what came back for it. */
interface Opened {
  table: string;
  answer?: { data?: unknown; error?: string };
}

interface Status {
  version?: string;
  database?: { backend: string | null; reachable: boolean; dsn?: string; hypotheses?: number };
  vector?: { engine: string | null; available: boolean };
  embedding?: { model: string; cached: boolean; language: string };
  dth?: { available?: boolean };
  dth_url?: string;
  error?: string;
}

interface Result {
  number: number;
  state: string;
  reason: string | null;
  finished_at: string | null;
  decision: string | null;
  metric_name: string | null;
  metric_value: number | null;
  p_value: number | null;
  data_to: string;
  pdf_path: string | null;
  current: boolean;
  changes: { decision_changed: boolean | null; code_changed: boolean | null; changed_sources: string[] } | null;
}

interface History {
  next_on: string | null;
  results: Result[];
}

type Tab = 'hypotheses' | 'datasets' | 'reports';

async function getJson<T>(url: string): Promise<{ data?: T; error?: string }> {
  try {
    const res = await fetch(url);
    const body = await res.json();
    if (!res.ok) return { error: body?.error || `HTTP ${res.status}` };
    return { data: body as T };
  } catch (e) {
    return { error: e instanceof Error ? e.message : String(e) };
  }
}

const fmt = (v: unknown) => (v === null || v === undefined ? '' : typeof v === 'number' ? String(Math.round(v * 1e6) / 1e6) : String(v));

const whatChanged = (c: Result['changes']) => {
  if (!c) return '';
  const said = [c.decision_changed ? 'decision changed' : 'same decision'];
  if (c.code_changed) said.push('code changed: not comparable');
  if (c.code_changed === null) said.push('earlier code unknown');
  if (c.changed_sources.length) said.push(`new data: ${c.changed_sources.join(', ')}`);
  return said.join('; ');
};

/** Every result of one hypothesis, asked for when somebody opens it. */
function ResultsOverTime({ id, onPdf }: { id: number; onPdf: (path: string) => void }) {
  const [history, setHistory] = useState<History | null>(null);
  const [error, setError] = useState('');

  const open = async (isOpen: boolean) => {
    if (!isOpen || history) return;
    const r = await getJson<History>(`/api/history?id=${id}`);
    if (r.data) setHistory(r.data);
    setError(r.data ? '' : r.error || 'no answer');
  };

  return (
    <details style={{ marginTop: 10 }} onToggle={(e) => open(e.currentTarget.open)}>
      <summary style={{ cursor: 'pointer' }}>Results over time</summary>
      {error && <div className="err">{error}</div>}
      {history && (
        <>
          {history.next_on && <p className="hint">Next check on {history.next_on}</p>}
          <div className="scroll">
            <table className="t">
              <thead><tr><th>result</th><th>tested</th><th>data to</th><th>decision</th><th>metric</th><th>p</th><th>against the result before</th><th>paper</th></tr></thead>
              <tbody>
                {history.results.map((r) => (
                  <tr key={r.number}>
                    <td>{r.number}{r.current ? ' (current)' : ''}</td>
                    <td>{(r.finished_at || '').slice(0, 10)}</td>
                    <td>{r.state === 'DONE' ? r.data_to : ''}</td>
                    <td>{r.decision ? <span className={`badge ${r.decision}`}>{r.decision}</span> : `${r.state}: ${r.reason || ''}`}</td>
                    <td>{r.metric_name ? `${r.metric_name} = ${fmt(r.metric_value)}` : ''}</td>
                    <td>{fmt(r.p_value)}</td>
                    <td>{whatChanged(r.changes)}</td>
                    <td>{r.pdf_path && <button className="btn" onClick={() => onPdf(r.pdf_path as string)}>PDF</button>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </details>
  );
}

/** The first rows of one table, or why there are none. */
function TablePreview({ table, answer }: Opened) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => { box.current?.scrollIntoView({ block: 'nearest' }); }, [answer]);

  const preview = answer && !answer.error ? readPreview(answer.data) : null;
  const error = answer && (answer.error || (!preview && 'the page cannot read this answer'));
  return (
    <div ref={box} style={{ marginTop: 20 }}>
      <h3 style={{ color: 'var(--text-heading)', marginBottom: 8 }}>{table} {preview && preview.total !== null && `(${preview.total} rows)`}</h3>
      {!answer && <p className="hint">Loading the first rows…</p>}
      {error && <div className="err">No preview of {table}: {error}</div>}
      {preview && (
        <div className="scroll">
          <table className="t">
            <thead><tr>{preview.columns.map((c) => <th key={c.name} title={c.type}>{c.name}{c.type && <small>{c.type}</small>}</th>)}</tr></thead>
            <tbody>{preview.rows.map((row, i) => <tr key={i}>{row.map((cell, j) => <td key={j}>{cell}</td>)}</tr>)}</tbody>
          </table>
        </div>
      )}
      {preview && preview.rows.length === 0 && <p className="hint">This table has no rows.</p>}
    </div>
  );
}

export default function HomePage() {
  const [tab, setTab] = useState<Tab>('hypotheses');
  const [status, setStatus] = useState<Status | null>(null);
  const [hyps, setHyps] = useState<Hypothesis[]>([]);
  const [statusFilter, setStatusFilter] = useState('');
  const [query, setQuery] = useState('');
  const [searched, setSearched] = useState('');
  const [tables, setTables] = useState<Table[]>([]);
  const [tablesError, setTablesError] = useState('');
  const [domainFilter, setDomainFilter] = useState('');
  const [opened, setOpened] = useState<Opened | null>(null);
  const [reports, setReports] = useState<Report[]>([]);
  const [pdf, setPdf] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const load = useCallback(async (q: string, st: string) => {
    setBusy(true);
    setError('');
    const params = new URLSearchParams();
    if (st) params.set('status', st);
    let res;
    if (q.trim()) {
      params.set('q', q.trim());
      res = await getJson<Hypothesis[]>(`/api/search?${params}`);
    } else {
      res = await getJson<Hypothesis[]>(`/api/hypotheses?${params}`);
    }
    setBusy(false);
    setSearched(q.trim());
    if (res.error) setError(res.error);
    else setHyps(res.data || []);
  }, []);

  useEffect(() => {
    load('', '');
    getJson<Status>('/api/status').then((r) => setStatus(r.data || { error: r.error }));
    getJson<Report[]>('/api/reports').then((r) => r.data && setReports(r.data));
    getJson<Table[]>('/api/datasets').then((r) => {
      if (r.data) setTables(r.data);
      else setTablesError(r.error || 'dth is not reachable');
    });
  }, [load]);

  const openPreview = async (table: string) => {
    const click: Opened = { table };
    setOpened(click);
    const answer = await getJson(`/api/dataset-preview?table=${encodeURIComponent(table)}&limit=20`);
    setOpened((now) => (now === click ? { table, answer } : now));      // a slow answer never replaces that of a later click
  };

  const domains = Array.from(new Set(tables.map((t) => t.domain).filter(Boolean))) as string[];
  const shownTables = tables.filter((t) => !domainFilter || t.domain === domainFilter);
  const ok = !!status?.database?.reachable;
  const dth = status?.dth_url;

  return (
    <div className="wrap">
      <div className="bar" aria-label="status">
        <span><span className={`dot ${ok ? 'ok' : ''}`} />hph {status?.version || ''}</span>
        <span>database <b>{status?.database?.backend ?? '?'}</b>{status?.database?.hypotheses !== undefined ? ` (${status.database.hypotheses} hypotheses)` : ''}</span>
        <span>vectors <b>{status?.vector?.engine ?? '?'}</b></span>
        <span>model <b>{status?.embedding?.model ?? '?'}</b> ({status?.embedding?.language ?? 'English only'})</span>
        {dth && (
          <span>
            dth{' '}
            <a href={dth} target="_blank" rel="noreferrer">
              {dth}
            </a>
          </span>
        )}
        {status?.error && <span style={{ color: 'var(--rejected)' }}>{status.error}</span>}
      </div>

      <header className="top">
        <div>
          <h1>hypo-harness</h1>
          <p>Autonomous quantitative research on top of dth</p>
        </div>
        <nav className="tabs">
          <button className={`btn ${tab === 'hypotheses' ? 'on' : ''}`} onClick={() => setTab('hypotheses')}>Hypotheses ({hyps.length})</button>
          <button className={`btn ${tab === 'datasets' ? 'on' : ''}`} onClick={() => setTab('datasets')}>Datasets ({tables.length})</button>
          <button className={`btn ${tab === 'reports' ? 'on' : ''}`} onClick={() => setTab('reports')}>Manuscripts ({reports.length})</button>
        </nav>
      </header>

      {error && <div className="err">{error}</div>}

      {tab === 'hypotheses' && (
        <section>
          <form
            className="search"
            onSubmit={(e) => {
              e.preventDefault();
              load(query, statusFilter);
            }}
          >
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Semantic search, in English: e.g. equity crash safe haven treasuries"
              aria-label="semantic search query"
              maxLength={500}
            />
            <select value={statusFilter} onChange={(e) => { setStatusFilter(e.target.value); load(query, e.target.value); }} aria-label="status filter">
              <option value="">all decisions</option>
              <option value="ACCEPTED">ACCEPTED</option>
              <option value="REJECTED">REJECTED</option>
              <option value="INCONCLUSIVE">INCONCLUSIVE</option>
            </select>
            <button className="btn on" type="submit" disabled={busy}>{busy ? 'Searching…' : 'Search'}</button>
          </form>
          <p className="hint">The search model is English only: translate other languages first. {searched ? `Results for “${searched}”, best match first.` : 'Showing all hypotheses.'}</p>
          {hyps.length === 0 && !busy && <p className="hint">No hypothesis found.</p>}
          {hyps.map((h) => (
            <article className="card" key={h.id}>
              <h3>#{h.id} {h.title}</h3>
              <div className="meta">
                <span className={`badge ${h.status}`}>{h.status}</span>
                <span>{h.domain}</span>
                {h.similarity_score !== undefined && <span>similarity {h.similarity_score.toFixed(3)}</span>}
                {h.match && <span className="badge match">{h.match}</span>}
                {h.metric_name && <span>{h.metric_name} = {fmt(h.metric_value)}</span>}
                {h.p_value !== null && h.p_value !== undefined && <span>p = {fmt(h.p_value)}</span>}
              </div>
              <p>{h.statement}</p>
              {h.summary_findings && <p style={{ marginTop: 8, color: 'var(--muted)' }}>{h.summary_findings}</p>}
              {h.pdf_path && (
                <button className="btn" style={{ marginTop: 10 }} onClick={() => { setPdf(h.pdf_path); setTab('reports'); }}>Open manuscript</button>
              )}
              <ResultsOverTime key={`${h.id}-${h.status}`} id={h.id} onPdf={(path) => { setPdf(path); setTab('reports'); }} />
            </article>
          ))}
        </section>
      )}

      {tab === 'datasets' && (
        <section>
          <div className="search">
            <select value={domainFilter} onChange={(e) => setDomainFilter(e.target.value)} aria-label="domain filter">
              <option value="">all domains</option>
              {domains.map((d) => <option key={d} value={d}>{d}</option>)}
            </select>
          </div>
          <p className="hint">
            Live from dth. {dth && <>Manage the lake in the <a style={{ color: 'var(--accent)' }} href={dth} target="_blank" rel="noreferrer">dth dashboard</a>.</>}
          </p>
          {tablesError && <div className="err">{tablesError}</div>}
          <div className="scroll">
            <table className="t">
              <thead><tr><th>table</th><th>domain</th><th>freq</th><th>rows</th><th>from</th><th>to</th></tr></thead>
              <tbody>
                {shownTables.map((t) => (
                  <tr className="pick" key={t.id} onClick={() => openPreview(t.id)} title={t.title || ''}>
                    <td>{t.id}</td><td>{t.domain}</td><td>{t.freq}</td><td>{fmt(t.rows)}</td><td>{fmt(t.from)}</td><td>{fmt(t.to)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {opened && <TablePreview {...opened} />}
        </section>
      )}

      {tab === 'reports' && (
        <section>
          {pdf && (
            <div style={{ marginBottom: 20 }}>
              <button className="btn" style={{ marginBottom: 8 }} onClick={() => setPdf(null)}>Close viewer</button>
              <iframe className="pdf" title="manuscript" src={`/api/pdf?path=${encodeURIComponent(pdf)}`} />
            </div>
          )}
          {reports.map((r) => (
            <article className="card" key={r.id}>
              <h3>{r.title}</h3>
              <div className="meta">
                {r.decision && <span className={`badge ${r.decision}`}>{r.decision}</span>}
                <span>{r.id}</span><span>{r.size_kb} KB</span><span>{r.updated}</span>
              </div>
              <button className="btn" onClick={() => setPdf(r.pdf_path)}>View PDF</button>
            </article>
          ))}
        </section>
      )}
    </div>
  );
}
