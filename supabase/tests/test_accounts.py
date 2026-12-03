"""Security and behaviour tests for supabase/migrations against real Postgres.

Needs the local database:  dev/db.sh reset   (TG_DSN overrides the connection string)
Every test runs inside a transaction that is rolled back, so tests don't affect each other.
"""

import json
import os
import uuid

import psycopg
import pytest
from psycopg import errors

DSN = os.environ.get("TG_DSN", "host=127.0.0.1 port=54329 user=postgres dbname=turngap")


@pytest.fixture
def db():
    try:
        conn = psycopg.connect(DSN, autocommit=False)
    except psycopg.OperationalError as e:  # pragma: no cover
        pytest.skip(f"local database not running ({e}); run dev/db.sh reset")
    # Start each test from an empty database; the rollback below restores whatever was there.
    conn.execute("delete from public.usage_events; delete from auth.users; delete from private.admin_emails")
    yield conn
    conn.rollback()
    conn.close()


def new_user(db, email, confirmed=True):
    uid = uuid.uuid4()
    with db.cursor() as c:
        c.execute("reset role")
        c.execute(
            "insert into auth.users (id, email, encrypted_password, email_confirmed_at) values (%s, %s, crypt('pw', gen_salt('bf', 4)), %s)",
            (uid, email, "now()" if confirmed else None),
        )
    return uid


def make_admin(db, email):
    with db.cursor() as c:
        c.execute("reset role")
        c.execute("insert into private.admin_emails (email) values (%s)", (email,))


def act(db, uid=None):
    """Switch the session to how PostgREST runs a request: anon, or authenticated with JWT claims."""
    with db.cursor() as c:
        c.execute("reset role")
        if uid is None:
            c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps({"role": "anon"}),))
            c.execute("set local role anon")
        else:
            c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps({"sub": str(uid), "role": "authenticated"}),))
            c.execute("set local role authenticated")


def q(db, sql, *args):
    with db.cursor() as c:
        c.execute(sql, args)
        return c.fetchone()[0] if c.description else None


def fails(db, sql, *args, exc=errors.InsufficientPrivilege):
    db.execute("savepoint s")
    with pytest.raises(exc):
        q(db, sql, *args)
    db.execute("rollback to savepoint s")


REPORT = {
    "fileName": "call.wav",
    "source": "stereo",
    "settings": {"marginDb": 15},
    "result": {
        "duration": 42.5,
        "stats": {"turns": 7, "medianMs": 890.0, "p90Ms": 1400.0},
        "verdict": {"label": "Noticeable"},
        "turns": [{"index": 1, "gapMs": 890}],
        "callerSegments": [],
        "agentSegments": [],
    },
}


# ------------------------------------------------------------- structure


def test_every_public_table_has_rls(db):
    rows = db.execute(
        "select relname from pg_class where relnamespace = 'public'::regnamespace and relkind = 'r' and not relrowsecurity"
    ).fetchall()
    assert rows == []


def test_security_definer_functions_pin_search_path(db):
    rows = db.execute(
        """select p.oid::regprocedure::text from pg_proc p
           where p.pronamespace in ('public'::regnamespace, 'private'::regnamespace) and p.prosecdef
             and not exists (select 1 from unnest(coalesce(p.proconfig, '{}')) s where s like 'search_path=%')"""
    ).fetchall()
    assert rows == []


def test_signup_creates_profile(db):
    uid = new_user(db, "New@Example.com")
    assert q(db, "select email from public.profiles where id = %s", uid) == "new@example.com"


# ------------------------------------------------------------- anon


def test_anon_cannot_read_or_write_tables(db):
    uid = new_user(db, "a@example.com")
    act(db, uid)
    q(db, "select public.save_report(%s)", json.dumps(REPORT))
    act(db)
    for table in ("public.profiles", "public.reports", "public.usage_events"):
        fails(db, f"select count(*) from {table}")
    fails(db, "insert into public.reports (user_id, file_name, source, duration_s, turns, verdict, settings, result) values (%s,'x','stereo',1,1,'Slow','{}','{}')", uid)


def test_anon_cannot_call_user_or_admin_functions(db):
    act(db)
    for fn in ("public.me()", "public.is_admin()", "public.list_reports()", "public.admin_overview(30)", "public.admin_users()"):
        fails(db, f"select {fn}")


