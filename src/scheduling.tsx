import React, { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { errorMessage } from './api';
import type { AvailabilityRow, DeliveryRoute, Driver, DriverScheduleData, SchedulingData, Wave } from './types';

type OperationsCall = <T>(path: string, method?: string, body?: unknown) => Promise<T>;

interface ScheduleProps {
  drivers: Driver[];
  routes: DeliveryRoute[];
  call: OperationsCall;
}

interface WavePayload {
  service_date: string;
  zone: string;
  starts_at: string;
  ends_at: string;
  capacity: number;
}

interface WaveUpdateResponse {
  wave: Wave;
  sms_queued: number;
}

const today = () => new Date().toLocaleDateString('sv-SE');
const hm = (value: string | null | undefined) => (value || '').slice(0, 5);

function wavePayload(form: HTMLFormElement): WavePayload {
  const fields = new FormData(form);
  return {
    service_date: String(fields.get('service_date') ?? ''),
    zone: String(fields.get('zone') ?? ''),
    starts_at: String(fields.get('starts_at') ?? ''),
    ends_at: String(fields.get('ends_at') ?? ''),
    capacity: Number(fields.get('capacity')),
  };
}

function WaveForm({ initial, title, actionLabel, pending, onSubmit, onCancel }: {
  initial?: Wave;
  title: string;
  actionLabel: string;
  pending: boolean;
  onSubmit: (payload: WavePayload) => void;
  onCancel?: () => void;
}) {
  function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    onSubmit(wavePayload(event.currentTarget));
  }

  return <form className="form wave-editor" onSubmit={submit} aria-label={title}>
    <h3>{title}</h3>
    <label>Service date<input type="date" name="service_date" defaultValue={initial?.service_date ?? today()} required disabled={pending}/></label>
    <label>Loading zone<input name="zone" placeholder="Zone 2" maxLength={50} defaultValue={initial?.zone ?? ''} required disabled={pending}/></label>
    <div className="form-grid">
      <label>Start, depot time<input type="time" name="starts_at" defaultValue={hm(initial?.starts_at)} required disabled={pending}/></label>
      <label>End, depot time<input type="time" name="ends_at" defaultValue={hm(initial?.ends_at)} required disabled={pending}/></label>
    </div>
    <label>Capacity<input type="number" name="capacity" min={1} max={100} defaultValue={initial?.capacity ?? 4} required disabled={pending}/></label>
    <div className="actions">
      <button disabled={pending}>{pending ? 'Saving…' : actionLabel}</button>
      {onCancel && <button type="button" className="secondary" disabled={pending} onClick={onCancel}>Cancel</button>}
    </div>
  </form>;
}

