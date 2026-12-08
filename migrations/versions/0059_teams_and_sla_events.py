"""teams, sla_event_types, sla_config_events, sla_ladder_steps, escalation_team_sends: events have SLAs, SLAs escalate to teams

Revision ID: 0059
Revises: 0058

Phase 7.39 (plan: docs/plans/phase-7.39.md, section 4). No model call. Teams and SLA ladders are a person's settings; rule 7
holds: a change is a new version, never an edit in place. No message leaves the system: email and sms are recorded not_sent.

New (each append-only: UPDATE, DELETE, TRUNCATE refused; a DELETE only while amaze_delete_feed() deletes the row's own feed):
- teams: one version of a team (team_id stable). trg_teams_a_guard: version = the team's previous + 1, no blank user, every
  contact exists. ck_teams_members: at least one member.
- sla_event_types: the event catalogue, eight seeded rows.
- sla_config_events: an event configured on an SLA version (running_long with its minutes). trg_sla_config_events_a_guard: the
  config is the feed's latest and of the same feed; waiting_for_file and upstream_delayed refused on a one-time feed.
- sla_ladder_steps: one row of a level (event, side, level, after, team, channels, impact). trg_sla_ladder_steps_a_guard: the
  config is the feed's latest; the event is configured on it; the team exists; no channel twice; level 1 at 0 minutes; level n
  after level n - 1 of the same event and side, with more minutes; the rows of one level share one "after".
  ck_sla_ladder_steps_impact: impact required from level 2.
- escalation_team_sends: what one team got on one channel for a send. trg_escalation_team_sends_a_guard: the send is of the
  same feed, the team version exists.

Changed, each the least change (old rows stay valid):
1. ck_sla_breaches_event: the 7.31 codes and the seven new codes (success is never a breach).
2. ck_sla_breaches_due_or_load: the due events are late, waiting_for_file, upstream_delayed.
3. uq_sla_breaches_one_per_due, uq_sla_breaches_one_outcome_per_load: one breach per due, one outcome breach per load, old
   codes included (an old open breach is never doubled). The 0047 indexes stay.
4. escalation_sends.teams (default '{}'); ck_escalation_sends_recipients counts users, contacts and teams.
5. amaze_delete_feed() (as 0058 left it), new version: also deletes escalation_team_sends, sla_ladder_steps, sla_config_events.
6. amaze_sla_convert_0059(config, names, by): a 7.31 ladder (sla_levels) as teams on the same version (plan, assumption 9).
   Every existing version is converted before the new triggers are created.

Downgrade stops, naming 0059, while any row only 0059 can hold exists. PostgreSQL 14 features only.
"""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0059"
down_revision = "0058"
branch_labels = None
depends_on = None

HERE = Path(__file__).resolve().parent
NEW_TABLES = ("teams", "sla_event_types", "sla_config_events", "sla_ladder_steps", "escalation_team_sends")
EMAIL_SQL = r"group_email IS NULL OR group_email ~ '^[^@\s]+@[^@\s]+\.[^@\s]+$'"
OLD_EVENTS = ("late", "failed", "running_long")
NEW_EVENTS = ("waiting_for_file", "upstream_delayed", "running_long", "wrong_format", "empty_file",
              "exceptions_over_tolerance", "load_failed")
DUE_EVENTS = ("late", "waiting_for_file", "upstream_delayed")
OUTCOME_EVENTS = ("failed", "wrong_format", "empty_file", "exceptions_over_tolerance", "load_failed")
FROM_LATE = ("waiting_for_file", "upstream_delayed")
FROM_FAILED = ("load_failed", "wrong_format", "empty_file", "exceptions_over_tolerance")
CONVERTED_IMPACT = "Converted from the 7.31 ladder: impact not stated yet."

