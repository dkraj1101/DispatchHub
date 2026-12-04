import React, { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { errorMessage, operationsApi } from './api';
import { DriverSchedule, ScheduleDesk } from './scheduling';
import type { AuthProfile, DeliveryRoute, Driver, DriverChatMessage, DriverInspection, SupportMessage } from './types';

type DriverDraft = Pick<Driver, 'name' | 'phone' | 'email' | 'age' | 'active'> & { id?: number };
type RouteDraft = Pick<DeliveryRoute, 'name' | 'service_date' | 'stops'> & { id?: number };

function ErrorBox({ error }: { error?: string }) {
  return error ? <p className="error" role="alert">{error}</p> : null;
}

function Title({ title, subtitle }: { title: string; subtitle: string }) {
  return <header className="page-title"><div><h1>{title}</h1><p>{subtitle}</p></div></header>;
}

const blankDriver: DriverDraft = { name: '', phone: '', email: '', age: null, active: true };
const blankRoute = (): RouteDraft => ({
  name: '',
  service_date: new Date().toLocaleDateString('sv-SE'),
  stops: [{ address: '', package: '' }],
});

export function DispatchDesk() {
  const queryClient = useQueryClient();
  const [driver, setDriver] = useState<DriverDraft>(blankDriver);
  const [route, setRoute] = useState<RouteDraft>(blankRoute);
  const [view, setView] = useState<'routes' | 'drivers' | 'inbox' | 'schedule'>('routes');
  const [inspectionDriverId, setInspectionDriverId] = useState<number | null>(null);
  const [replies, setReplies] = useState<Record<string, string>>({});

  const driversQuery = useQuery({
    queryKey: ['operations', 'drivers'],
    queryFn: () => operationsApi<Driver[]>('/drivers'),
  });
  const routesQuery = useQuery({
    queryKey: ['operations', 'routes'],
    queryFn: () => operationsApi<DeliveryRoute[]>('/routes'),
  });
  const supportQuery = useQuery({
    queryKey: ['operations', 'support'],
    queryFn: () => operationsApi<SupportMessage[]>('/support'),
  });
  const operation = useMutation({
    mutationFn: (action: () => Promise<unknown>) => action(),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['operations'] }),
  });
  const inspectionQuery = useQuery({
    queryKey: ['operations', 'driver-inspection', inspectionDriverId],
    queryFn: () => operationsApi<DriverInspection>(`/drivers/${inspectionDriverId}/inspection`),
    enabled: inspectionDriverId !== null,
  });

  const drivers = driversQuery.data ?? [];
  const routes = routesQuery.data ?? [];
  const inbox = supportQuery.data ?? [];
  const busy = operation.isPending;
  const loadError = driversQuery.error ?? routesQuery.error ?? supportQuery.error;
  const error = loadError ?? operation.error;

  function call<T>(path: string, method?: string, body?: unknown): Promise<T> {
    return operationsApi<T>(path, { method, body });
  }

  function perform(action: () => Promise<unknown>) {
    operation.reset();
    void operation.mutateAsync(action).catch(() => undefined);
  }

  function saveDriver(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    perform(async () => {
      const { id, ...body } = driver;
      await operationsApi<Driver>(id ? '/drivers/' + id : '/drivers', { method: id ? 'PUT' : 'POST', body });
      setDriver(blankDriver);
    });
  }

  function saveRoute(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    perform(async () => {
      const { id, ...body } = route;
      await operationsApi<DeliveryRoute>(id ? '/routes/' + id : '/routes', { method: id ? 'PUT' : 'POST', body });
      setRoute(blankRoute());
    });
  }

  function updateStop(index: number, field: 'address' | 'package', value: string) {
    setRoute(previous => ({
      ...previous,
      stops: previous.stops.map((stop, position) => position === index ? { ...stop, [field]: value } : stop),
    }));
  }

  return <>
    <Title title="Dispatch desk" subtitle="Manage drivers, plan delivery routes, and answer driver support requests." />
    <ErrorBox error={error ? errorMessage(error) : undefined}/>
      <div className="desk-tabs" aria-label="Dispatch desk sections">
        {([['routes', 'Routes'], ['drivers', 'Drivers'], ['inbox', 'Support inbox'], ['schedule', 'Availability and waves']] as const).map(([id, name]) =>
          <button key={id} type="button" className={view === id ? 'selected' : ''} aria-pressed={view === id} onClick={() => setView(id)}>{name}</button>)}
        <button type="button" disabled={busy} onClick={() => {
          void queryClient.invalidateQueries({ queryKey: ['operations'] });
        }}>Refresh</button>
      </div>
      {view === 'schedule' && <ScheduleDesk drivers={drivers} routes={routes} call={call}/>}
      {view === 'drivers' && <>
        <form className="panel form" onSubmit={saveDriver}>
          <h2>{driver.id ? 'Edit driver' : 'Add driver'}</h2>
          <div className="form-grid">
            <label>Name<input value={driver.name} onChange={event => setDriver({ ...driver, name: event.target.value })} maxLength={100} required /></label>
            <label>Phone<input type="tel" value={driver.phone} onChange={event => setDriver({ ...driver, phone: event.target.value })} maxLength={40}/></label>
            <label>Email<input type="email" value={driver.email} onChange={event => setDriver({ ...driver, email: event.target.value })} maxLength={254} required/></label>
            <label>Age<input type="number" min={0} max={130} value={driver.age ?? ''} onChange={event => setDriver({ ...driver, age: event.target.value === '' ? null : Number(event.target.value) })}/></label>
          </div>
          <label className="check"><input checked={driver.active} type="checkbox" onChange={event => setDriver({ ...driver, active: event.target.checked })}/>Active</label>
          <div className="actions"><button disabled={busy}>Save driver</button>{driver.id && <button type="button" className="secondary" onClick={() => setDriver(blankDriver)}>Cancel</button>}</div>
        </form>
        <div className="panel">
          <h2>Drivers</h2>{driversQuery.isPending && <p role="status">Loading drivers…</p>}{!drivers.length && !driversQuery.isPending && <p>Add your first driver.</p>}
          {drivers.map(row => <div className="rowline" key={row.id}>
            <span><strong>{row.name}</strong><small className="activity muted">Driver ID {row.id} · {row.active ? 'Active' : 'Inactive'}</small></span>
            <div className="actions"><button type="button" onClick={() => setDriver(row)}>Edit</button>
              <button type="button" disabled={busy} onClick={() => setInspectionDriverId(row.id)}>Inspect</button>
              {row.active && <button type="button" disabled={busy} onClick={() => perform(() => operationsApi(`/drivers/${row.id}/sms-consent`, { method: 'PUT', body: { enabled: !row.sms_opt_in } }))}>{row.sms_opt_in ? 'Disable SMS' : 'Record SMS consent'}</button>}
            </div>
          </div>)}
        </div>
        {inspectionDriverId !== null && <DriverInspectionPanel
          data={inspectionQuery.data}
          loading={inspectionQuery.isPending}
          error={inspectionQuery.error}
          onClose={() => setInspectionDriverId(null)}
        />}
      </>}
      {view === 'routes' && <>
        <form className="panel form" onSubmit={saveRoute}>
          <h2>{route.id ? 'Edit route' : 'Plan a route'}</h2>
          <div className="form-grid">
            <label>Route name<input value={route.name} onChange={event => setRoute({ ...route, name: event.target.value })} maxLength={100} required /></label>
            <label>Service date<input type="date" value={route.service_date} onChange={event => setRoute({ ...route, service_date: event.target.value })} required /></label>
          </div>
          {route.stops.map((stop, index) => <fieldset key={index}><legend>Stop {index + 1}</legend><div className="form-grid">
            <label>Address<input value={stop.address} onChange={event => updateStop(index, 'address', event.target.value)} maxLength={240} required /></label>
            <label>Package ID<input value={stop.package} onChange={event => updateStop(index, 'package', event.target.value)} maxLength={64} required /></label>
          </div>{route.stops.length > 1 && <button className="secondary stop-button" type="button" onClick={() => setRoute({ ...route, stops: route.stops.filter((_, position) => position !== index) })}>Remove stop</button>}</fieldset>)}
          <div className="actions">
            <button type="button" className="secondary" disabled={route.stops.length >= 50} onClick={() => setRoute({ ...route, stops: [...route.stops, { address: '', package: '' }] })}>Add stop</button>
            <button disabled={busy}>Save route</button>
            {route.id && <button className="secondary" type="button" onClick={() => setRoute(blankRoute())}>Cancel</button>}
          </div>
        </form>
        <div className="panel"><h2>Route schedule</h2>{routesQuery.isPending && <p role="status">Loading routes…</p>}{!routes.length && !routesQuery.isPending && <p>Plan a route to start the schedule.</p>}
          {routes.map(row => <div className="rowline" key={row.id}>
            <span><strong>{row.name}</strong><small className="activity muted">{row.service_date} · {row.status.replaceAll('_', ' ')} · {row.next_stop}/{row.stops.length} stops {row.driver_name && ' · ' + row.driver_name}</small></span>
            <div className="actions">
              {row.status === 'planned' && <button type="button" onClick={() => setRoute(row)}>Edit route</button>}
              {['planned', 'assigned'].includes(row.status) && <label>Assign driver <select disabled={busy} value={row.driver_id ?? ''} onChange={event => {
                const driverId = event.target.value ? Number(event.target.value) : null;
                perform(() => operationsApi('/routes/' + row.id + '/assignment', { method: 'PUT', body: { driver_id: driverId } }));
              }}><option value="">Unassigned</option>{drivers.filter(person => person.active).map(person => <option value={person.id} key={person.id}>{person.name}</option>)}</select></label>}
            </div>
          </div>)}
        </div>
      </>}
      {view === 'inbox' && <div className="panel"><h2>Driver support inbox</h2>{supportQuery.isPending && <p role="status">Loading support requests…</p>}{!inbox.length && !supportQuery.isPending && <p>No driver questions yet.</p>}
        {inbox.map(message => <article className="support-item" key={message.id}>
          <strong>{message.driver_name} · {message.route_name}</strong><small className="activity muted">{message.status}</small>
          <p>{message.question}</p>{message.answer && <p className="answer">{message.answer}</p>}
          {['queued', 'escalated'].includes(message.status) && <form className="form" onSubmit={event => {
            event.preventDefault();
            perform(() => operationsApi('/support/' + message.id, { method: 'PUT', body: { question: replies[message.id] ?? '' } }));
          }}><label>Reply<textarea value={replies[message.id] ?? ''} maxLength={1000} required onChange={event => setReplies({ ...replies, [message.id]: event.target.value })}/></label><button disabled={busy}>Send reply</button></form>}
        </article>)}
      </div>}
  </>;
}

