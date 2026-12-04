import { DispatcherAI } from './dispatcher-ai';
import React, { useState } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter, Link, Navigate, NavLink, Route, Routes, useNavigate, useParams } from 'react-router-dom';
import { QueryClient, QueryClientProvider, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { BookOpen, ClipboardList, FileText, LogOut, Sparkles, Truck } from 'lucide-react';
import { AuthProvider, useAuth } from './auth';
import { copilotApi, errorMessage } from './api';
import { DispatchDesk, DriverPortal } from './operations';
import type { CaseRecord, CaseSummary, ChatResult, Citation, Customer, DocumentRecord } from './types';
import './styles.css';
import './copilot.css';

const demo = 'DH-104 is running 90 minutes late. Traffic is stopped on the highway.';
const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: false, staleTime: 30_000, refetchOnWindowFocus: true } },
});

function useCopilotQuery<T>(path: string) {
  return useQuery<T>({
    queryKey: ['copilot', path],
    queryFn: () => copilotApi<T>(path),
  });
}

function ErrorText({ text }: { text?: string }) {
  return text ? <p className="error" role="alert">{text}</p> : null;
}

function CustomerSelect({ customers, value, onChange, disabled }: {
  customers: Customer[];
  value: string;
  onChange: (value: string) => void;
  disabled?: boolean;
}) {
  return <label>Customer<select value={value} onChange={event => onChange(event.target.value)} disabled={disabled} required>
    {customers.map(customer => <option key={customer.id} value={customer.id}>{customer.name}</option>)}
  </select></label>;
}

function Sources({ sources }: { sources: Citation[] }) {
  return sources.length > 0 && <div className="citations">
    {sources.map(source => <details key={source.id}>
      <summary>{source.title} · v{source.version} · Page {source.page}</summary>
      <p>{source.excerpt}</p>
    </details>)}
  </div>;
}

function DocuMind({ customers }: { customers: Customer[] }) {
  const [customer, setCustomer] = useState('northstar');
  const [question, setQuestion] = useState('');
  const [mode, setMode] = useState<'keyword' | 'semantic' | 'hybrid'>('keyword');
  const [generate, setGenerate] = useState(true);
  const [results, setResults] = useState<Array<ChatResult & { question: string }>>([]);
  const mutation = useMutation({
    mutationFn: (payload: { customer: string; question: string; mode: string; generate: boolean }) =>
      copilotApi<ChatResult>('/query', 'POST', payload),
    onSuccess: (result, payload) => {
      setResults(previous => [{ ...result, question: payload.question }, ...previous]);
      setQuestion('');
    },
  });

  function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!question.trim() || mutation.isPending) return;
    mutation.mutate({ customer, question, mode, generate });
  }

  return <>
    <PageTitle title="DocuMind Chat" subtitle="Ask questions across a customer’s active dispatch documents." />
    <form className="panel form" onSubmit={submit}>
      <div className="form-grid">
        <CustomerSelect customers={customers} value={customer} disabled={mutation.isPending}
          onChange={value => { setCustomer(value); setResults([]); mutation.reset(); }}/>
        <label>Retrieval method<select value={mode} disabled={mutation.isPending} onChange={event => setMode(event.target.value as typeof mode)}>
          <option value="keyword">Keyword</option><option value="semantic">Semantic</option><option value="hybrid">Hybrid</option>
        </select></label>
      </div>
      <label>Question<textarea value={question} onChange={event => setQuestion(event.target.value)} readOnly={mutation.isPending} required maxLength={2000} placeholder="When do we notify the customer about a delay?" /></label>
      <label className="check"><input type="checkbox" checked={generate} onChange={event => setGenerate(event.target.checked)} disabled={mutation.isPending}/> Generate an answer when OpenAI is configured</label>
      <div className="actions"><button type="button" className="secondary" disabled={mutation.isPending} onClick={() => setQuestion('When do we notify the customer about a delay?')}>Use sample question</button><button disabled={mutation.isPending || !question.trim()}>{mutation.isPending ? 'Searching…' : 'Ask DocuMind'}</button></div>
      <ErrorText text={mutation.error ? errorMessage(mutation.error) : undefined}/>
    </form>
    <div aria-live="polite">{results.map((item, index) => <article className="panel result" key={results.length - index}>
      <h2>{item.question}</h2><p>{item.answer}</p><Sources sources={item.sources}/>
      <small className="muted">{item.metrics.elapsed_ms} ms{item.metrics.embedding_tokens != null && ' · ' + item.metrics.embedding_tokens + ' embedding tokens'}</small>
    </article>)}</div>
  </>;
}

