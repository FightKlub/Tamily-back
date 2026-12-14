-- Phase 6 review: a finished run closes stages still open (e.g. a Kaggle step whose 'done' line
-- never arrived) so they don't show 'stalled' forever. A killed runner never calls this, so its
-- open stages still turn 'stalled' (brief §9).
create or replace function public.status_finish_run(
  p_run_id bigint, p_state text, p_flagged boolean default false, p_note text default null
) returns void
language sql security invoker set search_path = '' as $$
  update public.status_events
    set status = case when p_state = 'done' then 'done' else 'failed' end,
        ended_at = now(), updated_at = now(),
        note = coalesce(note, 'still open when the run ended')
    where run_id = p_run_id and status in ('running', 'waiting');
  update public.runs set state = p_state, flagged = p_flagged, note = p_note,
    ended_at = now(), heartbeat_at = now(), updated_at = now() where id = p_run_id;
$$;
revoke execute on function public.status_finish_run from public, anon, authenticated;
grant execute on function public.status_finish_run to service_role;
