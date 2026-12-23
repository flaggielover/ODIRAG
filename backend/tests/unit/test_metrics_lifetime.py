"""An ORM-cached dialect may outlive a disposed application engine."""

import gc
import weakref

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from app.metrics import MetricsRegistry


def test_cached_dialect_does_not_hold_disposed_app_collectors():
    engine = create_engine("sqlite://")
    registry = MetricsRegistry()
    registry.attach_database_engine(engine)
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))
        with pytest.raises(DBAPIError):
            connection.execute(text("SELECT * FROM absent_table"))
    assert len(registry.database_duration_samples) == 1
    assert registry.prometheus_registry.get_sample_value("odirag_database_query_errors_total") == 1
    cached = engine.dialect
    ref = weakref.ref(registry.prometheus_registry)
    engine.dispose()
    del connection, engine, registry
    gc.collect()
    assert cached.name == "sqlite"
    assert ref() is None