function Documents({ customers }: { customers: Customer[] }) {
  const resource = useCopilotQuery<DocumentRecord[]>('/documents');
  const queryClient = useQueryClient();
  const [customer, setCustomer] = useState('northstar');
  const [notice, setNotice] = useState('');
  const names = Object.fromEntries(customers.map(item => [item.id, item.name]));
  const uploadMutation = useMutation({
    mutationFn: (form: FormData) => copilotApi<{ passages: number; version: number }>('/documents', 'POST', form),
    onSuccess: result => {
      setNotice(`Indexed ${result.passages} passages as version ${result.version}.`);
      void queryClient.invalidateQueries({ queryKey: ['copilot', '/documents'] });
    },
  });

  async function upload(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    try {
      await uploadMutation.mutateAsync(new FormData(form));
      form.reset();
    } catch {
      // The mutation error is rendered below.
    }
  }

  return <>
    <PageTitle title="Documents" subtitle="Index procedures and manage active customer policy versions."/>
    <form className="panel form" onSubmit={upload}>
      <div className="form-grid">
        <CustomerSelect customers={customers} value={customer} onChange={setCustomer} disabled={uploadMutation.isPending}/>
        <input type="hidden" name="customer" value={customer}/>
        <label>Document title<input name="title" required maxLength={120} placeholder="Late arrival policy" disabled={uploadMutation.isPending}/></label>
      </div>
      <label>PDF or TXT file, up to 5 MB<input type="file" name="document" accept=".pdf,.txt" required disabled={uploadMutation.isPending}/></label>
      <p className="muted">Using the same title for the same customer activates the new version.</p>
      <div className="actions"><button disabled={uploadMutation.isPending}>{uploadMutation.isPending ? 'Indexing…' : 'Upload and index'}</button></div>
      <p className="notice" role="status">{notice}</p><ErrorText text={uploadMutation.error ? errorMessage(uploadMutation.error) : undefined}/>
    </form>
    <ErrorText text={resource.error ? errorMessage(resource.error) : undefined}/>
    <div className="panel table-wrap"><table><thead><tr><th>Document</th><th>Customer</th><th>Version</th><th>Passages</th><th>Status</th></tr></thead>
      <tbody>{resource.data?.map(document => <tr key={document.id}><td>{document.title}</td><td>{names[document.customer]}</td><td>{document.version}</td><td>{document.passages}</td><td>{document.active ? 'Active' : 'Archived'}</td></tr>)}</tbody>
    </table>{resource.isPending && <p>Loading documents…</p>}</div>
  </>;
}

