-- turngap accounts, saved reports, anonymous usage counts and admin analytics.
-- Run once in the Supabase SQL editor, or with `supabase db push`.
-- Then add the admin email:  insert into private.admin_emails (email) values ('you@example.com');
--
-- Rules this file keeps:
--   * Recordings are never stored, only computed results.
--   * Every table has row-level security; clients write only through the functions below.
--   * Admin is whoever signs in with a confirmed email listed in private.admin_emails.
--     Clients can't read or change that table, and every admin function checks it.

create schema if not exists private;
revoke all on schema private from public;
do $$ begin
  if exists (select 1 from pg_roles where rolname = 'anon') then execute 'revoke all on schema private from anon, authenticated'; end if;
end $$;

-- ---------------------------------------------------------------- tables

create table private.admin_emails (
  email text primary key check (email = lower(btrim(email)) and position('@' in email) > 1)
);

create table public.profiles (
  id           uuid primary key references auth.users (id) on delete cascade,
  email        text not null,
  created_at   timestamptz not null default now(),
  last_seen_at timestamptz,
  disabled     boolean not null default false
);

create table public.reports (
  id          uuid primary key default gen_random_uuid(),
  user_id     uuid not null references auth.users (id) on delete cascade,
  created_at  timestamptz not null default now(),
  file_name   text not null check (char_length(file_name) between 1 and 300),
  source      text not null check (source in ('stereo', 'pair')),
  duration_s  real not null check (duration_s >= 0 and duration_s < 86400),
  turns       integer not null check (turns between 0 and 100000),
  median_ms   real check (median_ms is null or median_ms between -100000 and 100000),
  p90_ms      real check (p90_ms is null or p90_ms between -100000 and 100000),
  verdict     text not null check (verdict in ('Snappy', 'Noticeable', 'Slow', 'Broken', 'No turns')),
  settings    jsonb not null check (jsonb_typeof(settings) = 'object'),
  result      jsonb not null check (jsonb_typeof(result) = 'object')
);
create index reports_user_created on public.reports (user_id, created_at desc);
create index reports_created on public.reports (created_at desc);

create table public.usage_events (
  id          bigint generated always as identity primary key,
  created_at  timestamptz not null default now(),
  user_id     uuid references auth.users (id) on delete set null,
  visitor     text not null check (visitor ~ '^[A-Za-z0-9-]{8,64}$'),
  source      text not null check (source in ('stereo', 'pair', 'sample')),
  duration_s  real check (duration_s is null or (duration_s >= 0 and duration_s < 86400)),
  turns       integer check (turns is null or turns between 0 and 100000),
  median_ms   real check (median_ms is null or median_ms between -100000 and 100000),
  verdict     text check (verdict is null or verdict in ('Snappy', 'Noticeable', 'Slow', 'Broken', 'No turns'))
);
create index usage_events_created on public.usage_events (created_at);
create index usage_events_visitor on public.usage_events (visitor, created_at);
create index usage_events_user on public.usage_events (user_id);

-- ---------------------------------------------------------------- access

alter table public.profiles     enable row level security;
alter table public.reports      enable row level security;
alter table public.usage_events enable row level security;

-- Supabase grants everything on new public tables to anon and authenticated by default. Take it back.
revoke all on public.profiles, public.reports, public.usage_events from public;
do $$ begin
  if exists (select 1 from pg_roles where rolname = 'anon') then
    execute 'revoke all on public.profiles, public.reports, public.usage_events from anon, authenticated';
    execute 'grant select on public.profiles to authenticated';
    execute 'grant select, delete on public.reports to authenticated';
  end if;
end $$;

create policy "read own profile" on public.profiles
  for select to authenticated using (id = (select auth.uid()));
create policy "read own reports" on public.reports
  for select to authenticated using (user_id = (select auth.uid()));
create policy "delete own reports" on public.reports
  for delete to authenticated using (user_id = (select auth.uid()));
-- usage_events: no policies, so no direct client access at all.

-- ---------------------------------------------------------------- helpers

create function private.is_admin_uid(p_uid uuid) returns boolean
language sql stable security definer set search_path = '' as $$
  select coalesce(p_uid is not null and exists (
    select 1
    from auth.users u
    join private.admin_emails a on a.email = lower(u.email)
    where u.id = p_uid
      and u.email_confirmed_at is not null
      and (u.banned_until is null or u.banned_until < now())
  ), false)
