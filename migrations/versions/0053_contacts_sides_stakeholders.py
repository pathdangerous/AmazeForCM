"""contacts, SLA sides and contact recipients, feed_stakeholders, message_sends, the Schedule & SLA onboarding step

Revision ID: 0053
Revises: 0052

Phase 7.31b (plan: docs/plans/phase-7.31b.md, section 3). No model call. Contacts, ladders and stakeholders are a person's
settings; rule 7 holds: a change is a new version, never an edit in place. No message leaves the system: a send to someone
outside the app is a message_sends row with channel 'external_pending'.

New (each append-only: UPDATE, DELETE, TRUNCATE refused; a DELETE only while amaze_delete_feed() deletes the row's own feed):
- contacts: one version of a contact (contact_id stable). trg_contacts_a_guard needs version = the contact's previous + 1.
- feed_stakeholders: one version of a feed's stakeholders (users, contacts). trg_feed_stakeholders_a_guard: version = the
  feed's previous + 1, every contact exists, no blank user.
- message_sends: one send to a contact (an SLA level) or to a stakeholder (the onboarding summary at go-live).
  trg_message_sends_a_guard: the escalation send or go-live is of the same feed, the contact exists.

Changed, each the least change (old rows stay valid):
1. sla_levels: side (default 'receiver') and contacts (default '{}'); ck_sla_levels_recipients counts users and contacts;
   the unique key becomes (sla_config_id, side, event, level).
2. amaze_guard_sla_level(): the previous level per side; a recipient is a user or a contact; every contact exists.
3. escalation_sends: side and contacts as above; ck_escalation_sends_recipients likewise; unique (breach_id, side, level).
4. amaze_guard_escalation_send(): level n needs level n - 1 of the same side.
5. amaze_valid_step_states(): the nine 0024 keys, with or without 'schedule'.
6. ck_onboarding_sessions_current_step, ck_onboarding_events_step: the nine names plus 'schedule'.
7. amaze_delete_feed() (as 0052 left it), new version: also deletes message_sends (first) and feed_stakeholders.

Downgrade stops, naming 0053, while any row only 0053 can hold exists. PostgreSQL 14 features only.
"""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0053"
down_revision = "0052"
branch_labels = None
depends_on = None

HERE = Path(__file__).resolve().parent
NEW_TABLES = ("contacts", "feed_stakeholders", "message_sends")
EMAIL_SQL = r"email ~ '^[^@\s]+@[^@\s]+\.[^@\s]+$'"


def _module(name: str):
    spec = importlib.util.spec_from_file_location(f"m{name}", next(HERE.glob(f"{name}_*.py")))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


STEPS_0024 = _module("0024").STEPS
STATES = _module("0024").STATES
STEPS_0053 = (*STEPS_0024, "schedule")


def _array(values: tuple[str, ...]) -> str:
    return "ARRAY[" + ", ".join(repr(v) for v in values) + "]"


def _delete_function_0052() -> str:
    return _module("0052")._delete_function_0052()


def _delete_function_0053() -> str:
    start = "    PERFORM set_config('amaze.deleting_feed', p_feed::text, true);\n"
    text = _delete_function_0052()
    assert text.count(start) == 1, "0053 expected exactly one set_config line"
    assert "CREATE OR REPLACE FUNCTION amaze_delete_feed" in text, "0053 expected 0052's text to replace the function"
    block = "".join(_module("0027")._delete_block(t, "feed_id = p_feed", t) for t in ("message_sends", "feed_stakeholders"))
    return text.replace(start, start + block)


VALID_STEP_STATES = f"""
CREATE OR REPLACE FUNCTION amaze_valid_step_states(states jsonb) RETURNS boolean LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE
    k text;
    v jsonb;
BEGIN
    IF states IS NULL OR jsonb_typeof(states) IS DISTINCT FROM 'object' THEN
        RETURN false;
    END IF;
    -- 0053: the nine 0024 steps, and 'schedule' only in a session made from 0053 on
    IF (SELECT count(*) FROM jsonb_object_keys(states)) <> {len(STEPS_0024)} + (CASE WHEN states ? 'schedule' THEN 1 ELSE 0 END) THEN
        RETURN false;
    END IF;
    FOREACH k IN ARRAY {_array(STEPS_0053)} LOOP
        v := states -> k;  -- a missing step reads as NULL
        IF v IS NULL AND k = 'schedule' THEN
            CONTINUE;
        END IF;
        IF v IS NULL OR jsonb_typeof(v) IS DISTINCT FROM 'string' THEN
            RETURN false;
        END IF;
        IF NOT ((v #>> '{{}}') = ANY({_array(STATES)})) THEN
            RETURN false;
        END IF;
    END LOOP;
    RETURN true;
END $$;
"""

