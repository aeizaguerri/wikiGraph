-- Wikimedia admits three concurrent requests and 200 per minute per compliant
-- client. The governor holds a set of request leases instead of one.
begin;

create table if not exists public.wikimedia_governor_leases (
  request_id uuid primary key,
  owner text not null,
  lease_until timestamptz not null
);

alter table public.wikimedia_governor_state
  drop column if exists in_flight,
  drop column if exists current_request,
  drop column if exists current_owner,
  drop column if exists lease_until,
  drop column if exists starts;

do $$
begin
  revoke all on table public.wikimedia_governor_leases from public;
  if exists (select 1 from pg_roles where rolname = 'anon') then
    revoke all on table public.wikimedia_governor_leases from anon;
  end if;
  if exists (select 1 from pg_roles where rolname = 'authenticated') then
    revoke all on table public.wikimedia_governor_leases from authenticated;
  end if;
  if exists (select 1 from pg_roles where rolname = 'service_role') then
    grant select, insert, update, delete on table public.wikimedia_governor_leases to service_role;
  end if;
end;
$$;

alter table public.wikimedia_governor_leases enable row level security;

do $$
begin
  if exists (select 1 from pg_roles where rolname = 'service_role') then
    drop policy if exists wikigraph_service_role_all on public.wikimedia_governor_leases;
    create policy wikigraph_service_role_all on public.wikimedia_governor_leases
      for all to service_role using (true) with check (true);
  end if;
  if exists (select 1 from pg_roles where rolname = 'anon') then
    drop policy if exists wikigraph_anon_denied on public.wikimedia_governor_leases;
    create policy wikigraph_anon_denied on public.wikimedia_governor_leases
      for all to anon using (false) with check (false);
  end if;
  if exists (select 1 from pg_roles where rolname = 'authenticated') then
    drop policy if exists wikigraph_authenticated_denied on public.wikimedia_governor_leases;
    create policy wikigraph_authenticated_denied on public.wikimedia_governor_leases
      for all to authenticated using (false) with check (false);
  end if;
end;
$$;

create or replace function public.acquire_wikimedia_attempt(
  p_request_id uuid,
  p_owner text
)
returns table (granted boolean, retry_after_seconds double precision, denial_code text)
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  state_row public.wikimedia_governor_state%rowtype;
  run_row public.crawl_runs%rowtype;
  candidate uuid;
  now_at timestamptz := clock_timestamp();
  minute_wait double precision := 0;
  cooldown_wait double precision := 0;
  is_run_owner boolean := false;