$$;

create function private.require_admin() returns void
language plpgsql stable security definer set search_path = '' as $$
begin
  if not private.is_admin_uid(auth.uid()) then
    raise exception 'Only the admin can do this.' using errcode = '42501';
  end if;
end $$;

create function private.require_user() returns uuid
language plpgsql stable security definer set search_path = '' as $$
declare v_uid uuid := auth.uid();
begin
  if v_uid is null then
    raise exception 'Sign in first.' using errcode = '42501';
  end if;
  if exists (select 1 from public.profiles where id = v_uid and disabled) then
    raise exception 'This account has been disabled.' using errcode = '42501';
  end if;
  return v_uid;
end $$;

create function private.num(p jsonb, k text) returns real
language sql immutable set search_path = '' as $$
  select case when jsonb_typeof(p -> k) = 'number' then (p ->> k)::real end
$$;

-- New sign-ups get a profile; email changes follow.
create function private.handle_new_user() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
  insert into public.profiles (id, email, created_at) values (new.id, lower(new.email), coalesce(new.created_at, now()))
  on conflict (id) do nothing;
  return new;
end $$;

create function private.handle_user_email() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
  update public.profiles set email = lower(new.email) where id = new.id;
  return new;
end $$;

create trigger on_auth_user_created after insert on auth.users
  for each row execute function private.handle_new_user();
create trigger on_auth_user_email after update of email on auth.users
  for each row when (old.email is distinct from new.email) execute function private.handle_user_email();

-- Accounts made before this migration.
insert into public.profiles (id, email, created_at)
select id, lower(email), coalesce(created_at, now()) from auth.users where email is not null
on conflict (id) do nothing;

-- ---------------------------------------------------------------- user functions

create function public.is_admin() returns boolean
language sql stable security definer set search_path = '' as $$
  select private.is_admin_uid(auth.uid())
$$;

-- Called when the page loads with a session. Updates last-seen and returns what the page needs.
create function public.me() returns jsonb
language plpgsql security definer set search_path = '' as $$
declare v_uid uuid := auth.uid(); v jsonb;
begin
  if v_uid is null then raise exception 'Sign in first.' using errcode = '42501'; end if;
  update public.profiles set last_seen_at = now() where id = v_uid and not disabled;
  select jsonb_build_object(
    'email', p.email,
    'createdAt', p.created_at,
    'disabled', p.disabled,
    'isAdmin', private.is_admin_uid(v_uid),
    'reports', (select count(*) from public.reports r where r.user_id = v_uid)
  ) into v from public.profiles p where p.id = v_uid;
  return v;
end $$;

create function public.save_report(p jsonb) returns jsonb
language plpgsql security definer set search_path = '' as $$
declare
  v_uid uuid := private.require_user();
  v_result jsonb := p -> 'result';
  v_stats jsonb := p -> 'result' -> 'stats';
  v_row public.reports;
begin
  if jsonb_typeof(p) is distinct from 'object' or jsonb_typeof(v_result) is distinct from 'object'
     or jsonb_typeof(v_stats) is distinct from 'object' then
    raise exception 'That report is incomplete.' using errcode = '22023';
  end if;
  if octet_length(v_result::text) > 2000000 then
    raise exception 'That report is too large to save (over 2 MB).' using errcode = '22023';
  end if;
  if (select count(*) from public.reports where user_id = v_uid and created_at > now() - interval '1 hour') >= 120 then
    raise exception 'Too many reports saved in the last hour. Try again later.' using errcode = '53400';
  end if;
  if (select count(*) from public.reports where user_id = v_uid) >= 5000 then
    raise exception 'You have 5,000 saved reports. Delete some to save more.' using errcode = '53400';
  end if;
  insert into public.reports (user_id, file_name, source, duration_s, turns, median_ms, p90_ms, verdict, settings, result)
  values (
    v_uid,
    left(coalesce(nullif(btrim(p ->> 'fileName'), ''), 'recording'), 300),
    p ->> 'source',
    coalesce(private.num(v_result, 'duration'), 0),
    coalesce(private.num(v_stats, 'turns'), 0)::integer,
    private.num(v_stats, 'medianMs'),
    private.num(v_stats, 'p90Ms'),
    v_result -> 'verdict' ->> 'label',
    coalesce(p -> 'settings', '{}'::jsonb),
    v_result
  ) returning * into v_row;
  return jsonb_build_object('id', v_row.id, 'createdAt', v_row.created_at);