# code, name, description, fires when, SLA kind, notifies (plan, section 3)
EVENT_TYPES = (
    ("waiting_for_file", "Waiting for file", "The expected file has not arrived.",
     "No file by the expected time plus the schedule's wait period, and no dependency wait is open.", "wait_period", True),
    ("upstream_delayed", "Upstream delayed", "The feed waits for another feed's data.",
     "As waiting for file, while a load dependency wait of the feed is still open.", "wait_period", True),
    ("running_long", "Running long", "A load is taking longer than it should.",
     "A load is still running the given minutes after it was received.", "minutes", True),
    ("wrong_format", "Wrong format", "The file's structure is not the one agreed.",
     "The arrival was held as a breaking structure change (breaking_held).", "at_outcome", True),
    ("empty_file", "Empty file", "The file has no data.", "The file has a header and no data rows.", "at_outcome", True),
    ("exceptions_over_tolerance", "Exceptions over tolerance", "Too many rows broke the rules.",
     "The load was held by certification: its trust score is below the threshold.", "at_outcome", True),
    ("load_failed", "Load failed", "The load did not complete.",
     "The load failed and was rolled back, or was held for a reason not listed above.", "at_outcome", True),
    ("success", "Success", "The load was released.", "The load was released. Logged only: nobody is told.", "none", False),
)


def _module(name: str):
    spec = importlib.util.spec_from_file_location(f"m{name}", next(HERE.glob(f"{name}_*.py")))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _array(values: tuple[str, ...]) -> str:
    return "ARRAY[" + ", ".join(repr(v) for v in values) + "]::text[]"


def _delete_function_0058() -> str:
    return _module("0058")._delete_function_0058()


def _delete_function_0059() -> str:
    start = "    PERFORM set_config('amaze.deleting_feed', p_feed::text, true);\n"
    text = _delete_function_0058()
    assert text.count(start) == 1, "0059 expected exactly one set_config line"
    block = "".join(_module("0027")._delete_block(t, "feed_id = p_feed", t)
                    for t in ("escalation_team_sends", "sla_ladder_steps", "sla_config_events"))
    return text.replace(start, start + block)