export function ScheduleDesk({ drivers, routes, call }: ScheduleProps) {
  const queryClient = useQueryClient();
  const [selectedDrivers, setSelectedDrivers] = useState<number[]>([]);
  const [selectedWave, setSelectedWave] = useState('');
  const [selectedRoute, setSelectedRoute] = useState('');
  const [editingWave, setEditingWave] = useState<number | null>(null);
  const [createFormKey, setCreateFormKey] = useState(0);
  const [notice, setNotice] = useState('');
  const scheduleQuery = useQuery({
    queryKey: ['operations', 'scheduling'],
    queryFn: () => call<SchedulingData>('/scheduling'),
  });
  const action = useMutation({
    mutationFn: (execute: () => Promise<string>) => execute(),
    onSuccess: message => {
      setNotice(message);
      void queryClient.invalidateQueries({ queryKey: ['operations'] });
    },
  });
  const data = scheduleQuery.data;
  const busy = action.isPending;
  const wave = data?.waves.find(item => String(item.id) === selectedWave);
  const error = scheduleQuery.error ?? action.error;

  function run(execute: () => Promise<string>) {
    setNotice('');
    action.reset();
    void action.mutateAsync(execute).catch(() => undefined);
  }

  return <>
    <div className="actions schedule-refresh"><button type="button" disabled={busy} onClick={() => {
      void queryClient.invalidateQueries({ queryKey: ['operations', 'scheduling'] });
    }}>Refresh schedule</button></div>
    {error && <p className="error" role="alert">{errorMessage(error)}</p>}
    {notice && <p className="notice" role="status">{notice}</p>}
    {scheduleQuery.isPending && <p role="status">Loading schedule…</p>}
    <div className="review-grid">
      <form className="panel form" onSubmit={event => {
        event.preventDefault();
        const serviceDate = String(new FormData(event.currentTarget).get('service_date') ?? '');
        run(async () => {
          const result = await call<{ created: number; sms_queued: number }>('/availability', 'POST', {
            service_date: serviceDate,
            driver_ids: selectedDrivers,
          });
          return `${result.created} availability requests created. ${result.sms_queued} texts queued.`;
        });
      }}>
        <h2>Request driver availability</h2>
        <label>Service date<input type="date" name="service_date" defaultValue={today()} required disabled={busy}/></label>
        {drivers.filter(driver => driver.active).map(driver => <label className="check" key={driver.id}>
          <input type="checkbox" checked={selectedDrivers.includes(driver.id)} disabled={busy} onChange={event => {
            setSelectedDrivers(previous => event.target.checked
              ? [...previous, driver.id]
              : previous.filter(id => id !== driver.id));
          }}/>
          {driver.name}{driver.sms_opt_in ? ' · SMS enabled' : ' · In-app only'}
        </label>)}
        {!drivers.some(driver => driver.active) && <p>Add an active driver to send a request.</p>}
        <button disabled={busy || !selectedDrivers.length}>Request availability</button>
      </form>
      <div className="panel">
        <h2>Create loading wave</h2>
        <WaveForm key={createFormKey} title="New wave details" actionLabel="Create wave" pending={busy}
          onSubmit={payload => run(async () => {
            await call('/waves', 'POST', payload);
            setCreateFormKey(value => value + 1);
            return 'Loading wave created.';
          })}/>
      </div>
    </div>
    <form className="panel form" onSubmit={event => {
      event.preventDefault();
      run(async () => {
        const result = await call<{ sms_queued: boolean }>(`/waves/${selectedWave}/routes/${selectedRoute}`, 'PUT');
        return result.sms_queued
          ? 'Route assigned to the wave. Text queued.'
          : 'Route assigned to the wave. See the Driver Portal for details.';
      });
    }}>
      <h2>Assign a route to a wave</h2>
      <label>Loading wave<select value={selectedWave} disabled={busy} onChange={event => {
        setSelectedWave(event.target.value);
        setSelectedRoute('');
      }} required>
        <option value="">Select a wave</option>{data?.waves.map(item => <option key={item.id} value={item.id}>{item.service_date} · {item.zone} · {hm(item.starts_at)}–{hm(item.ends_at)} · {item.assigned}/{item.capacity}</option>)}
      </select></label>
      <label>Assigned route<select value={selectedRoute} disabled={busy} onChange={event => setSelectedRoute(event.target.value)} required>
        <option value="">Select a route</option>{routes.filter(route => route.status === 'assigned' && route.service_date === wave?.service_date).map(route => <option key={route.id} value={route.id}>{route.name} · {route.driver_name}</option>)}
      </select></label>
      <button disabled={busy || !selectedRoute || !selectedWave}>Assign loading wave</button>
    </form>
    <div className="panel"><h2>Availability responses</h2>
      {data?.availability.length === 0 && <p>No availability requests yet.</p>}
      {data?.availability.map((row: AvailabilityRow) => <div className="rowline" key={row.id}><strong>{row.name} · {row.service_date}</strong><span>{row.status}{row.starts_at && ' · ' + hm(row.starts_at) + '–' + hm(row.ends_at)}</span></div>)}
    </div>
    <div className="panel"><h2>Loading waves</h2>
      {data?.waves.length === 0 && <p>No loading waves yet.</p>}
      <div className="wave-list">
        {data?.waves.map(item => <article className="wave-card" key={item.id}>
          <div className="rowline">
            <span><strong>{item.service_date} · {item.zone}</strong><small className="activity muted">{hm(item.starts_at)}–{hm(item.ends_at)} depot time · {item.assigned}/{item.capacity} assigned</small></span>
            <button type="button" aria-expanded={editingWave === item.id} aria-controls={`wave-editor-${item.id}`}
              onClick={() => setEditingWave(current => current === item.id ? null : item.id)}>
              {editingWave === item.id ? 'Close editor' : 'Edit wave'}
            </button>
          </div>
          <div id={`wave-editor-${item.id}`} hidden={editingWave !== item.id}>
            {editingWave === item.id && <WaveForm key={item.id} initial={item} title={`Edit ${item.zone} wave`} actionLabel="Save changes" pending={busy}
              onSubmit={payload => run(async () => {
                const result = await call<WaveUpdateResponse>(`/waves/${item.id}`, 'PUT', payload);
                setEditingWave(null);
                return `Wave updated.${result.sms_queued ? ` ${result.sms_queued} driver text${result.sms_queued === 1 ? '' : 's'} queued.` : ''}`;
              })}
              onCancel={() => setEditingWave(null)}/>}
          </div>
        </article>)}
      </div>
    </div>
    <div className="panel"><h2>Loading-wave assignments</h2>
      {data?.assignments.length === 0 && <p>No routes assigned to a loading wave yet.</p>}
      {data?.assignments.map(row => {
        const assignedRoute = routes.find(item => item.id === row.route_id);
        const assignedWave = data.waves.find(item => item.id === row.wave_id);
        return <div className="rowline" key={row.route_id}><strong>{assignedRoute?.name ?? 'Route ' + row.route_id} · {assignedRoute?.driver_name ?? 'Driver ' + row.driver_id}</strong><span>{assignedWave ? assignedWave.service_date + ' · ' + assignedWave.zone + ' · ' + hm(assignedWave.starts_at) : 'Wave ' + row.wave_id}</span></div>;
      })}
    </div>
    <div className="panel"><h2>SMS activity</h2>
      {data?.sms.length === 0 && <p>No texts queued. Texts require a consented driver and configured portal URL.</p>}
      {data?.sms.map(row => <div className="rowline" key={row.id}><strong>{row.name} · {row.purpose}</strong><span>{row.status}{row.error_code && ' · ' + row.error_code}</span></div>)}
    </div>
  </>;
}

