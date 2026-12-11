-- Tamily Phase 0: owner record, runs + status events (brief §9), private Storage bucket.
-- Security model (brief §11): only the owner's account can read; nobody writes through the
-- public API. GitHub Actions / Edge Functions write with the secret (service role) key, which
-- bypasses RLS.

-- ---------------------------------------------------------------- owner
create table public.app_owner (
  singleton boolean primary key default true check (singleton),  -- at most one row
  user_id uuid not null unique references auth.users (id) on delete cascade,
  created_at timestamptz not null default now()
);
comment on table public.app_owner is 'The one account allowed to use Tamily. Set by migration only.';
alter table public.app_owner enable row level security;
-- no policies: not readable or writable through the API at all

create function public.is_owner()
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists (
    select 1 from public.app_owner o where o.user_id = (select auth.uid())
  );
$$;
revoke execute on function public.is_owner() from public, anon;
grant execute on function public.is_owner() to authenticated;

-- ---------------------------------------------------------------- runs
create table public.runs (
  id bigint generated always as identity primary key,
  entry_date date not null,
  state text not null default 'waiting'
    check (state in ('waiting', 'running', 'done', 'failed', 'stalled')),
  flagged boolean not null default false,          -- human review needed (brief §6.2)
  config_sha text,                                 -- pinned commit of Tamily-back
  actions_url text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create index runs_entry_date_idx on public.runs (entry_date);

-- ---------------------------------------------------------------- status events
create table public.status_events (
  id bigint generated always as identity primary key,
  run_id bigint not null references public.runs (id) on delete cascade,
  stage_group text not null check (stage_group in ('plan', 'assets', 'build')),
  stage text not null,
  status text not null
    check (status in ('done', 'running', 'fallback', 'failed', 'stalled', 'waiting')),
  started_at timestamptz,
  ended_at timestamptz,
  heartbeat_at timestamptz,
  error text,
  log_tail text,
  log_url text,
  created_at timestamptz not null default now()
);
create index status_events_run_id_idx on public.status_events (run_id, created_at);

-- ---------------------------------------------------------------- RLS: owner reads only
alter table public.runs enable row level security;
alter table public.status_events enable row level security;

create policy "owner reads runs" on public.runs
  for select to authenticated using ((select public.is_owner()));
create policy "owner reads status events" on public.status_events
  for select to authenticated using ((select public.is_owner()));

-- belt and braces: the public API roles can never write these tables
revoke insert, update, delete, truncate on public.app_owner, public.runs, public.status_events
  from anon, authenticated;
revoke select on public.app_owner from anon, authenticated;

-- ---------------------------------------------------------------- Storage: private bucket
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values (
  'shorts', 'shorts', false, 52428800,  -- 50 MB per file (free plan limit)
  array['audio/mpeg', 'audio/wav', 'audio/x-wav', 'video/mp4', 'text/plain']
);

create policy "owner reads shorts" on storage.objects
  for select to authenticated
  using (bucket_id = 'shorts' and (select public.is_owner()));
-- no insert/update/delete policies: only the secret key (Actions, Edge Function) writes/deletes