begin
  if p_request_id is null or p_owner is null or length(p_owner) = 0 then
    return query select false, 1.0::double precision, 'invalid_request'::text;
    return;
  end if;

  -- UUID owners are durable run IDs; legacy non-UUID owners stay global-only.
  if p_owner ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' then
    select * into run_row from public.crawl_runs where run_id = p_owner;
    if not found then
      return query select false, 1.0::double precision, 'run_quota_unavailable'::text;
      return;
    end if;
    now_at := clock_timestamp();
    if run_row.status <> 'running' then
      return query select false, 1.0::double precision, 'run_not_running'::text;
      return;
    end if;
    if run_row.expires_at <= now_at then
      return query select false, 1.0::double precision, 'run_expired'::text;
      return;
    end if;
    if run_row.owner_token is null or run_row.lease_until is null or run_row.lease_until <= now_at then
      return query select false, 1.0::double precision, 'run_lease_expired'::text;
      return;
    end if;
    is_run_owner := true;
  end if;

  -- Replay identity is scoped to the durable run and checked on its locked row.
  insert into public.wikimedia_governor_queue(request_id, owner)
  values (p_request_id, p_owner)
  on conflict (request_id) do nothing;

  select * into state_row from public.wikimedia_governor_state
    where singleton for update;
  now_at := clock_timestamp();

  -- Lock and revalidate the run after waiting for the global state lock. This
  -- gives every acquisition the same lock order and prevents stale snapshots.
  if is_run_owner then
    select * into run_row from public.crawl_runs where run_id = p_owner for update;
    now_at := clock_timestamp();
    if not found then
      delete from public.wikimedia_governor_queue where request_id = p_request_id;
      return query select false, 1.0::double precision, 'run_quota_unavailable'::text;
      return;
    elsif run_row.status <> 'running' then
      delete from public.wikimedia_governor_queue where request_id = p_request_id;
      return query select false, 1.0::double precision, 'run_not_running'::text;
      return;
    elsif run_row.expires_at <= now_at then
      delete from public.wikimedia_governor_queue where request_id = p_request_id;
      return query select false, 1.0::double precision, 'run_expired'::text;
      return;
    elsif run_row.owner_token is null or run_row.lease_until is null or run_row.lease_until <= now_at then
      delete from public.wikimedia_governor_queue where request_id = p_request_id;
      return query select false, 1.0::double precision, 'run_lease_expired'::text;
      return;
    end if;
    if p_request_id = any(coalesce(run_row.admitted_request_ids, '{}')) then
      delete from public.wikimedia_governor_queue where request_id = p_request_id;
      return query select false, 1.0::double precision, 'request_already_admitted'::text;
      return;
    end if;
  end if;

  delete from public.wikimedia_governor_leases where lease_until <= now_at;
  if (select count(*) from public.wikimedia_governor_leases) >= 3 then
    return query select false, 0.05::double precision, null::text;
    return;
  end if;
  cooldown_wait := extract(epoch from (state_row.cooldown_until - now_at));
  if cooldown_wait > 0 then
    return query select false, cooldown_wait, null::text;
    return;
  end if;
  update public.wikimedia_governor_state
  set attempts = coalesce((select array_agg(value order by value) from unnest(attempts) value
                           where value > now_at - interval '60 seconds'), '{}')
  where singleton returning * into state_row;
  if coalesce(cardinality(state_row.attempts), 0) >= 200 then
    minute_wait := extract(epoch from (state_row.attempts[1] + interval '60 seconds' - now_at));
  end if;
  if minute_wait > 0 then
    return query select false, minute_wait, null::text;
    return;
  end if;
  select request_id into candidate from public.wikimedia_governor_queue q
  where q.owner <> coalesce(state_row.last_owner, '')
     or not exists (select 1 from public.wikimedia_governor_queue other
                    where other.owner <> coalesce(state_row.last_owner, ''))
  order by q.enqueued_at, q.request_id limit 1;
  if candidate is null or candidate <> p_request_id then
    return query select false, 0.05::double precision, null::text;
    return;
  end if;

  if is_run_owner and run_row.attempts_used >= run_row.attempt_quota then
    delete from public.wikimedia_governor_queue where request_id = p_request_id;
    return query select false, 1.0::double precision, 'run_quota_exhausted'::text;
    return;
  end if;

  delete from public.wikimedia_governor_queue where request_id = candidate;
  if is_run_owner then
    update public.crawl_runs
    set attempts_used = attempts_used + 1,
        admitted_request_ids = array_append(admitted_request_ids, p_request_id)
    where run_id = p_owner;
  end if;
  insert into public.wikimedia_governor_leases(request_id, owner, lease_until)
  values (p_request_id, p_owner, now_at + interval '60 seconds')
  on conflict (request_id) do update
    set owner = excluded.owner, lease_until = excluded.lease_until;
  update public.wikimedia_governor_state
  set last_owner = p_owner, attempts = array_append(attempts, now_at)
  where singleton;
  return query select true, 0.0::double precision, null::text;
end;
$$;

create or replace function public.release_wikimedia_attempt(p_request_id uuid)
returns void language plpgsql security definer set search_path = public, pg_temp as $$
begin
  delete from public.wikimedia_governor_leases where request_id = p_request_id;
end;
$$;

do $$
begin
  revoke all on function public.acquire_wikimedia_attempt(uuid, text) from public;
  revoke all on function public.release_wikimedia_attempt(uuid) from public;
  if exists (select 1 from pg_roles where rolname = 'anon') then
    revoke all on function public.acquire_wikimedia_attempt(uuid, text) from anon;
    revoke all on function public.release_wikimedia_attempt(uuid) from anon;
  end if;
  if exists (select 1 from pg_roles where rolname = 'authenticated') then
    revoke all on function public.acquire_wikimedia_attempt(uuid, text) from authenticated;
    revoke all on function public.release_wikimedia_attempt(uuid) from authenticated;
  end if;
  if exists (select 1 from pg_roles where rolname = 'service_role') then
    grant execute on function public.acquire_wikimedia_attempt(uuid, text) to service_role;
    grant execute on function public.release_wikimedia_attempt(uuid) to service_role;
  end if;
end;
$$;

commit;