export function DriverSchedule({ call, driverId }: { call: OperationsCall; driverId: string }) {
  const queryClient = useQueryClient();
  const scheduleQuery = useQuery({
    queryKey: ['driver', 'schedule', driverId],
    queryFn: () => call<DriverScheduleData>('/schedule'),
  });
  const mutation = useMutation({
    mutationFn: ({ id, payload }: {
      id: number;
      payload: { available: boolean; starts_at: string | null; ends_at: string | null };
    }) => call(`/availability/${id}`, 'PUT', payload),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['driver', 'schedule', driverId] }),
  });
  const data = scheduleQuery.data;
  const error = scheduleQuery.error ?? mutation.error;

  function reply(event: React.FormEvent<HTMLFormElement>, row: DriverScheduleData['requests'][number]) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const available = form.get('available') === 'available';
    mutation.mutate({
      id: row.id,
      payload: {
        available,
        starts_at: available ? String(form.get('starts_at') || '') : null,
        ends_at: available ? String(form.get('ends_at') || '') : null,
      },
    });
  }

  return <div className="review-grid">
    <section className="panel"><h2>My availability</h2>
      {error && <p className="error" role="alert">{errorMessage(error)}</p>}
      {scheduleQuery.isPending && <p role="status">Loading availability…</p>}
      {data?.requests.length === 0 && <p>No availability requests yet.</p>}
      {data?.requests.map(row => <form key={row.id + ':' + row.responded_at} className="form support-item" onSubmit={event => reply(event, row)}>
        <strong>{row.service_date} · {row.status}</strong>
        <label>Availability<select name="available" defaultValue={row.status === 'requested' ? 'available' : row.status} disabled={mutation.isPending}>
          <option value="available">Available</option><option value="unavailable">Unavailable</option>
        </select></label>
        <div className="form-grid"><label>From, depot time<input type="time" name="starts_at" defaultValue={hm(row.starts_at)} disabled={mutation.isPending}/></label>
          <label>Until, depot time<input type="time" name="ends_at" defaultValue={hm(row.ends_at)} disabled={mutation.isPending}/></label></div>
        <button disabled={mutation.isPending}>Save availability</button>
      </form>)}
    </section>
    <section className="panel"><h2>My loading waves</h2>
      {data?.waves.length === 0 && <p>No loading waves assigned.</p>}
      {data?.waves.map(wave => <div className="rowline" key={wave.id}><strong>{wave.route_name} · {wave.zone}</strong><span>{wave.service_date} · {hm(wave.starts_at)}–{hm(wave.ends_at)} depot time</span></div>)}
    </section>
  </div>;
}