function DriverInspectionPanel({ data, loading, error, onClose }: {
  data?: DriverInspection;
  loading: boolean;
  error?: unknown;
  onClose: () => void;
}) {
  return <section className="panel" aria-label="Read-only driver inspection">
    <div className="actions"><h2>Read-only driver inspection</h2><button type="button" className="secondary" onClick={onClose}>Close</button></div>
    {loading && <p role="status">Loading driver information…</p>}
    {Boolean(error) && <ErrorBox error={errorMessage(error)}/>}
    {data && <>
      <h3>{data.driver.name}</h3>
      <p>{data.driver.email} · {data.driver.phone || 'No phone'} · {data.driver.age === null ? 'Age not provided' : `Age ${data.driver.age}`}</p>
      <p>{data.driver.active ? 'Active' : 'Inactive'} · SMS {data.driver.sms_opt_in ? 'opted in' : 'not opted in'}</p>
      <h3>Routes</h3>{data.routes.length ? data.routes.map(route =>
        <p key={route.id}>{route.name} · {route.service_date} · {route.status.replaceAll('_', ' ')}</p>) : <p>No routes.</p>}
      <h3>Availability</h3>{data.availability.length ? data.availability.map(row =>
        <p key={row.id}>{row.service_date} · {row.status}{row.starts_at && ` · ${row.starts_at.slice(0, 5)}–${row.ends_at?.slice(0, 5)}`}</p>) : <p>No availability records.</p>}
      <h3>Loading waves</h3>{data.waves.length ? data.waves.map(wave =>
        <p key={wave.id}>{wave.route_name} · {wave.service_date} · {wave.zone} · {wave.starts_at.slice(0, 5)}–{wave.ends_at.slice(0, 5)}</p>) : <p>No wave assignments.</p>}
      <h3>Support history</h3>{data.messages.length ? data.messages.map(message =>
        <article className="support-item" key={message.id}>
          <strong>{message.route_name} · {message.status}</strong><p>{message.question}</p>
          {message.answer && <p className="answer">{message.answer}</p>}
        </article>) : <p>No support requests.</p>}
    </>}
  </section>;
}