end $$;

create function public.list_reports(p_limit integer default 100) returns jsonb
language plpgsql stable security definer set search_path = '' as $$
declare v_uid uuid := private.require_user();
begin
  return coalesce((
    select jsonb_agg(jsonb_build_object(
      'id', r.id, 'createdAt', r.created_at, 'fileName', r.file_name, 'source', r.source,
      'durationS', r.duration_s, 'turns', r.turns, 'medianMs', r.median_ms, 'p90Ms', r.p90_ms, 'verdict', r.verdict
    ) order by r.created_at desc)
    from (select * from public.reports where user_id = v_uid order by created_at desc
          limit least(greatest(coalesce(p_limit, 100), 1), 500)) r
  ), '[]'::jsonb);
end $$;

create function public.get_report(p_id uuid) returns jsonb
language plpgsql stable security definer set search_path = '' as $$
declare v_uid uuid := private.require_user(); v jsonb;
begin
  select jsonb_build_object('id', id, 'createdAt', created_at, 'fileName', file_name, 'source', source,
                            'settings', settings, 'result', result)
    into v from public.reports where id = p_id and user_id = v_uid;
  if v is null then raise exception 'That report no longer exists.' using errcode = 'P0002'; end if;
  return v;
end $$;

create function public.delete_report(p_id uuid) returns void
language plpgsql security definer set search_path = '' as $$
declare v_uid uuid := private.require_user();
begin
  delete from public.reports where id = p_id and user_id = v_uid;
end $$;

-- Deletes the auth user; profile, reports cascade; usage events keep counts with user_id cleared.
create function public.delete_my_account() returns void
language plpgsql security definer set search_path = '' as $$
declare v_uid uuid := auth.uid();
begin
  if v_uid is null then raise exception 'Sign in first.' using errcode = '42501'; end if;
  delete from auth.users where id = v_uid;
end $$;

-- One row per measurement, guest or signed in. No audio, no file name.
create function public.log_measurement(p jsonb) returns void
language plpgsql security definer set search_path = '' as $$
declare v_visitor text := p ->> 'visitor';
begin
  if jsonb_typeof(p) is distinct from 'object' or v_visitor is null or v_visitor !~ '^[A-Za-z0-9-]{8,64}$' then
    return;
  end if;
  -- Caps against a script flooding the counts: 30 a minute per browser, 3,000 a minute in total.
  if (select count(*) from public.usage_events where visitor = v_visitor and created_at > now() - interval '1 minute') >= 30
     or (select count(*) from public.usage_events where created_at > now() - interval '1 minute') >= 3000 then
    return;
  end if;
  insert into public.usage_events (user_id, visitor, source, duration_s, turns, median_ms, verdict)
  values (
    auth.uid(), v_visitor,
    case when p ->> 'source' in ('stereo', 'pair', 'sample') then p ->> 'source' else 'stereo' end,
    least(greatest(private.num(p, 'durationS'), 0), 86399),
    least(greatest(private.num(p, 'turns'), 0), 100000)::integer,
    least(greatest(private.num(p, 'medianMs'), -100000), 100000),
    case when p ->> 'verdict' in ('Snappy', 'Noticeable', 'Slow', 'Broken', 'No turns') then p ->> 'verdict' end
  );
end $$;

-- ---------------------------------------------------------------- admin functions

create function public.admin_overview(p_days integer default 30) returns jsonb
language plpgsql stable security definer set search_path = '' as $$
declare
  v_days integer := case when p_days in (7, 30, 90) then p_days else 30 end;
  v_from timestamptz := date_trunc('day', now() at time zone 'utc') at time zone 'utc' - make_interval(days => v_days - 1);
