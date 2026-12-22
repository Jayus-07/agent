from backend.memory.failure_history import add_failure, public_failures


def test_failure_is_deduplicated_and_cannot_echo_internal_fields():
    rows = add_failure(None, "request-1", "test-trace", "UPSTREAM_UNAVAILABLE")
    assert add_failure(rows, "request-1", "other-trace", "TIMEOUT") is None
    projection, = public_failures(rows)
    assert projection["failure_status"] == "unavailable"
    assert projection["role"] == "assistant"
    assert projection["content"] == ""
    assert set(projection) == {"id", "role", "content", "created_at", "failure_status"}
    assert "request-1" not in str(projection) and "test-trace" not in str(projection)


def test_failure_receipts_are_bounded_and_unknown_codes_are_generic():
    rows = None
    for n in range(25):
        rows = add_failure(rows, f"request-{n}", f"trace-{n}", "private stack text")
    assert len(rows) == len(public_failures(rows)) == 20
    assert rows[0]["trace_id"] == "trace-5"
    assert public_failures(rows)[-1]["failure_status"] == "failed"
    assert "private stack text" not in str(rows)
    assert add_failure(rows, "", "trace", "TIMEOUT") is None



def test_failure_history_is_scoped_display_only_and_cannot_revive_deleted_session(monkeypatch):
    import asyncio

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from backend.memory import service as service_module
    from backend.memory.models.session import Base
    from backend.memory.repository.session_repo import SessionRepository

    async def scenario():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            factory = async_sessionmaker(engine, expire_on_commit=False)
            monkeypatch.setattr(service_module, "AsyncSessionLocal", factory)
            service = service_module.MemoryService()
            identity = dict(user_id="owner", tenant_id="tenant-a", product="agent")
            payload = dict(request_id="request-first", trace_id="synthetic-trace", error_code="TIMEOUT")
            async with factory() as db:
                await SessionRepository(db).get_or_create("session", **identity)
                await db.commit()
            await service.record_failed_attempt("session", **identity, **payload)
            await service.record_failed_attempt("session", **identity, **payload)
            for mismatch in ({"user_id": "other"}, {"tenant_id": "tenant-b"}, {"product": "travel"}):
                other = {**identity, **mismatch}
                await service.record_failed_attempt("session", **other, **{**payload, "request_id": "other"})
                assert (await service.get_session_messages(
                    "session", **other, include_failed_attempts=True,
                ))["messages"] == []
            assert (await service.get_session_messages("session", **identity))["messages"] == []
            displayed = await service.get_session_messages("session", **identity, include_failed_attempts=True)
            assert [m["failure_status"] for m in displayed["messages"]] == ["timeout"]
            async with factory() as db:
                repo = SessionRepository(db)
                assert await repo.load_messages("session") == []
                await repo.save_turn("session", " retry question ", "success")
                await db.commit()
            displayed = await service.get_session_messages("session", **identity, include_failed_attempts=True)
            assert [m["content"] for m in displayed["messages"]] == ["", " retry question ", "success"]
            async with factory() as db:
                assert await SessionRepository(db).delete("session")
                await db.commit()
            await service.record_failed_attempt("session", **identity, **{**payload, "request_id": "late"})
            deleted = await service.get_session_messages("session", **identity, include_failed_attempts=True)
            assert "error" in deleted and not deleted["messages"]
        finally:
            await engine.dispose()

    asyncio.run(scenario())