def test_anon_can_log_measurements_with_rate_cap(db):
    act(db)
    for _ in range(35):
        q(db, "select public.log_measurement(%s)", json.dumps({"visitor": "visitor-123", "source": "stereo", "turns": 4, "medianMs": 700, "verdict": "Noticeable"}))
    q(db, "select public.log_measurement(%s)", json.dumps({"visitor": "bad id!", "source": "stereo"}))
    q(db, "select public.log_measurement(%s)", json.dumps({"visitor": "visitor-456", "source": "evil", "verdict": "Hacked", "turns": 10**9}))
    db.execute("reset role")
    assert q(db, "select count(*) from public.usage_events where visitor = 'visitor-123'") == 30
    assert q(db, "select count(*) from public.usage_events where visitor like 'bad%%'") == 0
    row = db.execute("select source, verdict, turns, user_id from public.usage_events where visitor = 'visitor-456'").fetchone()
    assert row == ("stereo", None, 100000, None)


# ------------------------------------------------------------- users


def test_user_reports_are_private(db):
    alice, bob = new_user(db, "alice@example.com"), new_user(db, "bob@example.com")
    act(db, alice)
    rid = q(db, "select public.save_report(%s) ->> 'id'", json.dumps(REPORT))
    listed = q(db, "select public.list_reports()")
    assert [r["fileName"] for r in listed] == ["call.wav"] and listed[0]["medianMs"] == 890
    assert q(db, "select public.get_report(%s) -> 'result' -> 'stats' ->> 'turns'", rid) == "7"

    act(db, bob)
    assert q(db, "select public.list_reports()") == []
    assert q(db, "select count(*) from public.reports") == 0  # RLS hides alice's row
    fails(db, "select public.get_report(%s)", rid, exc=errors.NoDataFound)
    q(db, "select public.delete_report(%s)", rid)  # no effect on someone else's report
    q(db, "delete from public.reports where id = %s", rid)
    db.execute("reset role")
    assert q(db, "select count(*) from public.reports") == 1

    act(db, alice)
    q(db, "select public.delete_report(%s)", rid)
    assert q(db, "select public.list_reports()") == []


def test_user_cannot_write_tables_directly_or_touch_private(db):
    alice = new_user(db, "alice@example.com")
    act(db, alice)
    fails(db, "insert into public.reports (user_id, file_name, source, duration_s, turns, verdict, settings, result) values (%s,'x','stereo',1,1,'Slow','{}','{}')", alice)
    fails(db, "update public.profiles set disabled = false where id = %s", alice)
    fails(db, "insert into public.usage_events (visitor, source) values ('abcdefgh', 'stereo')")
    fails(db, "select * from private.admin_emails")
    fails(db, "insert into private.admin_emails values ('alice@example.com')")
    fails(db, "select private.is_admin_uid(%s)", alice)


def test_save_report_validates(db):
    alice = new_user(db, "alice@example.com")
    act(db, alice)
    fails(db, "select public.save_report(%s)", json.dumps({"fileName": "x"}), exc=errors.InvalidParameterValue)
    bad = json.loads(json.dumps(REPORT)); bad["source"] = "sample"
    fails(db, "select public.save_report(%s)", json.dumps(bad), exc=errors.CheckViolation)
    bad = json.loads(json.dumps(REPORT)); bad["result"]["verdict"]["label"] = "<script>"
    fails(db, "select public.save_report(%s)", json.dumps(bad), exc=errors.CheckViolation)


def test_me_updates_last_seen(db):
    alice = new_user(db, "alice@example.com")
    act(db, alice)
    me = q(db, "select public.me()")
    assert me["email"] == "alice@example.com" and me["isAdmin"] is False and me["reports"] == 0
    db.execute("reset role")
    assert q(db, "select last_seen_at is not null from public.profiles where id = %s", alice)


def test_delete_my_account_cascades(db):
    alice = new_user(db, "alice@example.com")
    act(db, alice)
    q(db, "select public.save_report(%s)", json.dumps(REPORT))
    q(db, "select public.log_measurement(%s)", json.dumps({"visitor": "visitor-alice", "source": "stereo"}))
    q(db, "select public.delete_my_account()")
    db.execute("reset role")
    assert q(db, "select count(*) from auth.users where id = %s", alice) == 0
    assert q(db, "select count(*) from public.reports") == 0
    assert q(db, "select user_id from public.usage_events where visitor = 'visitor-alice'") is None


# ------------------------------------------------------------- admin