GUARDS = """
CREATE FUNCTION amaze_guard_team() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    last_version integer;
BEGIN
    SELECT COALESCE(max(version), 0) INTO last_version FROM teams WHERE team_id = NEW.team_id;
    IF NEW.version <> last_version + 1 THEN
        RAISE EXCEPTION 'team: version % is not the next version (%)', NEW.version, last_version + 1
            USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (SELECT 1 FROM unnest(NEW.users) u WHERE u IS NULL OR btrim(u) = '') THEN
        RAISE EXCEPTION 'team: a user is blank' USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (SELECT 1 FROM unnest(NEW.contacts) c WHERE NOT EXISTS (SELECT 1 FROM contacts k WHERE k.contact_id = c)) THEN
        RAISE EXCEPTION 'team: a contact does not exist' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION amaze_sla_latest_config(p_config uuid, p_feed uuid, what text) RETURNS void LANGUAGE plpgsql AS $$
DECLARE
    cfg sla_configs%ROWTYPE;
    latest integer;
BEGIN
    SELECT * INTO cfg FROM sla_configs WHERE id = p_config;
    IF NOT FOUND OR cfg.feed_id IS DISTINCT FROM p_feed THEN
        RAISE EXCEPTION '%: config % is not an SLA of feed %', what, p_config, p_feed USING ERRCODE = 'check_violation';
    END IF;
    SELECT max(version) INTO latest FROM sla_configs WHERE feed_id = cfg.feed_id;
    IF cfg.version <> latest THEN
        RAISE EXCEPTION '%: rows go on the feed''s latest SLA version (%) only, not version %', what, latest, cfg.version
            USING ERRCODE = 'check_violation';
    END IF;
END $$;

CREATE FUNCTION amaze_guard_sla_config_event() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    schedule_kind text;
BEGIN
    PERFORM amaze_sla_latest_config(NEW.sla_config_id, NEW.feed_id, 'sla event');
    IF NEW.event IN ('waiting_for_file', 'upstream_delayed') THEN
        SELECT kind INTO schedule_kind FROM feed_schedules WHERE feed_id = NEW.feed_id ORDER BY version DESC LIMIT 1;
        IF schedule_kind = 'one_time' THEN
            RAISE EXCEPTION 'sla event: a one-time feed has no % event: it expects no deliveries', NEW.event
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION amaze_guard_sla_ladder_step() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    top integer;
    top_after integer;
    prev_after integer;
BEGIN
    PERFORM amaze_sla_latest_config(NEW.sla_config_id, NEW.feed_id, 'sla ladder');
    IF NOT EXISTS (SELECT 1 FROM sla_config_events WHERE sla_config_id = NEW.sla_config_id AND event = NEW.event) THEN
        RAISE EXCEPTION 'sla ladder: % is not an event of this SLA version', NEW.event USING ERRCODE = 'check_violation';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM teams WHERE team_id = NEW.team_id) THEN
        RAISE EXCEPTION 'sla ladder: team % does not exist', NEW.team_id USING ERRCODE = 'check_violation';
    END IF;
    IF (SELECT count(DISTINCT c) FROM unnest(NEW.channels) c) <> cardinality(NEW.channels) THEN
        RAISE EXCEPTION 'sla ladder: a channel is named twice' USING ERRCODE = 'check_violation';
    END IF;
    SELECT max(level) INTO top FROM sla_ladder_steps
     WHERE sla_config_id = NEW.sla_config_id AND event = NEW.event AND side = NEW.side;
    IF NEW.level NOT IN (COALESCE(top, 0) + 1, COALESCE(top, 1)) THEN
        RAISE EXCEPTION 'sla ladder: % is not the next level (%) of % (% side)', NEW.level, COALESCE(top, 0) + 1, NEW.event,
            NEW.side USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.level = 1 AND NEW.after_minutes <> 0 THEN
        RAISE EXCEPTION 'sla ladder: level 1 starts at 0 minutes, not %', NEW.after_minutes USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.level = top THEN
        SELECT after_minutes INTO top_after FROM sla_ladder_steps
         WHERE sla_config_id = NEW.sla_config_id AND event = NEW.event AND side = NEW.side AND level = top LIMIT 1;
        IF NEW.after_minutes <> top_after THEN
            RAISE EXCEPTION 'sla ladder: the rows of level % share one after (% minutes)', NEW.level, top_after
                USING ERRCODE = 'check_violation';
        END IF;
    ELSIF NEW.level > 1 THEN
        SELECT after_minutes INTO prev_after FROM sla_ladder_steps
         WHERE sla_config_id = NEW.sla_config_id AND event = NEW.event AND side = NEW.side AND level = NEW.level - 1 LIMIT 1;
        IF NEW.after_minutes <= prev_after THEN
            RAISE EXCEPTION 'sla ladder: level % needs more minutes than level % (%)', NEW.level, NEW.level - 1, prev_after
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION amaze_guard_escalation_team_send() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (SELECT feed_id FROM escalation_sends WHERE id = NEW.escalation_send_id) IS DISTINCT FROM NEW.feed_id THEN
        RAISE EXCEPTION 'escalation team send: send % is not of feed %', NEW.escalation_send_id, NEW.feed_id
            USING ERRCODE = 'check_violation';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM teams WHERE team_id = NEW.team_id AND version = NEW.team_version) THEN
        RAISE EXCEPTION 'escalation team send: team % has no version %', NEW.team_id, NEW.team_version
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
"""

