"""The tables of hph, once for both backends (SQLAlchemy Core). What only one backend knows (full text, vectors) is in `sqlite_backend` / `postgres_backend`."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import DateTime, Double, ForeignKey, Index, Integer, MetaData, Table, Text, Column, TypeDecorator, UniqueConstraint, text


class Stamp(TypeDecorator):
    """A UTC moment: TIMESTAMPTZ on PostgreSQL, ISO text with a Z on SQLite (as every earlier version wrote it). Read back as ISO text on both."""

    impl = Text
    cache_ok = True

    def load_dialect_impl(self, dialect):
        return dialect.type_descriptor(DateTime(timezone=True) if dialect.name == "postgresql" else Text())

    def process_bind_param(self, value, dialect):
        if not isinstance(value, datetime) or dialect.name == "postgresql":
            return value
        return value.astimezone(timezone.utc).replace(tzinfo=None).isoformat() + "Z"

    def process_result_value(self, value, dialect):
        return value.isoformat() if isinstance(value, datetime) else value


metadata = MetaData()

sessions = Table(
    "sessions", metadata,
    Column("session_id", Text, primary_key=True),
    Column("created_at", Stamp, nullable=False),
    Column("agents", Text, nullable=False),
    Column("topic", Text),
    Column("status", Text, server_default=text("'ACTIVE'")),
    Column("notes", Text),
)

hypotheses = Table(
    "hypotheses", metadata,
    Column("id", Integer, primary_key=True),
    Column("session_id", Text, ForeignKey("sessions.session_id")),
    Column("agent_name", Text),
    Column("title", Text, nullable=False),
    Column("statement", Text, nullable=False),
    Column("null_hypothesis", Text, nullable=False),
    Column("alt_hypothesis", Text, nullable=False),
    Column("domain", Text, nullable=False),
    Column("dataset_dependencies", Text),
    Column("methodology", Text),
    Column("metric_name", Text),
    Column("metric_value", Double),
    Column("p_value", Double),
    Column("confidence_level", Double, server_default=text("0.95")),
    Column("status", Text, nullable=False, server_default=text("'PENDING'")),
    Column("summary_findings", Text),
    Column("report_dir", Text),
    Column("pdf_path", Text),
    Column("created_at", Stamp, nullable=False),
    Column("updated_at", Stamp, nullable=False),
    sqlite_autoincrement=True,
)

experiments = Table(
    "experiments", metadata,
    Column("id", Integer, primary_key=True),
    Column("hypothesis_id", Integer, ForeignKey("hypotheses.id", ondelete="CASCADE")),
    Column("session_id", Text, ForeignKey("sessions.session_id")),
    Column("agent_name", Text),
    Column("code_path", Text),
    Column("start_time", Stamp),
    Column("end_time", Stamp),
    Column("duration_seconds", Double),
    Column("metrics_json", Text),
    Column("status", Text, server_default=text("'SUCCESS'")),
    Column("log_output", Text),
    sqlite_autoincrement=True,
)

# One row per test of a hypothesis (since 3.1). A row is written once and finished once; after that nothing changes it.
results = Table(
    "hypothesis_results", metadata,
    Column("id", Integer, primary_key=True),
    Column("hypothesis_id", Integer, ForeignKey("hypotheses.id", ondelete="CASCADE"), nullable=False),
    Column("number", Integer, nullable=False),
    Column("state", Text, nullable=False),              # RUNNING, DONE or FAILED
    Column("reason", Text),                             # why it failed
    Column("started_at", Stamp),
    Column("finished_at", Stamp),
    Column("decision", Text),
    Column("metric_name", Text),
    Column("metric_value", Double),
    Column("p_value", Double),
    Column("summary_findings", Text),
    Column("sources_json", Text),                       # what the test read, with data date and version or checksum; null = unknown
    Column("code_sha256", Text),                        # null = unknown
    Column("result_dir", Text),
    Column("pdf_path", Text),
    Column("comparison_json", Text),
    UniqueConstraint("hypothesis_id", "number"),
    sqlite_autoincrement=True,
)
Index("hypothesis_results_one_running", results.c.hypothesis_id, unique=True,
      sqlite_where=results.c.state == "RUNNING", postgresql_where=results.c.state == "RUNNING")

schedule = Table(
    "recheck_schedule", metadata,
    Column("hypothesis_id", Integer, ForeignKey("hypotheses.id", ondelete="CASCADE"), primary_key=True, autoincrement=False),
    Column("next_on", Text, nullable=False),            # YYYY-MM-DD
    Column("every_days", Integer),                      # null = once
)

# The columns by which a table `hypotheses` is known to be the one of hph and not that of another tool
HYPOTHESES_SIGNATURE = {"id", "title", "statement", "null_hypothesis", "alt_hypothesis", "status"}
SESSIONS_SIGNATURE = {"session_id", "created_at", "agents", "topic", "status", "notes"}