def test_admin_requires_listed_confirmed_unbanned_email(db):
    make_admin(db, "boss@example.com")
    boss = new_user(db, "Boss@Example.com")
    imposter = new_user(db, "imposter@example.com")
    act(db, boss)
    assert q(db, "select public.is_admin()") is True
    act(db, imposter)
    assert q(db, "select public.is_admin()") is False
    fails(db, "select public.admin_overview(30)")
    fails(db, "select public.admin_users()")
    fails(db, "select public.admin_set_disabled(%s, true)", boss)
    fails(db, "select public.admin_delete_user(%s)", boss)


def test_unconfirmed_admin_email_is_not_admin(db):
    make_admin(db, "boss@example.com")
    squatter = new_user(db, "boss@example.com", confirmed=False)
    act(db, squatter)
    assert q(db, "select public.is_admin()") is False
    fails(db, "select public.admin_overview(7)")


def test_admin_overview_counts(db):
    make_admin(db, "boss@example.com")
    boss = new_user(db, "boss@example.com")
    alice = new_user(db, "alice@example.com")
    act(db, alice)
    q(db, "select public.save_report(%s)", json.dumps(REPORT))
    q(db, "select public.log_measurement(%s)", json.dumps({"visitor": "visitor-alice", "source": "stereo", "turns": 7, "medianMs": 890, "verdict": "Noticeable"}))
    act(db)
    q(db, "select public.log_measurement(%s)", json.dumps({"visitor": "visitor-guest", "source": "pair", "turns": 3, "medianMs": 2400, "verdict": "Broken"}))
    q(db, "select public.log_measurement(%s)", json.dumps({"visitor": "visitor-guest", "source": "sample", "turns": 7, "medianMs": 900, "verdict": "Noticeable"}))
    act(db, boss)
    o = q(db, "select public.admin_overview(7)")
    assert o["days"] == 7 and len(o["daily"]) == 7
    assert (o["users"], o["newUsers"], o["reports"]) == (2, 2, 1)
    assert (o["callsMeasured"], o["guestCalls"], o["sampleRuns"], o["visitors"]) == (2, 1, 1, 2)
    assert o["verdicts"] == {"Snappy": 0, "Noticeable": 1, "Slow": 0, "Broken": 1, "No turns": 0}
    assert sum(b["count"] for b in o["histogram"]) == 2
    today = o["daily"][-1]
    assert (today["signups"], today["signedIn"], today["guest"], today["samples"]) == (2, 1, 1, 1)
    assert q(db, "select public.admin_overview(13) ->> 'days'") == "30"

    users = q(db, "select public.admin_users('ALICE')")
    assert users["total"] == 1 and users["rows"][0]["reports"] == 1 and users["rows"][0]["measurements"] == 1
    recent = q(db, "select public.admin_recent_reports(5)")
    assert recent[0]["email"] == "alice@example.com"


def test_admin_disable_bans_and_blocks_saving(db):
    make_admin(db, "boss@example.com")
    boss = new_user(db, "boss@example.com")
    alice = new_user(db, "alice@example.com")
    act(db, boss)
    fails(db, "select public.admin_set_disabled(%s, true)", boss, exc=errors.InvalidParameterValue)
    q(db, "select public.admin_set_disabled(%s, true)", alice)
    db.execute("reset role")
    assert q(db, "select banned_until = 'infinity' from auth.users where id = %s", alice)
    act(db, alice)
    fails(db, "select public.save_report(%s)", json.dumps(REPORT))
    assert q(db, "select public.me() ->> 'disabled'") == "true"
    act(db, boss)
    q(db, "select public.admin_set_disabled(%s, false)", alice)
    db.execute("reset role")
    assert q(db, "select banned_until from auth.users where id = %s", alice) is None


def test_admin_delete_user(db):
    make_admin(db, "boss@example.com")
    boss = new_user(db, "boss@example.com")
    alice = new_user(db, "alice@example.com")
    act(db, alice)
    q(db, "select public.save_report(%s)", json.dumps(REPORT))
    act(db, boss)
    fails(db, "select public.admin_delete_user(%s)", boss, exc=errors.InvalidParameterValue)
    q(db, "select public.admin_delete_user(%s)", alice)
    db.execute("reset role")
    assert q(db, "select count(*) from public.profiles where id = %s", alice) == 0
    assert q(db, "select count(*) from public.reports") == 0


def test_banned_admin_loses_admin(db):
    make_admin(db, "boss@example.com")
    boss = new_user(db, "boss@example.com")
    db.execute("update auth.users set banned_until = 'infinity' where id = %s", (boss,))
    act(db, boss)
    assert q(db, "select public.is_admin()") is False