begin
  perform private.require_admin();
  return jsonb_build_object(
    'days', v_days,
    'from', v_from,
    'users', (select count(*) from public.profiles),
    'newUsers', (select count(*) from public.profiles where created_at >= v_from),
    'activeUsers7d', (select count(*) from public.profiles where last_seen_at >= now() - interval '7 days'),
    'disabledUsers', (select count(*) from public.profiles where disabled),
    'reports', (select count(*) from public.reports),
    'reportsInPeriod', (select count(*) from public.reports where created_at >= v_from),
    'callsMeasured', (select count(*) from public.usage_events where created_at >= v_from and source <> 'sample'),
    'guestCalls', (select count(*) from public.usage_events where created_at >= v_from and source <> 'sample' and user_id is null),
    'sampleRuns', (select count(*) from public.usage_events where created_at >= v_from and source = 'sample'),
    'visitors', (select count(distinct visitor) from public.usage_events where created_at >= v_from),
    'medianOfMedians', (select percentile_cont(0.5) within group (order by median_ms)
                        from public.usage_events where created_at >= v_from and source <> 'sample' and median_ms is not null),
    'daily', (
      select jsonb_agg(jsonb_build_object(
        'day', to_char(d.day, 'YYYY-MM-DD'),
        'signups', (select count(*) from public.profiles p where p.created_at >= d.day and p.created_at < d.day + interval '1 day'),
        'signedIn', (select count(*) from public.usage_events e where e.created_at >= d.day and e.created_at < d.day + interval '1 day' and e.source <> 'sample' and e.user_id is not null),
        'guest', (select count(*) from public.usage_events e where e.created_at >= d.day and e.created_at < d.day + interval '1 day' and e.source <> 'sample' and e.user_id is null),
        'samples', (select count(*) from public.usage_events e where e.created_at >= d.day and e.created_at < d.day + interval '1 day' and e.source = 'sample')
      ) order by d.day)
      from generate_series(v_from, v_from + make_interval(days => v_days - 1), interval '1 day') as d(day)
    ),
    'verdicts', (
      select jsonb_object_agg(v.label, coalesce(c.n, 0))
      from unnest(array['Snappy', 'Noticeable', 'Slow', 'Broken', 'No turns']) as v(label)
      left join (select verdict, count(*) n from public.usage_events
                 where created_at >= v_from and source <> 'sample' group by verdict) c on c.verdict = v.label
    ),
    'histogram', (
      select jsonb_agg(jsonb_build_object('from', b.lo, 'to', b.hi, 'count',
        (select count(*) from public.usage_events e where e.created_at >= v_from and e.source <> 'sample'
           and e.median_ms >= b.lo and (b.hi is null or e.median_ms < b.hi))) order by b.lo)
      from (values (0, 400), (400, 700), (700, 1000), (1000, 1200), (1200, 1600), (1600, 2000), (2000, 3000), (3000, null))
           as b(lo, hi)
    ),
    'sources', jsonb_build_object(
      'stereo', (select count(*) from public.usage_events where created_at >= v_from and source = 'stereo'),
      'pair',   (select count(*) from public.usage_events where created_at >= v_from and source = 'pair')
    )
  );
end $$;

create function public.admin_users(p_search text default null, p_limit integer default 25, p_offset integer default 0) returns jsonb
language plpgsql stable security definer set search_path = '' as $$
declare
  v_q text := nullif(btrim(lower(coalesce(p_search, ''))), '');
  v_limit integer := least(greatest(coalesce(p_limit, 25), 1), 200);
  v_offset integer := greatest(coalesce(p_offset, 0), 0);
begin
  perform private.require_admin();
  return jsonb_build_object(
    'total', (select count(*) from public.profiles p where v_q is null or strpos(p.email, v_q) > 0),
    'rows', coalesce((
      select jsonb_agg(jsonb_build_object(
        'id', x.id, 'email', x.email, 'createdAt', x.created_at, 'lastSeenAt', x.last_seen_at,
        'lastSignInAt', x.last_sign_in_at, 'confirmed', x.confirmed, 'disabled', x.disabled,
        'isAdmin', x.is_admin, 'reports', x.reports, 'measurements', x.measurements
      ) order by x.created_at desc)
      from (
        select p.id, p.email, p.created_at, p.last_seen_at, p.disabled,
               u.last_sign_in_at, u.email_confirmed_at is not null as confirmed,
               private.is_admin_uid(p.id) as is_admin,
               (select count(*) from public.reports r where r.user_id = p.id) as reports,
               (select count(*) from public.usage_events e where e.user_id = p.id) as measurements
        from public.profiles p join auth.users u on u.id = p.id
        where v_q is null or strpos(p.email, v_q) > 0
        order by p.created_at desc
        limit v_limit offset v_offset
      ) x
    ), '[]'::jsonb)
  );
