"""`commands/pipeline.settings`: the session timeouts each DSN of a run carries, and the depth of the
daily re-sweep. No database: it only reads DSNs and returns them."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from psycopg.conninfo import conninfo_to_dict

from boe_agent.commands import pipeline
from boe_agent.db import dumps

DSN_5433 = "postgresql://x:password-of-5433@127.0.0.1:1/x"
COPY_DSN = "postgresql://y:password-of-5434@127.0.0.1:2/postgres"


OURS = "-c lock_timeout=5min -c client_connection_check_interval=10s"


def _environment(data: Path, **changes: str) -> dict[str, str]:
    return {
        "BOE_AGENT_DSN": DSN_5433,
        pipeline.IMAGE_VARIABLE: "abc1234",
        pipeline.DATA_VARIABLE: str(data),
        pipeline.COPY_VARIABLE: COPY_DSN,
        **changes,
    }


def test_the_timeout_constants():
    assert pipeline.CONNECT_TIMEOUT == 10
    assert pipeline.LOCK_TIMEOUT == "5min"
    assert pipeline.CHECK_INTERVAL == "10s"


def test_the_daily_bdns_resweep_covers_180_days():
    # The owner chose the depth.
    assert pipeline.RESWEEP_DAYS == 180


def test_both_dsns_carry_the_three_session_timeouts(tmp_path: Path):
    config = pipeline.settings(_environment(tmp_path))

    for dsn, original in ((config.dsn, DSN_5433), (config.copy_dsn, COPY_DSN)):
        fragments = conninfo_to_dict(dsn)
        assert str(fragments["connect_timeout"]) == "10"
        assert fragments["options"] == OURS
        # The rest of the DSN stays as it was.
        original_parts = conninfo_to_dict(original)
        for key, value in original_parts.items():
            assert fragments[key] == value


def test_the_dsn_options_are_kept_and_ours_go_after(tmp_path: Path):
    own = DSN_5433 + "?options=-c%20search_path%3Dpublic"

    config = pipeline.settings(_environment(tmp_path, BOE_AGENT_DSN=own))

    assert conninfo_to_dict(config.dsn)["options"] == f"-c search_path=public {OURS}"


def test_pgoptions_from_env_is_not_lost_when_dsn_gets_options(tmp_path: Path):
    config = pipeline.settings(_environment(tmp_path, PGOPTIONS="-c work_mem=8MB"))

    assert conninfo_to_dict(config.dsn)["options"] == f"-c work_mem=8MB {OURS}"


def test_a_connect_timeout_in_the_dsn_beats_ours(tmp_path: Path):
    own = DSN_5433 + "?connect_timeout=3"

    config = pipeline.settings(_environment(tmp_path, BOE_AGENT_DSN=own))

    assert str(conninfo_to_dict(config.dsn)["connect_timeout"]) == "3"
    assert str(conninfo_to_dict(config.copy_dsn)["connect_timeout"]) == "10"


def test_timeouts_do_not_show_in_the_configuration_repr(tmp_path: Path):
    config = pipeline.settings(_environment(tmp_path))

    text = repr(config)
    assert "connect_timeout" not in text and "lock_timeout" not in text
    assert "client_connection_check_interval" not in text
    assert "password-of-5433" not in text and "password-of-5434" not in text


def test_an_empty_variable_is_still_refused(tmp_path: Path):
    with pytest.raises(pipeline.IncompleteSettings, match="BOE_AGENT_DSN"):
        pipeline.settings(_environment(tmp_path, BOE_AGENT_DSN="  "))


def test_an_unreadable_dsn_is_refused_without_repeating_its_text(tmp_path: Path):
    with pytest.raises(pipeline.IncompleteSettings) as failure:
        pipeline.settings(_environment(tmp_path, BOE_AGENT_DSN="not=a=dsn crooked-password"))

    assert "BOE_AGENT_DSN" in str(failure.value)
    assert "crooked-password" not in str(failure.value)


def test_the_copy_databases_inherit_the_timeouts(tmp_path: Path):
    """`dumps` opens `postgres`, `<base>` and `<base>_new_database` from the copy's DSN: each carries
    the three timeouts, and the tools' environment carries none."""
    config = pipeline.settings(_environment(tmp_path))

    copy = config.copy_dsn
    for dsn in (dumps._at(copy, "postgres"), dumps._at(copy, dumps.SERVED_DATABASE),
                dumps.dsn_of_new(copy)):
        fragments = conninfo_to_dict(dsn)
        assert fragments["options"] == OURS
        assert str(fragments["connect_timeout"]) == "10"
    child = dumps.environment(copy)
    assert child.get("PGOPTIONS") == os.environ.get("PGOPTIONS")
    assert child.get("PGCONNECT_TIMEOUT") == os.environ.get("PGCONNECT_TIMEOUT")