CONVERT = f"""
CREATE FUNCTION amaze_sla_team_of_0059(p_user text, p_contact uuid, p_names jsonb, p_by text) RETURNS uuid
LANGUAGE plpgsql AS $$
DECLARE
    found uuid;
    c contacts%ROWTYPE;
    made uuid := gen_random_uuid();
BEGIN
    -- a team whose current version has exactly this one member is reused
    SELECT t.team_id INTO found FROM teams t
     WHERE t.version = (SELECT max(x.version) FROM teams x WHERE x.team_id = t.team_id)
       AND ((p_user IS NOT NULL AND t.users = ARRAY[p_user] AND cardinality(t.contacts) = 0)
         OR (p_contact IS NOT NULL AND t.contacts = ARRAY[p_contact] AND cardinality(t.users) = 0))
     ORDER BY t.created_at, t.team_id LIMIT 1;
    IF found IS NOT NULL THEN
        RETURN found;
    END IF;
    IF p_user IS NOT NULL THEN
        INSERT INTO teams (team_id, version, name, side, users, contacts, decided_by)
        VALUES (made, 1, left(COALESCE(NULLIF(btrim(p_names ->> p_user), ''), p_user), 200), 'receiver', ARRAY[p_user],
                '{{}}'::uuid[], p_by);
    ELSE
        SELECT * INTO c FROM contacts WHERE contact_id = p_contact ORDER BY version DESC LIMIT 1;
        INSERT INTO teams (team_id, version, name, side, group_email, users, contacts, decided_by)
        VALUES (made, 1, c.name, c.side, c.email, '{{}}'::text[], ARRAY[p_contact], p_by);
    END IF;
    RETURN made;
END $$;

CREATE FUNCTION amaze_sla_events_of_0059(p_event text) RETURNS text[] LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE p_event WHEN 'late' THEN {_array(FROM_LATE)} WHEN 'failed' THEN {_array(FROM_FAILED)}
                        ELSE ARRAY[p_event]::text[] END
$$;

CREATE FUNCTION amaze_sla_convert_0059(p_config uuid, p_names jsonb, p_by text) RETURNS integer LANGUAGE plpgsql AS $$
DECLARE
    cfg sla_configs%ROWTYPE;
    lv sla_levels%ROWTYPE;
    ev text;
    member text;
    contact uuid;
    made integer := 0;
BEGIN
    SELECT * INTO cfg FROM sla_configs WHERE id = p_config;
    FOR ev IN SELECT DISTINCT e FROM sla_levels l, unnest(amaze_sla_events_of_0059(l.event)) e
               WHERE l.sla_config_id = p_config ORDER BY e LOOP
        INSERT INTO sla_config_events (feed_id, sla_config_id, event, sla_minutes)
        VALUES (cfg.feed_id, p_config, ev, CASE WHEN ev = 'running_long' THEN cfg.running_long_minutes END);
    END LOOP;
    FOR lv IN SELECT * FROM sla_levels WHERE sla_config_id = p_config ORDER BY event, side, level LOOP
        FOREACH ev IN ARRAY amaze_sla_events_of_0059(lv.event) LOOP
            FOREACH member IN ARRAY lv.recipients LOOP
                INSERT INTO sla_ladder_steps (feed_id, sla_config_id, event, side, level, after_minutes, team_id, channels, impact)
                VALUES (lv.feed_id, p_config, ev, lv.side, lv.level, lv.minutes,
                        amaze_sla_team_of_0059(member, NULL, p_names, p_by), ARRAY['in_app']::text[],
                        CASE WHEN lv.level > 1 THEN {CONVERTED_IMPACT!r} END);
                made := made + 1;
            END LOOP;
            FOREACH contact IN ARRAY lv.contacts LOOP
                INSERT INTO sla_ladder_steps (feed_id, sla_config_id, event, side, level, after_minutes, team_id, channels, impact)
                VALUES (lv.feed_id, p_config, ev, lv.side, lv.level, lv.minutes,
                        amaze_sla_team_of_0059(NULL, contact, p_names, p_by), ARRAY['in_app']::text[],
                        CASE WHEN lv.level > 1 THEN {CONVERTED_IMPACT!r} END);
                made := made + 1;
            END LOOP;
        END LOOP;
    END LOOP;
    RETURN made;
END $$;
"""

