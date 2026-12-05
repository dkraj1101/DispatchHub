import { FormEvent, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { errorMessage, operationsApi, requestJson } from './api';
import { getAccessToken } from './auth';

type Customer = { id: string; name: string };
type Source = { id: number; title: string; page: number; excerpt: string };
type Candidate = { driver_id: number; name: string; wave_id: number; zone: string; starts_at: string };
type Route = { id: number; name: string; service_date: string; status: string; driver_id: number | null };
type Driver = { id: number; name: string; active: boolean };
type Usage = {
  operation: string; model: string; requests: number; incomplete: number;
  input_tokens: number; output_tokens: number; average_ms: number; estimated_usd: number | null;
};
type Report = {
  facts: { routes: {status: string; total: number}[]; waves: {zone: string; starts_at: string; capacity: number; allocated: number}[] };
  summary: { headline: string; observations: string[]; follow_up: string[] } | null;
};

const tasks = [
  ['policy', 'Policy chat'], ['drivers', 'Driver search'], ['assign', 'Assignment review'],
  ['report', 'Daily report'], ['workbook', 'Workbook'], ['image', 'Delivery image'], ['usage', 'AI usage'],
] as const;
type Task = typeof tasks[number][0];

function api<T>(path: string, body?: unknown) {
  return requestJson<T>('/api/ai' + path, { method: body === undefined ? 'GET' : 'POST', body });
}

async function streamPolicy(question: string, customer: string, onDelta: (delta: string) => void,
                            onSources: (sources: Source[]) => void, onNotice: (notice: string) => void) {
  const response = await fetch('/api/ai/chat', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + (getAccessToken() ?? '') },
    body: JSON.stringify({ question, customer }),
  });
  if (!response.ok || !response.body) {
    const error = await response.json().catch(() => ({}));
    throw new Error(typeof error.detail === 'string' ? error.detail : 'Policy chat is unavailable.');
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) throw new Error('The response ended before the model finished.');
      buffer += decoder.decode(value, { stream: true });
      let end = buffer.indexOf('\n\n');
      while (end !== -1) {
        const [event, data] = buffer.slice(0, end).split('\n');
        const payload = JSON.parse(data.slice(6));
        if (event === 'event: done') return payload as string | null;
        if (event === 'event: delta') onDelta(payload);
        if (event === 'event: sources') onSources(payload);
        if (event === 'event: notice') onNotice(payload);
        if (event === 'event: failure') throw new Error(payload);
        buffer = buffer.slice(end + 2);
        end = buffer.indexOf('\n\n');
      }
    }
  } finally {
    await reader.cancel().catch(() => {});
  }
}

export function DispatcherAI({ customers }: { customers: Customer[] }) {
  const [task, setTask] = useState<Task>('policy');
  return <>
    <header className="page-title"><div><h1>Dispatcher AI</h1><p>Look up policies, review route assignments, and analyze dispatch records.</p></div></header>
    <nav className="assistant-tabs" aria-label="Dispatcher AI tools">
      {tasks.map(([id, label]) => <button type="button" key={id} className={task === id ? '' : 'secondary'}
        aria-pressed={task === id} onClick={() => setTask(id)}>{label}</button>)}
    </nav>
    <AssistantTool key={task} task={task} customers={customers}/>
  </>;
}