function Exceptions() {
  const resource = useCopilotQuery<CaseSummary[]>('/cases');
  const navigate = useNavigate();
  const [message, setMessage] = useState('');
  const mutation = useMutation({
    mutationFn: (value: string) => copilotApi<CaseSummary>('/cases', 'POST', { message: value }),
    onSuccess: item => navigate('/exceptions/' + item.id),
  });

  function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (message.trim() && !mutation.isPending) mutation.mutate(message);
  }

  return <>
    <PageTitle title="Load exceptions" subtitle="Review driver updates and prepare customer notifications."/>
    <form className="panel form" onSubmit={submit}>
      <label>Driver update<textarea value={message} onChange={event => setMessage(event.target.value)} readOnly={mutation.isPending} required maxLength={3000} placeholder="Paste a driver’s message"/></label>
      <div className="actions"><button className="secondary" type="button" disabled={mutation.isPending} onClick={() => setMessage(demo)}>Use sample update</button><button disabled={mutation.isPending || !message.trim()}>{mutation.isPending ? 'Checking load…' : 'Create case'}</button></div>
      <ErrorText text={mutation.error ? errorMessage(mutation.error) : undefined}/>
    </form>
    <ErrorText text={resource.error ? errorMessage(resource.error) : undefined}/>
    <div className="panel"><h2>Recent cases</h2>{resource.data?.length === 0 && <p>No cases yet.</p>}
      {resource.data?.map(item => <Link className="case-link" key={item.id} to={'/exceptions/' + item.id}>
        <strong>{item.extracted.load_id || 'Unknown load'} · Case {item.id}</strong><span>{item.status}</span>
      </Link>)}
    </div>
  </>;
}

function CaseReview({ customers }: { customers: Customer[] }) {
  const { id } = useParams();
  const queryClient = useQueryClient();
  const resource = useQuery<CaseRecord>({
    queryKey: ['copilot', '/cases', id],
    queryFn: () => copilotApi<CaseRecord>('/cases/' + id),
    enabled: Boolean(id),
  });
  const item = resource.data;
  const [revision, setRevision] = useState<string | null>(null);
  const [reviewer, setReviewer] = useState('');
  const draft = revision ?? item?.draft ?? '';
  const mutation = useMutation({
    mutationFn: (payload: { draft: string; reviewer: string }) =>
      copilotApi<CaseRecord>(`/cases/${id}/approve`, 'POST', payload),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['copilot', '/cases', id] }),
  });

  function approve(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!mutation.isPending) mutation.mutate({ draft, reviewer });
  }

  if (!item) return resource.error
    ? <ErrorText text={errorMessage(resource.error)}/>
    : <p role="status">Loading case…</p>;
  return <>
    <Link className="back" to="/exceptions">All load exceptions</Link>
    <PageTitle title={(item.extracted.load_id || 'Unknown load') + ' · Case ' + id} subtitle={item.status}/>
    <div className="review-grid">
      <div className="panel"><h2>Driver update</h2><p className="user-text">{item.message}</p>
        <dl>
          <dt>Extraction</dt><dd>{item.extraction_mode}</dd>
          <dt>Reported delay</dt><dd>{item.extracted.delay_minutes == null ? 'Unknown' : item.extracted.delay_minutes + ' minutes'}</dd>
          <dt>Reported reason</dt><dd>{item.extracted.delay_reason || 'Unknown'}</dd>
          <dt>Reported ETA</dt><dd>{item.extracted.reported_eta || 'Unknown'}</dd>
          <dt>Scheduled appointment</dt><dd>{item.load?.appointment || 'Unknown'}</dd>
          <dt>Customer</dt><dd>{customers.find(customer => customer.id === item.load?.customer)?.name || 'Unknown'}</dd>
          <dt>Notify if delay exceeds</dt><dd>{item.threshold_minutes == null ? 'Unknown' : item.threshold_minutes + ' minutes'}</dd>
        </dl>
        <Sources sources={item.sources}/>
        {item.missing.length > 0 && <><h3>Missing information</h3><ul>{item.missing.map(value => <li key={value}>{value}</li>)}</ul></>}
      </div>
      <div>
        {item.status === 'Ready for review' && <form className="panel form" onSubmit={approve}><h2>Customer draft</h2>
          <label>Message<textarea rows={6} value={draft} onChange={event => setRevision(event.target.value)} readOnly={mutation.isPending} required maxLength={4000}/></label>
          <label>Reviewer<input value={reviewer} onChange={event => setReviewer(event.target.value)} readOnly={mutation.isPending} required maxLength={80}/></label>
          <p className="muted">Approval saves the message in DispatchHub.</p><button disabled={mutation.isPending || !draft.trim() || !reviewer.trim()}>Approve and save</button><ErrorText text={mutation.error ? errorMessage(mutation.error) : undefined}/>
        </form>}
        {item.approved_draft && <div className="panel"><h2>Approved draft</h2><p className="user-text">{item.approved_draft}</p></div>}
        <div className="panel"><h2>Activity</h2>{item.audit.map((event, index) => <p key={index}>{event.event}<small className="muted activity">{event.actor} · {new Date(event.recorded_at).toLocaleString()}</small></p>)}</div>
      </div>
    </div>
  </>;
}

