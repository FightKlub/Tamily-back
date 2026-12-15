-- Tamily Phase 7: job queue (owner 2026-12-14). The website's Create / Re-render / Regenerate /
-- Retry insert a job through the Edge Function; a worker (the owner's PC now, GitHub Actions
-- later) claims one at a time. Writes: secret key only. Reads: the owner only (RLS).
create table public.jobs (
  id bigint generated always as identity primary key,
  entry_date date not null,
  mode text not null default 'create' check (mode in ('create', 'rerender', 'fresh')),
  retry_from text,                                   -- failed stage, when this is a Retry
  simulate text check (simulate is null or entry_date = date '2099-01-01'),  -- tests only
  state text not null default 'queued' check (state in ('queued', 'claimed', 'done', 'failed')),
  run_key text unique,                               -- = runs.run_key, set when claimed
  worker text,
  error text,
  created_at timestamptz not null default now(),
  claimed_at timestamptz,
  ended_at timestamptz
);
create unique index jobs_one_claimed on public.jobs ((true)) where state = 'claimed';
create unique index jobs_one_queued_per_date on public.jobs (entry_date) where state = 'queued';

create table public.workers (
  name text primary key,
  seen_at timestamptz not null default now()
);

alter table public.jobs enable row level security;
alter table public.workers enable row level security;
create policy "owner reads jobs" on public.jobs
  for select to authenticated using ((select private.is_owner()));
create policy "owner reads workers" on public.workers
  for select to authenticated using ((select private.is_owner()));
revoke all on public.jobs, public.workers from anon, authenticated;
grant select on public.jobs, public.workers to authenticated;

-- one poll: 'I am here' + the oldest queued job, only when no other job is running
create function public.job_claim(p_worker text) returns setof public.jobs
language plpgsql security invoker set search_path = '' as $$
begin
  perform pg_advisory_xact_lock(hashtext('tamily.job_claim'));
  insert into public.workers (name) values (p_worker)
    on conflict (name) do update set seen_at = now();
  if exists (select 1 from public.jobs where state = 'claimed') then
    return;
  end if;
  return query
    update public.jobs j set state = 'claimed', worker = p_worker, claimed_at = now(),
      run_key = 'job-' || j.id
    where j.id = (select id from public.jobs where state = 'queued' order by id limit 1)
    returning j.*;
end;
$$;

create function public.worker_beat(p_worker text) returns void
language sql security invoker set search_path = '' as $$
  insert into public.workers (name) values (p_worker)
    on conflict (name) do update set seen_at = now();
$$;

create function public.job_finish(p_id bigint, p_state text, p_error text default null)
returns void language sql security invoker set search_path = '' as $$
  update public.jobs set state = p_state, error = p_error, ended_at = now()
    where id = p_id and state = 'claimed';
$$;

-- worker start: a job this worker left claimed (crash, PC switched off) is closed as failed
create function public.job_recover(p_worker text) returns int
language sql security invoker set search_path = '' as $$
  with lost as (
    update public.jobs set state = 'failed', ended_at = now(),
      error = 'the worker stopped in the middle of this job'
    where state = 'claimed' and worker = p_worker returning 1
  ) select count(*)::int from lost;
$$;

revoke execute on function public.job_claim, public.worker_beat, public.job_finish,
  public.job_recover from public, anon, authenticated;
grant execute on function public.job_claim, public.worker_beat, public.job_finish,
  public.job_recover to service_role;
