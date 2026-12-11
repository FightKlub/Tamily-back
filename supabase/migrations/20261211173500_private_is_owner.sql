-- Move is_owner() out of the API-exposed public schema (advisor 0029): RLS policies can still
-- call it, but nobody can call it through /rest/v1/rpc.
create schema if not exists private;
revoke all on schema private from public, anon;
grant usage on schema private to authenticated;

create function private.is_owner()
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
revoke execute on function private.is_owner() from public, anon;
grant execute on function private.is_owner() to authenticated;

alter policy "owner reads runs" on public.runs
  using ((select private.is_owner()));
alter policy "owner reads status events" on public.status_events
  using ((select private.is_owner()));
alter policy "owner reads shorts" on storage.objects
  using (bucket_id = 'shorts' and (select private.is_owner()));

drop function public.is_owner();
