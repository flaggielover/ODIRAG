"""Exercise both authenticated routes with the same stored trace."""

import pytest
from sqlalchemy import update

from app.models import User


@pytest.mark.parametrize("detail", [False, True])
async def test_trace_visibility_follows_current_database_role(app, client, auth_headers, detail):
    created = await client.post("/api/chat", headers=auth_headers, json={"query": "测试问题"})
    assert created.status_code == 200
    trace_id = created.json()["trace_id"]
    path = "/api/chat/traces" + (f"/{trace_id}" if detail else "")

    async def read():
        response = await client.get(path, headers=auth_headers)
        assert response.status_code == 200
        rows = [response.json()] if detail else response.json()
        row = next(item for item in rows if item["trace_id"] == trace_id)
        assert "capabilities" not in row["stage_status_json"]
        assert "capabilities" not in row["evidence_decision_json"]
        return row["capabilities"]

    for admin in (True, False, True):
        async with app.state.database.session_factory() as session:
            await session.execute(update(User).values(is_superuser=admin))
            await session.commit()
        assert len(await read()) == (5 if admin else 0)