end $$;

create function public.admin_recent_reports(p_limit integer default 10) returns jsonb
language plpgsql stable security definer set search_path = '' as $$
begin
  perform private.require_admin();
  return coalesce((
    select jsonb_agg(jsonb_build_object(
      'id', r.id, 'createdAt', r.created_at, 'email', p.email, 'fileName', r.file_name,
      'turns', r.turns, 'medianMs', r.median_ms, 'verdict', r.verdict
    ) order by r.created_at desc)
    from (select * from public.reports order by created_at desc limit least(greatest(coalesce(p_limit, 10), 1), 100)) r
    join public.profiles p on p.id = r.user_id
  ), '[]'::jsonb);
end $$;

create function public.admin_set_disabled(p_user uuid, p_disabled boolean) returns jsonb
language plpgsql security definer set search_path = '' as $$
begin
  perform private.require_admin();
  if p_user = auth.uid() then
    raise exception 'You can''t disable your own account.' using errcode = '22023';
  end if;
  if private.is_admin_uid(p_user) then
    raise exception 'Remove this email from the admin list before disabling it.' using errcode = '22023';
  end if;
  update public.profiles set disabled = coalesce(p_disabled, false) where id = p_user;
  if not found then raise exception 'That user no longer exists.' using errcode = 'P0002'; end if;
  -- banned_until makes Supabase Auth refuse sign-in and token refresh.
  update auth.users set banned_until = case when p_disabled then 'infinity'::timestamptz end where id = p_user;
  return jsonb_build_object('id', p_user, 'disabled', coalesce(p_disabled, false));
end $$;

create function public.admin_delete_user(p_user uuid) returns void
language plpgsql security definer set search_path = '' as $$
begin
  perform private.require_admin();
  if p_user = auth.uid() then
    raise exception 'You can''t delete your own account from here.' using errcode = '22023';
  end if;
  if private.is_admin_uid(p_user) then
    raise exception 'Remove this email from the admin list before deleting it.' using errcode = '22023';
  end if;
  delete from auth.users where id = p_user;
  if not found then raise exception 'That user no longer exists.' using errcode = 'P0002'; end if;
end $$;

-- ---------------------------------------------------------------- function grants

revoke all on all functions in schema private from public;
revoke execute on function
  public.is_admin(), public.me(), public.save_report(jsonb), public.list_reports(integer), public.get_report(uuid),
  public.delete_report(uuid), public.delete_my_account(), public.log_measurement(jsonb),
  public.admin_overview(integer), public.admin_users(text, integer, integer), public.admin_recent_reports(integer),
  public.admin_set_disabled(uuid, boolean), public.admin_delete_user(uuid)
from public;

do $$ begin
  if exists (select 1 from pg_roles where rolname = 'anon') then
    -- Supabase's default privileges grant new functions to anon and authenticated; start from nothing.
    execute 'revoke all on all functions in schema private from anon, authenticated';
    execute 'revoke execute on function public.is_admin(), public.me(), public.save_report(jsonb), public.list_reports(integer),
             public.get_report(uuid), public.delete_report(uuid), public.delete_my_account(), public.log_measurement(jsonb),
             public.admin_overview(integer), public.admin_users(text, integer, integer), public.admin_recent_reports(integer),
             public.admin_set_disabled(uuid, boolean), public.admin_delete_user(uuid) from anon, authenticated';
    execute 'grant execute on function public.log_measurement(jsonb) to anon, authenticated';
    execute 'grant execute on function public.is_admin(), public.me(), public.save_report(jsonb), public.list_reports(integer),
             public.get_report(uuid), public.delete_report(uuid), public.delete_my_account(),
             public.admin_overview(integer), public.admin_users(text, integer, integer), public.admin_recent_reports(integer),
             public.admin_set_disabled(uuid, boolean), public.admin_delete_user(uuid) to authenticated';
  end if;
end $$;
