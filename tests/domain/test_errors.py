"""The HTTP client, the migration runner and the taxonomy load share one exception base."""

import pytest

from boe_agent.db.migrations import AlteredMigration
from boe_agent.db.taxonomies import BatchWithDuplicateId, EmptyBatch
from boe_agent.domain.errors import IngestError, HardStop
from boe_agent.network.client import (
    ExpectedAbsence,
    WAFBlock,
    Client,
    SourceError,
    InvalidResponse,
)

#: At least one of each hierarchy.
INGEST_FAILURES = [
    WAFBlock,
    ExpectedAbsence,
    InvalidResponse,
    SourceError,
    AlteredMigration,
    BatchWithDuplicateId,
    EmptyBatch,
]


class TestCommonBase:
    @pytest.mark.parametrize(
        "raised", INGEST_FAILURES, ids=lambda e: e.__name__
    )
    def test_one_except_catches_the_failures_of_all_three_units(self, raised):
        """A caller can write one `except` for an expected ingest failure."""
        with pytest.raises(IngestError):
            raise raised("test failure")

    def test_the_previous_hierarchies_still_stand(self):
        assert issubclass(WAFBlock, SourceError)
        assert issubclass(ExpectedAbsence, SourceError)
        assert issubclass(InvalidResponse, SourceError)

    def test_an_api_usage_error_is_not_an_ingest_failure(self):
        """`retries=0` is a bug of the caller to fix, not a condition of the source to report."""
        with pytest.raises(ValueError) as exc:
            Client(retries=0)

        assert not isinstance(exc.value, IngestError)


class TestHardStop:
    def test_it_is_an_ingest_failure_and_not_a_source_failure(self):
        """A hard stop is a bug of ours: an `IngestError`, and not a `SourceError`."""
        assert issubclass(HardStop, IngestError)
        assert not issubclass(HardStop, SourceError)
        assert not issubclass(SourceError, HardStop)