GUARDS = """
CREATE FUNCTION amaze_guard_contact() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    last_version integer;
BEGIN
    SELECT COALESCE(max(version), 0) INTO last_version FROM contacts WHERE contact_id = NEW.contact_id;
    IF NEW.version <> last_version + 1 THEN
        RAISE EXCEPTION 'contact: version % is not the next version (%)', NEW.version, last_version + 1
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION amaze_guard_feed_stakeholders() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    last_version integer;
BEGIN
    SELECT COALESCE(max(version), 0) INTO last_version FROM feed_stakeholders WHERE feed_id = NEW.feed_id;
    IF NEW.version <> last_version + 1 THEN
        RAISE EXCEPTION 'feed stakeholders: version % is not the next version (%)', NEW.version, last_version + 1
            USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (SELECT 1 FROM unnest(NEW.users) u WHERE u IS NULL OR btrim(u) = '') THEN
        RAISE EXCEPTION 'feed stakeholders: a user is blank' USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (SELECT 1 FROM unnest(NEW.contacts) c WHERE NOT EXISTS (SELECT 1 FROM contacts k WHERE k.contact_id = c)) THEN
        RAISE EXCEPTION 'feed stakeholders: a contact does not exist' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION amaze_guard_message_send() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.escalation_send_id IS NOT NULL
       AND (SELECT feed_id FROM escalation_sends WHERE id = NEW.escalation_send_id) IS DISTINCT FROM NEW.feed_id THEN
        RAISE EXCEPTION 'message send: escalation send % is not of feed %', NEW.escalation_send_id, NEW.feed_id
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.go_live_id IS NOT NULL
       AND (SELECT feed_id FROM feed_go_lives WHERE id = NEW.go_live_id) IS DISTINCT FROM NEW.feed_id THEN
        RAISE EXCEPTION 'message send: go-live % is not of feed %', NEW.go_live_id, NEW.feed_id USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.contact_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM contacts WHERE contact_id = NEW.contact_id) THEN
        RAISE EXCEPTION 'message send: contact % does not exist', NEW.contact_id USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
"""

NEW_GUARDED = (("contacts", "amaze_guard_contact"), ("feed_stakeholders", "amaze_guard_feed_stakeholders"),
               ("message_sends", "amaze_guard_message_send"))