GUARDED = (("teams", "amaze_guard_team"), ("sla_config_events", "amaze_guard_sla_config_event"),
           ("sla_ladder_steps", "amaze_guard_sla_ladder_step"), ("escalation_team_sends", "amaze_guard_escalation_team_send"))


def _id_and_created() -> list[sa.Column]:
    return [sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False)]


def _feed(table: str) -> list:
    return [sa.Column("feed_id", sa.Uuid(), nullable=False),
            sa.ForeignKeyConstraint(["feed_id"], ["feeds.id"], name=op.f(f"fk_{table}_feed_id_feeds")),
            sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}"))]


def _ck(table: str, name: str, sql: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(sql, name=op.f(f"ck_{table}_{name}"))


def _texts(name: str) -> sa.Column:
    return sa.Column(name, postgresql.ARRAY(sa.Text()), server_default=sa.text("'{}'::text[]"), nullable=False)


def _uuids(name: str) -> sa.Column:
    return sa.Column(name, postgresql.ARRAY(sa.Uuid()), server_default=sa.text("'{}'::uuid[]"), nullable=False)


def _breach_checks(events: tuple[str, ...], due: str) -> None:
    for name, sql in (("event", _in("event", events)),
                      ("due_or_load", f"({due} AND due_at IS NOT NULL AND load_id IS NULL) "
                                      f"OR (NOT {due} AND load_id IS NOT NULL AND due_at IS NULL)")):
        op.drop_constraint(op.f(f"ck_sla_breaches_{name}"), "sla_breaches", type_="check")
        op.create_check_constraint(op.f(f"ck_sla_breaches_{name}"), "sla_breaches", sql)


def upgrade() -> None:
    op.create_table(
        "teams", *_id_and_created(),
        sa.Column("team_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("side", sa.Text(), nullable=False),
        sa.Column("group_email", sa.Text(), nullable=True),
        sa.Column("on_call", sa.Text(), nullable=True),
        _texts("users"),
        _uuids("contacts"),
        sa.Column("decided_by", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_teams")),
        sa.UniqueConstraint("team_id", "version", name=op.f("uq_teams_team_id_version")),
        _ck("teams", "version", "version >= 1"),
        _ck("teams", "name", "length(btrim(name)) BETWEEN 1 AND 200"),
        _ck("teams", "side", "side IN ('receiver', 'sender')"),
        _ck("teams", "group_email", EMAIL_SQL),
        _ck("teams", "on_call", "on_call IS NULL OR length(btrim(on_call)) BETWEEN 1 AND 50"),
        _ck("teams", "members", "cardinality(users) + cardinality(contacts) >= 1"),
        _ck("teams", "decided_by", "length(btrim(decided_by)) > 0"),
    )
    op.create_table(
        "sla_event_types",
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("fires_when", sa.Text(), nullable=False),
        sa.Column("sla_kind", sa.Text(), nullable=False),
        sa.Column("notifies", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("code", name=op.f("pk_sla_event_types")),
        sa.UniqueConstraint("position", name=op.f("uq_sla_event_types_position")),
        _ck("sla_event_types", "sla_kind", "sla_kind IN ('minutes', 'wait_period', 'at_outcome', 'none')"),
    )
    op.create_table(
        "sla_config_events", *_id_and_created(), *_feed("sla_config_events"),
        sa.Column("sla_config_id", sa.Uuid(), nullable=False),
        sa.Column("event", sa.Text(), nullable=False),
        sa.Column("sla_minutes", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["sla_config_id"], ["sla_configs.id"],
                                name=op.f("fk_sla_config_events_sla_config_id_sla_configs")),
        sa.ForeignKeyConstraint(["event"], ["sla_event_types.code"], name=op.f("fk_sla_config_events_event_sla_event_types")),
        sa.UniqueConstraint("sla_config_id", "event", name=op.f("uq_sla_config_events_sla_config_id_event")),
        _ck("sla_config_events", "not_success", "event <> 'success'"),
        _ck("sla_config_events", "sla_minutes", "(event = 'running_long' AND sla_minutes IS NOT NULL AND sla_minutes BETWEEN 1 AND 1440) "
                                                "OR (event <> 'running_long' AND sla_minutes IS NULL)"),
    )
    op.create_table(
        "sla_ladder_steps", *_id_and_created(), *_feed("sla_ladder_steps"),
        sa.Column("sla_config_id", sa.Uuid(), nullable=False),
        sa.Column("event", sa.Text(), nullable=False),
        sa.Column("side", sa.Text(), nullable=False),
        sa.Column("level", sa.Integer(), nullable=False),
        sa.Column("after_minutes", sa.Integer(), nullable=False),
        sa.Column("team_id", sa.Uuid(), nullable=False),
        sa.Column("channels", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("impact", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["sla_config_id"], ["sla_configs.id"],
                                name=op.f("fk_sla_ladder_steps_sla_config_id_sla_configs")),
        sa.ForeignKeyConstraint(["event"], ["sla_event_types.code"], name=op.f("fk_sla_ladder_steps_event_sla_event_types")),
        sa.UniqueConstraint("sla_config_id", "event", "side", "level", "team_id",
                            name=op.f("uq_sla_ladder_steps_sla_config_id_event_side_level_team_id")),
        _ck("sla_ladder_steps", "side", "side IN ('receiver', 'sender')"),
        _ck("sla_ladder_steps", "level", "level BETWEEN 1 AND 4"),
        _ck("sla_ladder_steps", "after_minutes", "after_minutes BETWEEN 0 AND 10080"),
        _ck("sla_ladder_steps", "channels",
            "cardinality(channels) >= 1 AND channels <@ ARRAY['in_app', 'email', 'sms']::text[]"),
        _ck("sla_ladder_steps", "impact", "(level = 1 AND (impact IS NULL OR length(btrim(impact)) BETWEEN 1 AND 500)) "
                                          "OR (level > 1 AND impact IS NOT NULL AND length(btrim(impact)) BETWEEN 1 AND 500)"),
    )
    op.create_table(
        "escalation_team_sends", *_id_and_created(), *_feed("escalation_team_sends"),
        sa.Column("escalation_send_id", sa.Uuid(), nullable=False),
        sa.Column("team_id", sa.Uuid(), nullable=False),
        sa.Column("team_version", sa.Integer(), nullable=False),
        sa.Column("channel", sa.Text(), nullable=False),
        sa.Column("impact", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("address", sa.Text(), nullable=True),
        _texts("users"),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["escalation_send_id"], ["escalation_sends.id"],
                                name=op.f("fk_escalation_team_sends_escalation_send_id_escalation_sends")),
        sa.UniqueConstraint("escalation_send_id", "team_id", "channel",
                            name=op.f("uq_escalation_team_sends_escalation_send_id_team_id_channel")),
        _ck("escalation_team_sends", "channel_status",
            "(channel = 'in_app' AND status = 'sent' AND address IS NULL) "
            "OR (channel IN ('email', 'sms') AND status = 'not_sent')"),
        _ck("escalation_team_sends", "subject", "length(btrim(subject)) > 0"),
        _ck("escalation_team_sends", "body", "length(btrim(body)) > 0"),
    )
    sla_event_types = sa.table("sla_event_types", sa.column("code", sa.Text()), sa.column("position", sa.Integer()),
                               sa.column("name", sa.Text()), sa.column("description", sa.Text()),
                               sa.column("fires_when", sa.Text()), sa.column("sla_kind", sa.Text()),
                               sa.column("notifies", sa.Boolean()))  # typed: the offline SQL renders each value
    op.bulk_insert(sla_event_types, [
        {"code": c, "position": i, "name": n, "description": d, "fires_when": f, "sla_kind": k, "notifies": y}
        for i, (c, n, d, f, k, y) in enumerate(EVENT_TYPES, start=1)])

    # changes 1 to 4
    _breach_checks(OLD_EVENTS + tuple(e for e in NEW_EVENTS if e not in OLD_EVENTS), _in("event", DUE_EVENTS))
    op.create_index("uq_sla_breaches_one_per_due", "sla_breaches", ["feed_id", "due_at"], unique=True,
                    postgresql_where=sa.text(_in("event", DUE_EVENTS)))
    op.create_index("uq_sla_breaches_one_outcome_per_load", "sla_breaches", ["feed_id", "load_id"], unique=True,
                    postgresql_where=sa.text(_in("event", OUTCOME_EVENTS)))
    op.add_column("escalation_sends", _uuids("teams"))
    op.drop_constraint(op.f("ck_escalation_sends_recipients"), "escalation_sends", type_="check")
    op.create_check_constraint(op.f("ck_escalation_sends_recipients"), "escalation_sends",
                               "cardinality(recipients) + cardinality(contacts) + cardinality(teams) >= 1")
    op.execute(_delete_function_0059())  # change 5

    op.execute(GUARDS)
    op.execute(CONVERT)  # change 6, then every existing version, before the new triggers
    op.execute("SELECT amaze_sla_convert_0059(id, '{}'::jsonb, 'migration-0059') FROM sla_configs ORDER BY feed_id, version")
    for table, function in GUARDED:
        op.execute(f"CREATE TRIGGER trg_{table}_a_guard BEFORE INSERT ON {table} FOR EACH ROW EXECUTE FUNCTION {function}()")
    for table in NEW_TABLES:
        op.execute(f"CREATE TRIGGER trg_{table}_append_only BEFORE UPDATE OR DELETE ON {table} "
                   "FOR EACH ROW EXECUTE FUNCTION amaze_refuse_update_delete()")
        op.execute(f"CREATE TRIGGER trg_{table}_no_truncate BEFORE TRUNCATE ON {table} "
                   "FOR EACH STATEMENT EXECUTE FUNCTION amaze_refuse_truncate()")


def downgrade() -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM teams) OR EXISTS (SELECT 1 FROM sla_config_events)
               OR EXISTS (SELECT 1 FROM sla_ladder_steps) OR EXISTS (SELECT 1 FROM escalation_team_sends)
               OR EXISTS (SELECT 1 FROM escalation_sends WHERE cardinality(teams) > 0)
               OR EXISTS (SELECT 1 FROM sla_breaches WHERE NOT {_in("event", OLD_EVENTS)}) THEN
                RAISE EXCEPTION 'migration 0059 cannot be downgraded: there are teams, SLA events or ladder rows, team sends, '
                                'or breaches of the new events, which 0058 cannot hold';
            END IF;
        END $$;
        """)
    op.execute(_delete_function_0058())
    op.drop_constraint(op.f("ck_escalation_sends_recipients"), "escalation_sends", type_="check")
    op.create_check_constraint(op.f("ck_escalation_sends_recipients"), "escalation_sends",
                               "cardinality(recipients) + cardinality(contacts) >= 1")
    op.drop_column("escalation_sends", "teams")
    op.drop_index("uq_sla_breaches_one_outcome_per_load", table_name="sla_breaches")
    op.drop_index("uq_sla_breaches_one_per_due", table_name="sla_breaches")
    _breach_checks(OLD_EVENTS, "event = 'late'")
    for table in ("escalation_team_sends", "sla_ladder_steps", "sla_config_events", "sla_event_types", "teams"):
        op.drop_table(table)
    for function in ("amaze_sla_convert_0059(uuid, jsonb, text)", "amaze_sla_events_of_0059(text)",
                     "amaze_sla_team_of_0059(text, uuid, jsonb, text)", "amaze_guard_escalation_team_send()",
                     "amaze_guard_sla_ladder_step()", "amaze_guard_sla_config_event()",
                     "amaze_sla_latest_config(uuid, uuid, text)", "amaze_guard_team()"):
        op.execute(f"DROP FUNCTION {function}")