function AssistantTool({ task, customers }: { task: Task; customers: Customer[] }) {
  const [question, setQuestion] = useState('');
  const [customer, setCustomer] = useState('');
  const [date, setDate] = useState('');
  const [file, setFile] = useState<File>();
  const [routeId, setRouteId] = useState('');
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [answer, setAnswer] = useState('');
  const [sources, setSources] = useState<Source[]>([]);
  const [answerId, setAnswerId] = useState<string | null>(null);
  const [rated, setRated] = useState(false);
  const [drivers, setDrivers] = useState<Driver[]>();
  const [report, setReport] = useState<Report>();
  const [output, setOutput] = useState<unknown>();
  const [candidates, setCandidates] = useState<Candidate[]>();
  const [selection, setSelection] = useState<{ candidate: Candidate; approvalId: string }>();
  const [approved, setApproved] = useState(false);
  const queryClient = useQueryClient();
  const routes = useQuery({ queryKey: ['operations', 'routes'], queryFn: () => operationsApi<Route[]>('/routes'), enabled: task === 'assign' });
  const usage = useQuery({
    queryKey: ['assistant-usage'], enabled: task === 'usage',
    queryFn: () => api<{ last_30_days: Usage[]; policy_answer_feedback: { ratings: number; helpful: number } }>('/usage'),
  });

  async function run(event: FormEvent) {
    event.preventDefault();
    setError(''); setNotice(''); setPending(true); setAnswer(''); setSources([]); setAnswerId(null); setRated(false);
    setDrivers(undefined); setReport(undefined); setOutput(undefined); setCandidates(undefined); setSelection(undefined); setApproved(false);
    try {
      if (task === 'policy') {
        setAnswerId(await streamPolicy(question, customer || customers[0]?.id,
          delta => setAnswer(text => text + delta), setSources, setNotice));
      }
      if (task === 'drivers') setDrivers(await api<Driver[]>('/drivers', { question }));
      if (task === 'assign') setCandidates(await operationsApi<Candidate[]>('/assistant/recommend/' + routeId));
      if (task === 'report') setReport(await api<Report>('/report/' + date));
      if ((task === 'workbook' || task === 'image') && file) {
        const form = new FormData();
        form.append('document', file);
        if (task === 'workbook') form.append('question', question);
        setOutput(await api(task === 'workbook' ? '/workbook' : '/delivery-image', form));
      }
    } catch (failure) {
      setError(errorMessage(failure));
      if (task === 'policy') setAnswer('');
    } finally {
      setPending(false);
    }
  }

  async function approve() {
    if (!selection) return;
    setError(''); setPending(true);
    const {candidate, approvalId} = selection;
    try {
      await operationsApi('/assistant/approve/' + routeId + '/' + approvalId, {
        method: 'PUT', body: { driver_id: candidate.driver_id, wave_id: candidate.wave_id },
      });
      setApproved(true);
      await queryClient.invalidateQueries({ queryKey: ['operations'] });
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setPending(false);
    }
  }

  async function rate(helpful: boolean) {
    if (!answerId) return;
    setError(''); setPending(true);
    try {
      await api('/feedback', { answer_id: answerId, helpful });
      setRated(true);
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setPending(false);
    }
  }

  if (task === 'usage') return <section className="card assistant-card">
    <h2>AI usage over 30 days</h2>
    {usage.isPending && <p role="status">Loading usage…</p>}
    {usage.error && <p role="alert" className="error">{errorMessage(usage.error)}</p>}
    {usage.data && <>
      <p>Policy answer feedback: {usage.data.policy_answer_feedback.helpful} helpful of {usage.data.policy_answer_feedback.ratings} ratings.</p>
      <div className="assistant-table"><table><thead><tr>{['Operation', 'Model', 'Requests', 'Incomplete', 'Input tokens',
        'Output tokens', 'Mean latency', 'Estimated USD'].map(label => <th key={label}>{label}</th>)}</tr></thead>
        <tbody>{usage.data.last_30_days.map(row => <tr key={row.operation + row.model}>
          <td>{row.operation.replaceAll('_', ' ')}</td><td>{row.model}</td><td>{row.requests}</td><td>{row.incomplete}</td>
          <td>{row.input_tokens}</td><td>{row.output_tokens}</td><td>{row.average_ms} ms</td>
          <td>{row.estimated_usd === null ? '—' : row.estimated_usd.toFixed(6)}</td>
        </tr>)}</tbody></table></div>
      {!usage.data.last_30_days.length && <p>No model usage recorded yet.</p>}
    </>}
  </section>;

  const questionTask = task === 'policy' || task === 'drivers' || task === 'workbook';
  const planned = (routes.data ?? []).filter(route => route.status === 'planned' && route.driver_id === null);
  const button = { policy: 'Ask policy question', drivers: 'Find drivers', assign: 'Find eligible assignments',
    report: 'Generate report', workbook: 'Analyze workbook', image: 'Extract delivery details' }[task];

  return <section className="card assistant-card">
    <form onSubmit={run}>
      <fieldset disabled={pending}>
        {task === 'policy' && <label>Policy collection<select required value={customer || customers[0]?.id || ''}
          onChange={event => { setCustomer(event.target.value); setAnswerId(null); }}>
          {customers.map(item => <option value={item.id} key={item.id}>{item.name}</option>)}
        </select></label>}
        {task === 'assign' && <label>Planned route<select required value={routeId}
          onChange={event => { setRouteId(event.target.value); setCandidates(undefined); setSelection(undefined); setApproved(false); }}>
          <option value="">Select a route</option>
          {planned.map(route => <option value={route.id} key={route.id}>{route.name} · {route.service_date}</option>)}
        </select></label>}
        {routes.error && <p className="error" role="alert">{errorMessage(routes.error)}</p>}
        {task === 'report' && <label>Service date<input type="date" value={date} required
          onChange={event => setDate(event.target.value)}/></label>}
        {(task === 'workbook' || task === 'image') && <label>{task === 'workbook' ? 'Excel workbook' : 'Delivery document image'}
          <input type="file" required accept={task === 'workbook' ? '.xlsx' : 'image/png,image/jpeg'}
            onChange={event => setFile(event.target.files?.[0])}/></label>}
        {questionTask && <label>Question<textarea value={question} rows={3} required maxLength={2000}
          placeholder={task === 'drivers' ? 'Which active drivers are available on 2026-12-03?' :
            task === 'workbook' ? 'What is the total package count in Sheet1?' : undefined}
          onChange={event => setQuestion(event.target.value)}/></label>}
        <button type="submit" disabled={task === 'policy' && !customers.length}>{pending ? 'Working…' : button}</button>
      </fieldset>
    </form>
    {error && <p role="alert" className="error">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {answer && <p className="assistant-answer">{answer}</p>}
    {sources.map(source => <details key={source.id}><summary>[{source.id}] {source.title} · page {source.page}</summary><p>{source.excerpt}</p></details>)}
    {answerId && !rated && <div className="assistant-tabs"><button className="secondary" disabled={pending} onClick={() => rate(true)}>Helpful</button>
      <button className="secondary" disabled={pending} onClick={() => rate(false)}>Needs review</button></div>}
    {rated && <p role="status">Feedback recorded.</p>}
    {drivers && (drivers.length ? <ul>{drivers.map(driver => <li key={driver.id}>
      {driver.name} · {driver.active ? 'Active' : 'Inactive'}</li>)}</ul> : <p>No drivers matched.</p>)}
    {candidates && !approved && (candidates.length ? <>
      <fieldset disabled={pending}><legend>Eligible driver and wave pairs</legend>
        {candidates.map(candidate => <label className="check" key={candidate.driver_id + ':' + candidate.wave_id}>
          <input type="radio" name="assignment" checked={selection?.candidate === candidate}
            onChange={() => setSelection({ candidate, approvalId: crypto.randomUUID() })}/>
          {candidate.name} · {candidate.zone} · {candidate.starts_at.slice(0, 5)}
        </label>)}
      </fieldset>
      <button type="button" disabled={!selection || pending} onClick={approve}>Approve driver and wave assignment</button>
    </> : <p>No eligible driver and wave pairs are available.</p>)}
    {approved && <p role="status">Driver and loading wave assigned.</p>}
    {report && <>
      {report.summary ? <>
        <h2>{report.summary.headline}</h2>
        <ul>{report.summary.observations.map((item, index) => <li key={index}>{item}</li>)}</ul>
        <h3>Suggested follow-up</h3>
        <ul>{report.summary.follow_up.map((item, index) => <li key={index}>{item}</li>)}</ul>
      </> : <p role="status">AI summary unavailable. The operational counts are shown below.</p>}
      <details key={report.summary ? 'summary' : 'counts'} open={!report.summary}><summary>Operational counts</summary>
        {!report.facts.routes.length && !report.facts.waves.length && <p>No routes or loading waves recorded for this date.</p>}
        <ul>{report.facts.routes.map(row => <li key={row.status}>{row.status.replaceAll('_', ' ')}: {row.total}</li>)}</ul>
        <ul>{report.facts.waves.map((row, index) => <li key={index}>
          {row.zone} · {row.starts_at.slice(0, 5)} · {row.allocated}/{row.capacity} allocated
        </li>)}</ul>
      </details>
    </>}
    {output !== undefined && <><h2>{task === 'image' ? 'Extracted fields' : 'Workbook result'}</h2>
      <pre className="assistant-result">{JSON.stringify(output, null, 2)}</pre></>}
  </section>;
}