# 0047's two guards, each changed only where the sides and the contacts need it
SLA_LEVEL_GUARD = """
CREATE OR REPLACE FUNCTION amaze_guard_sla_level() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    cfg sla_configs%ROWTYPE;
    latest integer;
    prev_level integer;
    prev_minutes integer;
    schedule_kind text;
BEGIN
    SELECT * INTO cfg FROM sla_configs WHERE id = NEW.sla_config_id;
    IF NOT FOUND OR cfg.feed_id IS DISTINCT FROM NEW.feed_id THEN
        RAISE EXCEPTION 'sla level: config % is not an SLA of feed %', NEW.sla_config_id, NEW.feed_id
            USING ERRCODE = 'check_violation';
    END IF;
    SELECT max(version) INTO latest FROM sla_configs WHERE feed_id = cfg.feed_id;
    IF cfg.version <> latest THEN
        RAISE EXCEPTION 'sla level: levels go on the feed''s latest SLA version (%) only, not version %', latest, cfg.version
            USING ERRCODE = 'check_violation';
    END IF;
    -- 0053: a recipient is a user or a contact
    IF NEW.recipients IS NULL OR NEW.contacts IS NULL OR cardinality(NEW.recipients) + cardinality(NEW.contacts) < 1
       OR EXISTS (SELECT 1 FROM unnest(NEW.recipients) r WHERE r IS NULL OR btrim(r) = '') THEN
        RAISE EXCEPTION 'sla level: recipients must name at least one person, none blank' USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (SELECT 1 FROM unnest(NEW.contacts) c WHERE NOT EXISTS (SELECT 1 FROM contacts k WHERE k.contact_id = c)) THEN
        RAISE EXCEPTION 'sla level: a contact does not exist' USING ERRCODE = 'check_violation';
    END IF;
    -- 0053: the ladder of each side is numbered on its own
    SELECT level, minutes INTO prev_level, prev_minutes FROM sla_levels
     WHERE sla_config_id = NEW.sla_config_id AND event = NEW.event AND side = NEW.side ORDER BY level DESC LIMIT 1;
    IF NEW.level <> COALESCE(prev_level, 0) + 1 THEN
        RAISE EXCEPTION 'sla level: % is not the next level (%) of % (% side)', NEW.level, COALESCE(prev_level, 0) + 1,
            NEW.event, NEW.side USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.level = 1 AND NEW.minutes <> 0 THEN
        RAISE EXCEPTION 'sla level: level 1 starts at 0 minutes, not %', NEW.minutes USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.level > 1 AND NEW.minutes <= prev_minutes THEN
        RAISE EXCEPTION 'sla level: level % needs more minutes than level % (%)', NEW.level, prev_level, prev_minutes
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.event = 'running_long' AND cfg.running_long_minutes IS NULL THEN
        RAISE EXCEPTION 'sla level: running_long levels need running_long_minutes on the SLA version'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.event = 'late' THEN
        SELECT kind INTO schedule_kind FROM feed_schedules WHERE feed_id = cfg.feed_id ORDER BY version DESC LIMIT 1;
        IF schedule_kind = 'one_time' THEN
            RAISE EXCEPTION 'sla level: a one-time feed has no late event' USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END $$;
"""

ESCALATION_SEND_GUARD = """
CREATE OR REPLACE FUNCTION amaze_guard_escalation_send() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    breach_feed uuid;
BEGIN
    SELECT feed_id INTO breach_feed FROM sla_breaches WHERE id = NEW.breach_id;
    IF breach_feed IS DISTINCT FROM NEW.feed_id THEN
        RAISE EXCEPTION 'escalation send: breach % is not of feed %', NEW.breach_id, NEW.feed_id USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (SELECT 1 FROM breach_closures WHERE breach_id = NEW.breach_id) THEN
        RAISE EXCEPTION 'escalation send: breach % is closed; no further level is sent', NEW.breach_id
            USING ERRCODE = 'check_violation';
    END IF;
    -- 0053: level n needs level n - 1 of the same side
    IF NEW.level > 1 AND NOT EXISTS (SELECT 1 FROM escalation_sends WHERE breach_id = NEW.breach_id AND side = NEW.side
                                                                      AND level = NEW.level - 1) THEN
        RAISE EXCEPTION 'escalation send: level % of breach % (% side) before level % (level 1 first)', NEW.level,
            NEW.breach_id, NEW.side, NEW.level - 1 USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
"""


def _id_and_created() -> list[sa.Column]:
    return [sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("clock_timestamp()"), nullable=False)]


def _ck(table: str, name: str, sql: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(sql, name=op.f(f"ck_{table}_{name}"))


def _uuids(name: str) -> sa.Column:
    return sa.Column(name, postgresql.ARRAY(sa.Uuid()), server_default=sa.text("'{}'::uuid[]"), nullable=False)


def _side_and_contacts(table: str) -> None:
    op.add_column(table, sa.Column("side", sa.Text(), server_default=sa.text("'receiver'"), nullable=False))
    op.add_column(table, _uuids("contacts"))
    op.create_check_constraint(op.f(f"ck_{table}_side"), table, "side IN ('receiver', 'sender')")
    op.drop_constraint(op.f(f"ck_{table}_recipients"), table, type_="check")
    op.create_check_constraint(op.f(f"ck_{table}_recipients"), table, "cardinality(recipients) + cardinality(contacts) >= 1")


def _step_checks(steps: tuple[str, ...]) -> None:
    for table, column in (("onboarding_sessions", "current_step"), ("onboarding_events", "step")):
        name = op.f(f"ck_{table}_{column}")
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, _in(column, steps))