export function DriverPortal({ profile }: { profile: AuthProfile }) {
  const queryClient = useQueryClient();
  const [selected, setSelected] = useState('');
  const [question, setQuestion] = useState('');
  const [note, setNote] = useState('');
  const prefix = '/portal/me';
  const routeQuery = useQuery({
    queryKey: ['driver', 'routes', profile.driver_id],
    queryFn: () => operationsApi<DeliveryRoute[]>(prefix + '/routes'),
  });
  const routes = routeQuery.data ?? [];
  const route = routes.find(item => String(item.id) === selected);
  const chatQuery = useQuery({
    queryKey: ['driver', 'chat', profile.driver_id, selected],
    queryFn: () => operationsApi<DriverChatMessage[]>(prefix + '/routes/' + selected + '/chat'),
    enabled: Boolean(selected),
    refetchInterval: 2500,
  });
  const action = useMutation({
    mutationFn: (run: () => Promise<unknown>) => run(),
  });
  const messages = chatQuery.data ?? [];
  const error = action.error ?? routeQuery.error ?? chatQuery.error;
  const busy = action.isPending;

  function call<T>(path: string, method?: string, body?: unknown): Promise<T> {
    return operationsApi<T>(prefix + path, { method, body });
  }

  useEffect(() => {
    if (routes.length && !routes.some(item => String(item.id) === selected)) {
      setSelected(String(routes[0].id));
    }
  }, [routes, selected]);

  function runAction(run: () => Promise<unknown>, after?: () => void) {
    action.reset();
    void action.mutateAsync(run).then(() => after?.()).catch(() => undefined);
  }

  function move(kind: 'start' | 'deliver' | 'attempt') {
    if (!route) return;
    runAction(
      () => operationsApi(prefix + '/routes/' + selected + '/progress', {
        method: 'POST', body: { action: kind, stop: route.next_stop, note },
      }),
      () => {
        setNote('');
        void queryClient.invalidateQueries({ queryKey: ['driver', 'routes', profile.driver_id] });
      },
    );
  }

  return <>
    <Title title="Driver portal" subtitle={`Welcome, ${profile.name}. View your assigned stops, report progress, and get delivery help.`}/>
    <div className="panel"><strong>{profile.email}</strong>{profile.phone && <span> · {profile.phone}</span>}{profile.age !== null && <span> · Age {profile.age}</span>}</div>
    <ErrorBox error={error ? errorMessage(error) : undefined}/>
    <DriverSchedule key={profile.driver_id ?? profile.id} driverId={String(profile.driver_id ?? '')} call={call}/>
    {routeQuery.isPending && <p role="status">Loading assigned routes…</p>}
    {!routeQuery.isPending && !routes.length && <p>No assigned routes.</p>}
    {route && <div className="review-grid">
      <section className="panel form"><h2>Assigned route</h2>
        <label>Route<select value={selected} disabled={busy} onChange={event => { setSelected(event.target.value); setNote(''); action.reset(); }}>
          {routes.map(item => <option key={item.id} value={item.id}>{item.name} · {item.service_date}</option>)}
        </select></label>
        <p>{route.status.replaceAll('_', ' ')} · {route.next_stop}/{route.stops.length} stops processed</p>
        <ol>{route.stops.map((stop, index) => <li key={index}>{stop.address} · {stop.package}{index === route.next_stop ? ' (next)' : ''}</li>)}</ol>
        {route.status === 'assigned' && <button type="button" disabled={busy} onClick={() => move('start')}>Start route</button>}
        {route.status === 'in_progress' && <>
          <label>Stop note<input maxLength={500} value={note} onChange={event => setNote(event.target.value)} /></label>
          <div className="actions"><button type="button" disabled={busy} onClick={() => move('deliver')}>Mark delivered</button>
          <button type="button" className="secondary" disabled={busy || !note.trim()} onClick={() => move('attempt')}>Record unsuccessful attempt</button></div>
        </>}
      </section>
      <section className="panel"><h2>Delivery help</h2><div className="driver-chat" aria-live="polite">
        {chatQuery.isPending && <p role="status">Loading conversation…</p>}
        {!messages.length && !chatQuery.isPending && <p>Ask what to do about a delivery problem, such as a damaged package or an absent recipient.</p>}
        {messages.map(message => <article className="support-item" key={message.id}><strong>{message.question}</strong>
          <p>{message.answer || 'Waiting for a response…'}</p>
          {message.sources?.map(source => <details key={source.document + source.page}><summary>{source.document} · Page {source.page}</summary><p>{source.passage}</p></details>)}
        </article>)}
      </div>
      <form className="form" onSubmit={event => {
        event.preventDefault();
        const asked = question.trim();
        runAction(
          () => operationsApi(prefix + '/routes/' + selected + '/chat', { method: 'POST', body: { question: asked } }),
          () => {
            setQuestion('');
            void queryClient.invalidateQueries({ queryKey: ['driver', 'chat', profile.driver_id, selected] });
          },
        );
      }}><label>Ask a question<textarea value={question} maxLength={1000} required readOnly={busy} onChange={event => setQuestion(event.target.value)} /></label><button disabled={busy || !question.trim()}>Ask for help</button></form>
      </section>
    </div>}
  </>;
}
