-- Tamily Phase 6: status store (brief §9). Owner decisions 2026-12-14: refills are runs of kind
-- 'refill'; 'stalled' is computed when read (heartbeat older than 3 min); keep 30 days.
-- Writes go only through the functions below, callable with the secret key (service_role) only;
-- the database clock sets heartbeat times (no runner clock skew).

-- ---------------------------------------------------------------- runs
alter table public.runs
  add column kind text not null default 'short' check (kind in ('short', 'refill')),
  add column run_key text unique,                    -- the runner's id, e.g. 2099-01-01-061024
  add column mode text,                              -- create | rerender | fresh (shorts)
  add column started_at timestamptz,
  add column ended_at timestamptz,
  add column heartbeat_at timestamptz,
  add column note text,
  alter column entry_date drop not null;            -- refills have no entry

-- ---------------------------------------------------------------- status events (1 row per attempt)
alter table public.status_events
  add column attempt int not null default 1,
  add column note text,
  add column cause text,
  add column fix text,
  add column updated_at timestamptz not null default now(),
  add constraint status_events_attempt_key unique (run_id, stage, attempt);

-- ---------------------------------------------------------------- read views (owner via RLS)
create view public.run_status with (security_invoker = true) as
select r.*,
  case when r.state in ('running', 'waiting')
        and coalesce(r.heartbeat_at, r.started_at, r.created_at) < now() - interval '3 minutes'
       then 'stalled' else r.state end as shown_state,
  extract(epoch from coalesce(r.ended_at, now()) - coalesce(r.started_at, r.created_at))
    as duration_s
from public.runs r;

create view public.stage_status with (security_invoker = true) as
select e.*,
  case when e.status in ('running', 'waiting')
        and coalesce(e.heartbeat_at, e.updated_at) < now() - interval '3 minutes'
       then 'stalled' else e.status end as shown_status,
  extract(epoch from coalesce(e.ended_at, now()) - e.started_at) as duration_s
from public.status_events e;

revoke all on public.run_status, public.stage_status from anon;
grant select on public.run_status, public.stage_status to authenticated;

-- ---------------------------------------------------------------- write functions (secret key)
create function public.status_start_run(
  p_run_key text, p_kind text, p_entry_date date default null, p_mode text default null,
  p_config_sha text default null, p_actions_url text default null
) returns bigint
language sql security invoker set search_path = '' as $$
  insert into public.runs (run_key, kind, entry_date, mode, config_sha, actions_url, state,
                           started_at, heartbeat_at)
  values (p_run_key, p_kind, p_entry_date, p_mode, p_config_sha, p_actions_url, 'running',
          now(), now())
  on conflict (run_key) do update set state = 'running', heartbeat_at = now(), ended_at = null
  returning id;
$$;

-- running -> a new attempt row; any other status updates the latest open attempt (else a new row)
create function public.status_event(
  p_run_id bigint, p_group text, p_stage text, p_status text,
  p_started timestamptz default null, p_ended timestamptz default null,
  p_error text default null, p_log_tail text default null, p_log_url text default null,
  p_note text default null, p_cause text default null, p_fix text default null
) returns int
language plpgsql security invoker set search_path = '' as $$
declare
  v_attempt int;
  v_open boolean;
begin
  select attempt, status in ('running', 'waiting') into v_attempt, v_open
    from public.status_events where run_id = p_run_id and stage = p_stage
    order by attempt desc limit 1;
  if v_attempt is null or p_status = 'running' or not v_open then
    v_attempt := coalesce(v_attempt, 0) + 1;
    insert into public.status_events (run_id, stage_group, stage, attempt, status, started_at,
      ended_at, heartbeat_at, error, log_tail, log_url, note, cause, fix)
    values (p_run_id, p_group, p_stage, v_attempt, p_status, coalesce(p_started, now()),
      p_ended, now(), p_error, p_log_tail, p_log_url, p_note, p_cause, p_fix);
  else
    update public.status_events set status = p_status,
      started_at = coalesce(started_at, p_started), ended_at = p_ended, heartbeat_at = now(),
      error = p_error, log_tail = p_log_tail, log_url = coalesce(p_log_url, log_url),
      note = coalesce(p_note, note), cause = p_cause, fix = p_fix, updated_at = now()
    where run_id = p_run_id and stage = p_stage and attempt = v_attempt;
  end if;
  update public.runs set heartbeat_at = now(), updated_at = now() where id = p_run_id;
  return v_attempt;
end;
$$;

create function public.status_beat(p_run_id bigint) returns void
language sql security invoker set search_path = '' as $$
  update public.runs set heartbeat_at = now() where id = p_run_id;
  update public.status_events set heartbeat_at = now()
    where run_id = p_run_id and status in ('running', 'waiting');
$$;

create function public.status_finish_run(
  p_run_id bigint, p_state text, p_flagged boolean default false, p_note text default null
) returns void
language sql security invoker set search_path = '' as $$
  update public.runs set state = p_state, flagged = p_flagged, note = p_note,
    ended_at = now(), heartbeat_at = now(), updated_at = now() where id = p_run_id;
$$;

create function public.status_cleanup(p_days int default 30) returns int
language sql security invoker set search_path = '' as $$
  with gone as (
    delete from public.runs where created_at < now() - make_interval(days => p_days) returning 1
  ) select count(*)::int from gone;
$$;

revoke execute on function public.status_start_run, public.status_event, public.status_beat,
  public.status_finish_run, public.status_cleanup from public, anon, authenticated;
grant execute on function public.status_start_run, public.status_event, public.status_beat,
  public.status_finish_run, public.status_cleanup to service_role;