def upgrade() -> None:
    op.create_table(
        "contacts", *_id_and_created(),
        sa.Column("contact_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("organisation", sa.Text(), nullable=False),
        sa.Column("side", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=True),
        sa.Column("decided_by", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_contacts")),
        sa.UniqueConstraint("contact_id", "version", name=op.f("uq_contacts_contact_id_version")),
        _ck("contacts", "version", "version >= 1"),
        _ck("contacts", "name", "length(btrim(name)) BETWEEN 1 AND 200"),
        _ck("contacts", "email", EMAIL_SQL),
        _ck("contacts", "organisation", "length(btrim(organisation)) BETWEEN 1 AND 200"),
        _ck("contacts", "side", "side IN ('receiver', 'sender')"),
        _ck("contacts", "user_id", "user_id IS NULL OR length(btrim(user_id)) > 0"),
        _ck("contacts", "decided_by", "length(btrim(decided_by)) > 0"),
    )
    op.create_table(
        "feed_stakeholders", *_id_and_created(),
        sa.Column("feed_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("users", postgresql.ARRAY(sa.Text()), server_default=sa.text("'{}'::text[]"), nullable=False),
        _uuids("contacts"),
        sa.Column("decided_by", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["feed_id"], ["feeds.id"], name=op.f("fk_feed_stakeholders_feed_id_feeds")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_feed_stakeholders")),
        sa.UniqueConstraint("feed_id", "version", name=op.f("uq_feed_stakeholders_feed_id_version")),
        _ck("feed_stakeholders", "version", "version >= 1"),
        _ck("feed_stakeholders", "decided_by", "length(btrim(decided_by)) > 0"),
    )
    op.create_table(
        "message_sends", *_id_and_created(),
        sa.Column("feed_id", sa.Uuid(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("escalation_send_id", sa.Uuid(), nullable=True),
        sa.Column("go_live_id", sa.Uuid(), nullable=True),
        sa.Column("user_id", sa.Text(), nullable=True),
        sa.Column("contact_id", sa.Uuid(), nullable=True),
        sa.Column("channel", sa.Text(), nullable=False),
        sa.Column("email", sa.Text(), nullable=True),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("link", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["feed_id"], ["feeds.id"], name=op.f("fk_message_sends_feed_id_feeds")),
        sa.ForeignKeyConstraint(["escalation_send_id"], ["escalation_sends.id"],
                                name=op.f("fk_message_sends_escalation_send_id_escalation_sends")),
        sa.ForeignKeyConstraint(["go_live_id"], ["feed_go_lives.id"], name=op.f("fk_message_sends_go_live_id_feed_go_lives")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_message_sends")),
        _ck("message_sends", "reason", "reason IN ('sla_escalation', 'onboarding_summary')"),
        _ck("message_sends", "reason_source",
            "(reason = 'sla_escalation' AND escalation_send_id IS NOT NULL AND go_live_id IS NULL AND contact_id IS NOT NULL) "
            "OR (reason = 'onboarding_summary' AND go_live_id IS NOT NULL AND escalation_send_id IS NULL)"),
        _ck("message_sends", "channel", "channel IN ('inapp', 'external_pending')"),
        _ck("message_sends", "channel_target",
            "(channel = 'external_pending' AND contact_id IS NOT NULL AND email IS NOT NULL AND user_id IS NULL) "
            "OR (channel = 'inapp' AND user_id IS NOT NULL AND email IS NULL)"),
        _ck("message_sends", "subject", "length(btrim(subject)) > 0"),
        _ck("message_sends", "body", "length(btrim(body)) > 0"),
    )
    op.create_index("uq_message_sends_escalation_contact", "message_sends", ["escalation_send_id", "contact_id"], unique=True,
                    postgresql_where=sa.text("reason = 'sla_escalation'"))
    op.create_index("uq_message_sends_summary_contact", "message_sends", ["go_live_id", "contact_id"], unique=True,
                    postgresql_where=sa.text("reason = 'onboarding_summary' AND contact_id IS NOT NULL"))
    op.create_index("uq_message_sends_summary_user", "message_sends", ["go_live_id", "user_id"], unique=True,
                    postgresql_where=sa.text("reason = 'onboarding_summary' AND contact_id IS NULL"))
    op.execute(GUARDS)
    for table, function in NEW_GUARDED:
        op.execute(f"CREATE TRIGGER trg_{table}_a_guard BEFORE INSERT ON {table} FOR EACH ROW EXECUTE FUNCTION {function}()")
    for table in NEW_TABLES:
        op.execute(f"CREATE TRIGGER trg_{table}_append_only BEFORE UPDATE OR DELETE ON {table} "
                   "FOR EACH ROW EXECUTE FUNCTION amaze_refuse_update_delete()")
        op.execute(f"CREATE TRIGGER trg_{table}_no_truncate BEFORE TRUNCATE ON {table} "
                   "FOR EACH STATEMENT EXECUTE FUNCTION amaze_refuse_truncate()")

    # changes 1 and 3: the sides and the contacts. The append-only triggers fire per row only, and these tables have no
    # rows to rewrite: ADD COLUMN with a constant default changes no row through a trigger
    _side_and_contacts("sla_levels")
    op.drop_constraint(op.f("uq_sla_levels_sla_config_id_event_level"), "sla_levels", type_="unique")
    op.create_unique_constraint(op.f("uq_sla_levels_sla_config_id_side_event_level"), "sla_levels",
                                ["sla_config_id", "side", "event", "level"])
    _side_and_contacts("escalation_sends")
    op.drop_constraint(op.f("uq_escalation_sends_breach_id_level"), "escalation_sends", type_="unique")
    op.create_unique_constraint(op.f("uq_escalation_sends_breach_id_side_level"), "escalation_sends",
                                ["breach_id", "side", "level"])
    op.execute(SLA_LEVEL_GUARD)  # change 2
    op.execute(ESCALATION_SEND_GUARD)  # change 4
    op.execute(VALID_STEP_STATES)  # change 5
    _step_checks(STEPS_0053)  # change 6
    op.execute(_delete_function_0053())  # change 7


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM contacts) OR EXISTS (SELECT 1 FROM feed_stakeholders)
               OR EXISTS (SELECT 1 FROM message_sends)
               OR EXISTS (SELECT 1 FROM sla_levels WHERE side <> 'receiver' OR cardinality(contacts) > 0)
               OR EXISTS (SELECT 1 FROM escalation_sends WHERE side <> 'receiver' OR cardinality(contacts) > 0)
               OR EXISTS (SELECT 1 FROM onboarding_sessions WHERE step_states ? 'schedule' OR current_step = 'schedule')
               OR EXISTS (SELECT 1 FROM onboarding_events WHERE step = 'schedule') THEN
                RAISE EXCEPTION 'migration 0053 cannot be downgraded: there are contacts, stakeholders, message sends, '
                                'sender-side or contact levels or sends, or Schedule & SLA steps, which 0052 cannot hold';
            END IF;
        END $$;
        """)
    op.execute(_delete_function_0052())
    _step_checks(STEPS_0024)
    op.execute(_module("0024").VALID_STEP_STATES.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1))
    op.execute(_module("0047").GUARDS.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION"))
    for table, old in (("sla_levels", ["sla_config_id", "event", "level"]), ("escalation_sends", ["breach_id", "level"])):
        new = "uq_sla_levels_sla_config_id_side_event_level" if table == "sla_levels" else "uq_escalation_sends_breach_id_side_level"
        op.drop_constraint(op.f(new), table, type_="unique")
        op.create_unique_constraint(op.f(f"uq_{table}_{'_'.join(old)}"), table, old)
        op.drop_constraint(op.f(f"ck_{table}_recipients"), table, type_="check")
        op.create_check_constraint(op.f(f"ck_{table}_recipients"), table, "cardinality(recipients) >= 1")
        op.drop_constraint(op.f(f"ck_{table}_side"), table, type_="check")
        op.drop_column(table, "contacts")
        op.drop_column(table, "side")
    for table in reversed(NEW_TABLES):
        op.drop_table(table)
    for _table, function in NEW_GUARDED:
        op.execute(f"DROP FUNCTION {function}()")
