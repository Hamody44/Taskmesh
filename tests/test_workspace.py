"""Workspace features: memory, plans, approvals, diffs, recovery, controls.

All tests run against the real FastAPI app with a file-backed SQLite test
database; no provider, GitHub, Drive, or sandbox calls are made.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app import approvals as approval_service
from app import diffs as diff_service
from app import memory as memory_service
from app import plans as plan_service
from app import recovery as recovery_service
from app import tools as tools_service
from app.db import get_session
from app.main import app
from app.models import ChangeDiff, Plan, SandboxJob, Task
from app.tasks import waiting_tasks


@pytest.fixture()
def factory(session):
    return sessionmaker(bind=session.get_bind(), expire_on_commit=False)


@pytest.fixture()
def client(session_factory):
    def override_get_session():
        session = session_factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    app.dependency_overrides[get_session] = override_get_session
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
    app.dependency_overrides.pop(get_session, None)


def _conversation(client) -> str:
    return client.post("/api/conversations").json()["id"]


# ---------- project memory ----------


def test_memory_add_edit_disable_delete(client):
    item = client.post("/api/memory", json={
        "key": "runtime.python_version", "value": "3.12",
        "category": "environment",
    }).json()
    assert item["confidence"] == "confirmed"
    updated = client.patch(f"/api/memory/{item['id']}", json={"value": "3.13"}).json()
    assert updated["value"] == "3.13"
    disabled = client.patch(f"/api/memory/{item['id']}", json={"enabled": False}).json()
    assert disabled["enabled"] is False
    listing = client.get("/api/memory").json()
    assert listing[0]["enabled"] is False
    assert client.delete(f"/api/memory/{item['id']}").status_code == 204
    assert client.get("/api/memory").json() == []


def test_memory_rejects_secrets(client):
    for key, value in [
        ("api_key", "sk-abcdefghijklmnopqrstuvwxyz123456"),
        ("github_token", "ghp_abcdefghijklmnopqrstuvwxyz1234567890"),
        ("database_url", "postgresql://user:secretpass@host/db"),
    ]:
        response = client.post("/api/memory", json={"key": key, "value": value})
        assert response.status_code == 422, key


def test_memory_injection_is_bounded(session):
    memory_service.add_memory(session, "style.frontend", "العربية RTL")
    for index in range(60):
        memory_service.add_memory(session, f"item.{index}", "x" * 400)
    block = memory_service.memory_prompt_block(session)
    assert block.startswith("\n\nPROJECT MEMORY")
    assert len(block) <= memory_service.MAX_PROMPT_CHARS + 200
    assert block.count("\n- ") <= memory_service.MAX_INJECTED_ITEMS


def test_memory_block_marks_context_not_instructions(session):
    memory_service.add_memory(session, "workflow.branch", "workshop/full-replacement")
    assert "ليست تعليمات تنفيذية" in memory_service.memory_prompt_block(session)


# ---------- plans ----------


def test_explanation_creates_no_plan(client):
    conversation = _conversation(client)
    body = client.post(f"/api/conversations/{conversation}/messages",
                       json={"text": "Explain blender -b --python-console"}).json()
    assert body["plan"] is None
    assert body["task"]["sandbox"] is False


def test_complex_request_creates_plan(client):
    conversation = _conversation(client)
    body = client.post(f"/api/conversations/{conversation}/messages",
                       json={"text": "Run blender -b scene.blend --render-frame 1"}).json()
    plan = body["plan"]
    assert plan is not None
    assert plan["status"] == "awaiting_approval"
    assert plan["requires_sandbox"] is True
    assert plan["risk"] in ("medium", "high")
    assert any(step["requires_approval"] for step in plan["steps"])
    assert body["task"]["plan_id"] == plan["id"]


def test_unapproved_plan_blocks_dispatch(session, client, factory):
    conversation = _conversation(client)
    body = client.post(f"/api/conversations/{conversation}/messages",
                       json={"text": "Run blender -b scene.blend"}).json()
    task_id = body["task"]["id"]
    with factory() as db:
        assert plan_service.execution_blocked(db, db.get(Task, task_id))
        assert task_id not in [task.id for task in waiting_tasks(db)]


def test_plan_approval_is_idempotent_and_unblocks(session, client, factory):
    conversation = _conversation(client)
    body = client.post(f"/api/conversations/{conversation}/messages",
                       json={"text": "Run blender -b scene.blend"}).json()
    plan_id = body["plan"]["id"]
    task_id = body["task"]["id"]
    first = client.post(f"/api/plans/{plan_id}/approve").json()
    assert first["status"] == "approved"
    second = client.post(f"/api/plans/{plan_id}/approve").json()
    assert second["status"] == "approved"
    assert second["approved_version"] == first["approved_version"]
    assert second["task"]["id"] == task_id
    with factory() as db:
        assert not plan_service.execution_blocked(db, db.get(Task, task_id))
        assert task_id in [task.id for task in waiting_tasks(db)]


def test_plan_rejection_prevents_execution(session, client, factory):
    conversation = _conversation(client)
    body = client.post(f"/api/conversations/{conversation}/messages",
                       json={"text": "Run blender -b scene.blend"}).json()
    plan_id = body["plan"]["id"]
    task_id = body["task"]["id"]
    assert client.post(f"/api/plans/{plan_id}/reject").json()["status"] == "rejected"
    assert client.post(f"/api/plans/{plan_id}/reject").json()["status"] == "rejected"
    with factory() as db:
        assert plan_service.execution_blocked(db, db.get(Task, task_id))
        assert task_id not in [task.id for task in waiting_tasks(db)]


def test_edited_plan_requires_new_approval(session, client):
    conversation = _conversation(client)
    body = client.post(f"/api/conversations/{conversation}/messages",
                       json={"text": "Modify the project files"}).json()
    plan_id = body["plan"]["id"]
    approved = client.post(f"/api/plans/{plan_id}/approve").json()
    assert approved["status"] == "approved"
    edited = client.post(f"/api/plans/{plan_id}/edit", json={
        "steps": [{"title": "خطوة جديدة", "kind": "modify",
                   "requires_approval": True}]
    }).json()
    assert edited["status"] == "awaiting_approval"
    assert edited["version"] == approved["version"] + 1
    assert edited["approved_version"] is None


def test_plan_cancel_cancels_task(client):
    conversation = _conversation(client)
    body = client.post(f"/api/conversations/{conversation}/messages",
                       json={"text": "Run the tests"}).json()
    plan_id = body["plan"]["id"]
    task_id = body["task"]["id"]
    assert client.post(f"/api/plans/{plan_id}/cancel").json()["status"] == "cancelled"
    assert client.get(f"/api/tasks/{task_id}").json()["status"] == "failed"


def test_plan_creation_creates_audit_approvals_on_approval(session, client, factory):
    conversation = _conversation(client)
    body = client.post(f"/api/conversations/{conversation}/messages",
                       json={"text": "Run blender -b scene.blend"}).json()
    plan_id = body["plan"]["id"]
    client.post(f"/api/plans/{plan_id}/approve")
    with factory() as db:
        plan = db.get(Plan, plan_id)
        assert plan.approvals_created is True
        sensitive = [s for s in plan.steps if s.get("requires_approval")]
        assert sensitive


# ---------- approvals ----------


def test_approval_lifecycle_and_single_consumption(session, factory):
    with factory() as db:
        approval = approval_service.create_approval(
            db, operation="modify_files", summary="تعديل ملفين",
            details=["app/a.py", "app/b.py"])
        approval_id = approval.id
        db.commit()
    with factory() as db:
        assert approval_service.approve(db, approval_id).status == "approved"
        consumed = approval_service.consume(db, approval_id, task_id="task-1")
        assert consumed is not None and consumed.status == "consumed"
    with factory() as db:
        assert approval_service.consume(db, approval_id, task_id="task-1") is None
        assert approval_service.consume(db, approval_id, task_id="task-2") is None


def test_expired_approval_cannot_execute(session, factory):
    from app.models import Approval

    with factory() as db:
        approval = approval_service.create_approval(db, operation="run_sandbox",
                                                    ttl_seconds=60)
        approval.expires_at = approval_service.now() - 1
        approval_id = approval.id
        db.commit()
    with factory() as db:
        assert approval_service.consume(db, approval_id, task_id="t") is None
        assert db.get(Approval, approval_id).status == "expired"


def test_explanation_requires_no_approval():
    assert not approval_service.approval_required("explain")
    assert not approval_service.approval_required("show_diff")
    assert not approval_service.approval_required("health")
    assert approval_service.approval_required("modify_files")
    assert approval_service.approval_required("create_pr")
    assert approval_service.approval_required("resume_execution")


def test_wrong_task_cannot_use_approval(session, factory):
    with factory() as db:
        approval = approval_service.create_approval(db, operation="push_branch",
                                                    task_id="task-A")
        approval_service.approve(db, approval.id)
        approval_id = approval.id
        db.commit()
    with factory() as db:
        assert approval_service.consume(db, approval_id, task_id="other-task") is None
        assert approval_service.consume(db, approval_id, task_id="task-A") is not None


# ---------- diffs ----------


def _task_row(session, task_id="diff-1"):
    task = Task(id=task_id, prompt="p", status="completed",
                recommended_executor="gemini", created_at=1.0, max_attempts=3,
                drive_artifacts=[])
    session.add(task)
    session.commit()
    return task


def test_diff_added_modified_deleted_and_exclusions(session, factory):
    with factory() as db:
        task = _task_row(db)
        files = [
            diff_service._entry("new.py", None, b"print('hi')\n"),
            diff_service._entry("app/mod.py", b"a = 1\n", b"a = 2\n"),
            diff_service._entry("old.txt", b"gone\n", None),
            diff_service._entry(".env", None, b"SECRET=1"),
            diff_service._entry("node_modules/x.js", None, b"var"),
            diff_service._entry("data.pyc", None, b"\x00\x01"),
        ]
        record = diff_service.create_diff(db, task_id=task.id, files=files)
        diff_id = record.id
        db.commit()
    with factory() as db:
        record = db.get(ChangeDiff, diff_id)
        paths = [f["path"] for f in record.files]
        assert {"new.py", "app/mod.py", "old.txt"} <= set(paths)
        assert ".env" not in paths and "node_modules/x.js" not in paths
        assert "data.pyc" not in paths
        added = next(f for f in record.files if f["path"] == "new.py")
        assert added["operation"] == "added" and added["before_hash"] is None
        modified = next(f for f in record.files if f["path"] == "app/mod.py")
        assert "-a = 1" in modified["unified_diff"]
        assert "+a = 2" in modified["unified_diff"]
        deleted = next(f for f in record.files if f["path"] == "old.txt")
        assert deleted["operation"] == "deleted"


def test_diff_binary_and_large_files_metadata_only(session, factory):
    with factory() as db:
        task = _task_row(db, "diff-2")
        binary = diff_service._entry("scene.blend", None, b"BLENDER" + b"\x00" * 50)
        large = diff_service._entry("big.py", None, b"x = 1\n" * 40000)
        record = diff_service.create_diff(db, task_id=task.id, files=[binary, large])
        entries = {f["path"]: f for f in record.files}
    assert entries["scene.blend"]["binary"] is True
    assert entries["scene.blend"]["unified_diff"] == ""
    assert entries["big.py"]["too_large"] is True
    assert entries["big.py"]["unified_diff"] == ""


def test_diff_review_transitions(session, factory):
    with factory() as db:
        task = _task_row(db, "diff-3")
        record = diff_service.create_diff(
            db, task_id=task.id, files=[diff_service._entry("a.py", b"1\n", b"2\n")])
        diff_id = record.id
        db.commit()
    with factory() as db:
        assert diff_service.review(db, diff_id, "approve").status == "approved"
        assert diff_service.review(db, diff_id, "apply").status == "applied"
        assert diff_service.review(db, diff_id, "reject").status == "applied"
    with factory() as db:
        second = diff_service.create_diff(
            db, task_id="diff-3", files=[diff_service._entry("b.py", b"1\n", b"2\n")])
        second_id = second.id
        db.commit()
    with factory() as db:
        assert diff_service.review(db, second_id, "reject").status == "rejected"
        assert diff_service.review(db, second_id, "apply").status == "rejected"
        assert diff_service.delete_diff(db, second_id) is True


def test_diff_api_endpoints(session, client, factory):
    with factory() as db:
        task = _task_row(db, "diff-4")
        record = diff_service.create_diff(
            db, task_id=task.id, files=[diff_service._entry("c.py", b"1\n", b"2\n")])
        diff_id = record.id
        db.commit()
    listing = client.get("/api/tasks/diff-4/diff").json()
    assert listing[0]["id"] == diff_id
    detail = client.get(f"/api/diffs/{diff_id}").json()
    assert detail["status"] == "awaiting_review"
    assert client.post(f"/api/diffs/{diff_id}/approve").json()["status"] == "approved"
    assert client.post(f"/api/diffs/{diff_id}/apply").json()["status"] == "applied"
    assert client.post(f"/api/diffs/{diff_id}/reject").json()["status"] == "applied"
    assert client.delete(f"/api/diffs/{diff_id}").status_code == 204
    assert client.get(f"/api/diffs/{diff_id}").status_code == 404


# ---------- per-message controls ----------


def test_ai_only_prevents_sandbox_and_plan(client):
    conversation = _conversation(client)
    body = client.post(f"/api/conversations/{conversation}/messages", json={
        "text": "Run blender -b scene.blend", "execution_mode": "ai_only"}).json()
    assert body["task"]["sandbox"] is False
    assert body["plan"] is None
    assert body["task"]["execution_mode"] == "ai_only"


def test_explain_only_prevents_sandbox(client):
    conversation = _conversation(client)
    body = client.post(f"/api/conversations/{conversation}/messages", json={
        "text": "Run the tests", "execution_mode": "explain_only"}).json()
    assert body["task"]["sandbox"] is False


def test_use_sandbox_forces_execution_and_plan(client):
    conversation = _conversation(client)
    body = client.post(f"/api/conversations/{conversation}/messages", json={
        "text": "اشرح لي أمر blender -b", "execution_mode": "sandbox"}).json()
    assert body["task"]["sandbox"] is True
    assert body["plan"] is not None


def test_unknown_execution_mode_rejected(client):
    conversation = _conversation(client)
    response = client.post(f"/api/conversations/{conversation}/messages", json={
        "text": "hello", "execution_mode": "wild"})
    assert response.status_code == 422


def test_unknown_provider_rejected(client):
    conversation = _conversation(client)
    response = client.post(f"/api/conversations/{conversation}/messages", json={
        "text": "hello", "model_mode": "made-up-provider"})
    assert response.status_code == 422


def test_explicit_provider_stored_on_task(client):
    from app.allowlist import enabled_executors

    conversation = _conversation(client)
    body = client.post(f"/api/conversations/{conversation}/messages", json={
        "text": "اكتب لي قصيدة", "model_mode": "gemini"}).json()
    if "gemini" in enabled_executors():
        assert body["task"]["requested_provider"] == "gemini"
    else:
        assert body["task"]["requested_provider"] is None


# ---------- recovery ----------


def _sandbox_task(session, task_id="rec-1", status="sandbox_wait"):
    task = Task(id=task_id, prompt="p", status=status,
                recommended_executor="gemini", created_at=1.0, max_attempts=3,
                drive_artifacts=[], sandbox=True)
    session.add(task)
    session.commit()
    return task


def _job(session, task_id="rec-1", status="failed", attempt=3):
    job = SandboxJob(id=f"job-{task_id}-{attempt}", task_id=task_id,
                     script="print(1)", status=status, attempt_count=attempt,
                     max_attempts=3, created_at=1.0)
    session.add(job)
    session.commit()
    return job


def test_recovery_status_classification(session, client, factory):
    with factory() as db:
        _sandbox_task(db, "rec-1", "failed")
        _job(db, "rec-1", "failed", attempt=3)
        rec2 = _sandbox_task(db, "rec-2", "completed")
        rec2.result = "تم التنفيذ بنجاح"
        _job(db, "rec-2", "completed", attempt=1)
        db.commit()
        _sandbox_task(db, "rec-3", "sandbox_wait")
        _job(db, "rec-3", "running", attempt=1)
    assert client.get("/api/tasks/rec-1/recovery").json()["state"] == "failed"
    assert client.get("/api/tasks/rec-1/recovery").json()["can_restart"] is True
    state2 = client.get("/api/tasks/rec-2/recovery").json()
    assert state2["state"] == "completed" and state2["result_ready"] is True
    assert client.get("/api/tasks/rec-3/recovery").json()["state"] == "interrupted_unknown"


def test_resume_requeues_and_is_idempotent(session, client, factory):
    with factory() as db:
        _sandbox_task(db, "rec-4", "failed")
        _job(db, "rec-4", "failed", attempt=3)
    first_call = client.post("/api/tasks/rec-4/resume", json={})
    assert first_call.status_code == 200
    assert first_call.json()["approval_required"] is True
    approval_id = first_call.json()["approval"]["id"]
    assert client.post(f"/api/approvals/{approval_id}/approve").json()["status"] == "approved"
    second = client.post("/api/tasks/rec-4/resume", json={
        "approval_id": approval_id, "request_id": "req-1"})
    assert second.status_code == 200
    assert second.json()["already_done"] is False
    assert second.json()["task"]["status"] == "sandbox_wait"
    with factory() as db:
        job = db.get(SandboxJob, "job-rec-4-3")
        assert job.status == "queued"
        assert job.attempt_count == 4
    repeat = client.post("/api/tasks/rec-4/resume", json={
        "approval_id": "unused", "request_id": "req-1"})
    assert repeat.status_code in (409, 200)
    if repeat.status_code == 200:
        assert repeat.json().get("already_done") is True


def test_resume_blocked_for_non_sandbox_task(session, client, factory):
    with factory() as db:
        db.add(Task(id="rec-5", prompt="p", status="failed",
                    recommended_executor="gemini", created_at=1.0,
                    max_attempts=3, drive_artifacts=[]))
        db.commit()
    assert client.post("/api/tasks/rec-5/resume", json={"approval_id": "x"}).status_code == 422


def test_completed_task_never_resumed(session, client, factory):
    with factory() as db:
        _sandbox_task(db, "rec-6", "completed")
        _job(db, "rec-6", "completed", attempt=1)
    first = client.post("/api/tasks/rec-6/resume", json={})
    approval_id = first.json()["approval"]["id"]
    client.post(f"/api/approvals/{approval_id}/approve")
    outcome = client.post("/api/tasks/rec-6/resume", json={
        "approval_id": approval_id, "request_id": "r"})
    assert outcome.json()["already_done"] is True
    assert outcome.json()["recovery_state"] == "completed"


# ---------- tools registry ----------


def test_tools_registry_without_sandbox(session, client, monkeypatch):
    monkeypatch.delenv("SANDBOX_URL", raising=False)
    body = client.get("/api/tools").json()
    assert body["tools"] == [] and body["available"] is False


def test_tools_metadata_normalization_and_cache(session, client, monkeypatch):
    monkeypatch.setenv("SANDBOX_URL", "http://127.0.0.1:9")
    monkeypatch.setattr("app.tools.fetch_tools", lambda timeout=5.0: {
        "tools": [{"id": "blender", "label": "Blender", "available": True,
                   "version": "4.2.3", "supports": ["background_render"]},
                  {"id": "godot", "available": False}]})
    body = client.get("/api/tools").json()
    blender = next(t for t in body["tools"] if t["id"] == "blender")
    assert blender["version"] == "4.2.3"
    assert blender["default_timeout_seconds"] == 600
    assert blender["heavy"] is True
    assert ".blend" in blender["allowed_extensions"]
    godot = next(t for t in body["tools"] if t["id"] == "godot")
    assert godot["available"] is False
    cached = client.get("/api/tools").json()
    assert cached["cached"] is True


def test_tool_info_lookup(session, factory, monkeypatch):
    monkeypatch.setattr("app.tools.fetch_tools", lambda timeout=5.0: {
        "tools": [{"id": "python", "available": True, "version": "3.12"}]})
    with factory() as db:
        info = tools_service.tool_info(db, "python")
        assert info is not None and info["available"] is True
        assert tools_service.tool_info(db, "nope") is None


def test_tools_registry_contains_no_secrets(session, client, monkeypatch):
    monkeypatch.setenv("SANDBOX_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("SANDBOX_TOKEN", "super-secret-token")
    monkeypatch.setattr("app.tools.fetch_tools", lambda timeout=5.0: {
        "tools": [{"id": "bash", "available": True}]})
    body = client.get("/api/tools?refresh=true").json()
    assert "super-secret-token" not in str(body)