function PageTitle({ title, subtitle }: { title: string; subtitle: string }) {
  return <header className="page-title"><span className="heading-icon"><Sparkles size={21}/></span><div><h1>{title}</h1><p>{subtitle}</p></div></header>;
}

function DispatcherRoutes() {
  const customers = useCopilotQuery<Customer[]>('/customers');
  return <Routes>
    <Route path="/dispatch" element={<DispatchDesk/>}/>
    <Route path="/exceptions" element={<Exceptions/>}/>
    <Route path="/exceptions/:id" element={<CaseReview customers={customers.data ?? []}/>}/>
    <Route path="/assistant" element={<DispatcherAI customers={customers.data ?? []}/>}/>
    <Route path="/documind" element={<DocuMind customers={customers.data ?? []}/>}/>
    <Route path="/documents" element={<Documents customers={customers.data ?? []}/>}/>
    <Route path="*" element={<Navigate to="/dispatch" replace/>}/>
  </Routes>;
}

function App() {
  const { profile, loading, error, signIn, signOut } = useAuth();
  if (loading) return <p className="auth-message" role="status">Signing in to DispatchHub…</p>;
  if (!profile) return <main className="auth-message">
    <h1>DispatchHub sign-in</h1><p className="error" role="alert">{error || 'Your account could not be loaded.'}</p>
    <button onClick={signIn}>Try signing in again</button>
  </main>;

  const dispatcher = profile.role === 'dispatcher';
  return <div className="app">
    <aside className="sidebar">
      <div className="brand"><span className="brand-icon"><Truck size={22}/></span><div>DispatchHub<small>{dispatcher ? 'Dispatcher workspace' : 'Driver portal'}</small></div></div>
      <nav className="copilot-nav" aria-label="Workspace">
        {dispatcher ? <>
          <NavLink to="/dispatch"><Truck size={18}/>Dispatch desk</NavLink>
          <NavLink to="/exceptions"><ClipboardList size={18}/>Load exceptions</NavLink>
          <NavLink to="/assistant"><Sparkles size={18}/>Dispatcher AI</NavLink>
          <NavLink to="/documind"><BookOpen size={18}/>DocuMind Chat</NavLink>
          <NavLink to="/documents"><FileText size={18}/>Documents</NavLink>
        </> : <NavLink to="/driver"><ClipboardList size={18}/>My driver portal</NavLink>}
      </nav>
      <div className="user-panel"><strong>{profile.name}</strong><small>{profile.email}</small><button type="button" className="secondary" onClick={signOut}><LogOut size={16}/>Sign out</button></div>
    </aside>
    <main className="copilot-main">
      {dispatcher
        ? <DispatcherRoutes/>
        : <Routes><Route path="/driver" element={<DriverPortal profile={profile}/>}/><Route path="*" element={<Navigate to="/driver" replace/>}/></Routes>}
    </main>
  </div>;
}

createRoot(document.getElementById('root')!).render(
  <QueryClientProvider client={queryClient}>
    <AuthProvider><BrowserRouter><App/></BrowserRouter></AuthProvider>
  </QueryClientProvider>,
);
