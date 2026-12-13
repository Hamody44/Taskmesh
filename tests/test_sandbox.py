"""Remote sandbox execution: worker-token auth, claim/lease, results, retries,
lease recovery, script extraction. All external calls are mocked; the sandbox
worker itself is exercised against a local fake server, never a real one."""
from __future__ import annotations

import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app import tasks as task_service
from app.models import SandboxJob, Task


@pytest.fixture()
def client(session_factory, monkeypatch):
    from fastapi.testclient import TestClient

    from app.db import get_session
    from app.main import app
    from app.routing import RoutingDecision

    monkeypatch.setenv("WORKER_TOKEN", "test-worker-token")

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
    monkeypatch.setattr(
        "app.tasks.recommend_executor",
        lambda task_id, prompt: RoutingDecision("gemini", "gemini-3.5-flash-lite", "test"),
    )
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
    app.dependency_overrides.pop(get_session, None)


def _headers(token: str = "test-worker-token") -> dict:
    return {"X-Worker-Token": token}


def _add_sandbox_task(session_factory, task_id: str = "sb-1",
                      status: str = "sandbox_wait") -> Task:
    with session_factory() as session:
        task = Task(id=task_id, prompt="مهمة سكربت", status=status,
                    recommended_executor="gemini", created_at=1.0, max_attempts=3,
                    drive_artifacts=[], sandbox=True, result="print('مرحبا')")
        session.add(task)
        session.commit()
    return task


def _add_job(session_factory, task_id: str = "sb-1", job_id: str = "job-1",
             status: str = "queued", **kwargs) -> SandboxJob:
    defaults: dict = dict(attempt_count=0, max_attempts=3, created_at=1.0)
    defaults.update(kwargs)
    with session_factory() as session:
        job = SandboxJob(id=job_id, task_id=task_id, script="print('مرحبا')",
                         status=status, **defaults)
        session.add(job)
        session.commit()
    return job


# ---------- auth: fail closed ----------

def test_claim_requires_token_when_configured(client, session_factory):
    _add_sandbox_task(session_factory)
    _add_job(session_factory)
    response = client.post("/api/worker/sandbox/claim", json={"worker_id": "w1"})
    assert response.status_code == 401


def test_claim_disabled_without_worker_token(client, session_factory, monkeypatch):
    monkeypatch.setenv("WORKER_TOKEN", "")
    response = client.post("/api/worker/sandbox/claim",
                           json={"worker_id": "w1"}, headers=_headers())
    assert response.status_code == 503


def test_wrong_token_is_rejected(client, session_factory):
    response = client.post("/api/worker/sandbox/claim",
                           json={"worker_id": "w1"}, headers=_headers("wrong"))
    assert response.status_code == 401


# ---------- claim / lease ----------

def test_claim_leases_queued_job(client, session_factory):
    _add_sandbox_task(session_factory)
    _add_job(session_factory)
    response = client.post("/api/worker/sandbox/claim",
                           json={"worker_id": "w1"}, headers=_headers())
    assert response.status_code == 200
    body = response.json()
    assert body["job"]["task_id"] == "sb-1"
    assert body["job"]["script"] == "print('مرحبا')"
    with session_factory() as session:
        job = session.get(SandboxJob, "job-1")
        assert job.status == "running"
        assert job.worker_id == "w1"
        assert job.attempt_count == 1
        assert job.lease_until is not None


def test_claim_does_not_hand_out_running_job_twice(client, session_factory):
    _add_sandbox_task(session_factory)
    _add_job(session_factory)
    first = client.post("/api/worker/sandbox/claim",
                        json={"worker_id": "w1"}, headers=_headers()).json()
    second = client.post("/api/worker/sandbox/claim",
                         json={"worker_id": "w2"}, headers=_headers()).json()
    assert first["job"] is not None
    assert second["job"] is None


def test_result_requires_token(client, session_factory):
    response = client.post("/api/worker/sandbox/result",
                           json={"job_id": "job-1", "exit_code": 0, "output": "x"})
    assert response.status_code == 401


# ---------- results ----------

def test_successful_result_completes_task(client, session_factory):
    _add_sandbox_task(session_factory)
    _add_job(session_factory)
    response = client.post("/api/worker/sandbox/result", json={
        "job_id": "job-1", "exit_code": 0, "output": "مرحبا",
        "worker_id": "w1",
    }, headers=_headers())
    assert response.status_code == 200
    assert response.json() == {"status": "completed"}
    with session_factory() as session:
        job = session.get(SandboxJob, "job-1")
        assert job.status == "completed"
        assert job.exit_code == 0
        task = session.get(Task, "sb-1")
        assert task.status == "completed"
        assert "--- نتيجة التنفيذ في بيئة التنفيذ ---" in task.result
        assert "مرحبا" in task.result
        assert task.drive_status == "pending"


def test_nonzero_exit_schedules_retry_then_fails(client, session_factory):
    _add_sandbox_task(session_factory)
    _add_job(session_factory)
    first = client.post("/api/worker/sandbox/result", json={
        "job_id": "job-1", "exit_code": 1, "worker_id": "w1",
    }, headers=_headers())
    assert first.json() == {"status": "queued"}
    with session_factory() as session:
        job = session.get(SandboxJob, "job-1")
        assert job.status == "queued"
        assert job.next_attempt_at is not None

    with session_factory() as session:
        job = session.get(SandboxJob, "job-1")
        job.attempt_count = job.max_attempts
        job.next_attempt_at = None
        session.commit()
    claimed = client.post("/api/worker/sandbox/claim",
                          json={"worker_id": "w1"}, headers=_headers()).json()
    assert claimed["job"]["id"] == "job-1"
    final = client.post("/api/worker/sandbox/result", json={
        "job_id": "job-1", "exit_code": 1, "worker_id": "w1",
    }, headers=_headers())
    assert final.json() == {"status": "failed"}
    with session_factory() as session:
        job = session.get(SandboxJob, "job-1")
        assert job.status == "failed"
        task = session.get(Task, "sb-1")
        assert task.status == "failed"


def test_unknown_job_result_is_404(client, session_factory):
    response = client.post("/api/worker/sandbox/result", json={
        "job_id": "nope", "exit_code": 0, "output": "x",
    }, headers=_headers())
    assert response.status_code == 404


def test_output_is_capped(client, session_factory, monkeypatch):
    monkeypatch.setenv("SANDBOX_MAX_OUTPUT_CHARS", "5000")
    _add_sandbox_task(session_factory)
    _add_job(session_factory)
    client.post("/api/worker/sandbox/result", json={
        "job_id": "job-1", "exit_code": 0, "output": "x" * 100_000,
        "worker_id": "w1",
    }, headers=_headers())
    with session_factory() as session:
        job = session.get(SandboxJob, "job-1")
        assert len(job.output) <= 5000


# ---------- lease recovery ----------

def test_expired_lease_is_requeued(session_factory):
    _add_sandbox_task(session_factory)
    _add_job(session_factory, status="running", lease_until=time.time() - 10,
             worker_id="dead-worker", attempt_count=1)
    with session_factory() as session:
        recovered = task_service.recover_sandbox_leases(session)
        session.commit()
    assert recovered == 1
    with session_factory() as session:
        job = session.get(SandboxJob, "job-1")
        assert job.status == "queued"
        assert job.next_attempt_at is not None


def test_expired_lease_at_cap_fails_task(session_factory):
    _add_sandbox_task(session_factory)
    _add_job(session_factory, status="running", lease_until=time.time() - 10,
             attempt_count=3)
    with session_factory() as session:
        task_service.recover_sandbox_leases(session)
        session.commit()
    with session_factory() as session:
        job = session.get(SandboxJob, "job-1")
        assert job.status == "failed"
        assert session.get(Task, "sb-1").status == "failed"


def test_live_lease_is_not_recovered(session_factory):
    _add_sandbox_task(session_factory)
    _add_job(session_factory, status="running", lease_until=time.time() + 500)
    with session_factory() as session:
        assert task_service.recover_sandbox_leases(session) == 0
        assert session.get(SandboxJob, "job-1").status == "running"


# ---------- cancel ----------

def test_cancelling_sandbox_task_cancels_pending_jobs(client, session_factory):
    created = client.post("/api/tasks", json={
        "prompt": "مهمة سكربت", "sandbox": True,
    }).json()
    with session_factory() as session:
        task = session.get(Task, created["id"])
        assert task.sandbox is True
        assert "كتلة كود واحدة" in task.prompt
        job = SandboxJob(id="job-c", task_id=task.id, script="print(1)",
                         status="queued", attempt_count=0, max_attempts=3,
                         created_at=1.0)
        session.add(job)
        session.commit()

    response = client.post(f"/api/tasks/{created['id']}/cancel")
    assert response.status_code == 200
    with session_factory() as session:
        assert session.get(SandboxJob, "job-c").status == "cancelled"


# ---------- script extraction & model pipeline ----------

def test_extract_script_fenced_and_unfenced():
    assert task_service.extract_script("```python\nprint(1)\n```") == "print(1)"
    assert task_service.extract_script("شرح\n```py\nprint(1)\n```\nبعد") == "print(1)"
    assert task_service.extract_script("print(2)") == "print(2)"
    assert task_service.extract_script("   ") is None


def test_sandbox_task_creates_job_instead_of_completing(session_factory, monkeypatch):
    from app import worker

    monkeypatch.setitem(worker.EXECUTE, "gemini",
                        lambda prompt, model=None: "```python\nprint('النتيجة')\n```")
    with session_factory() as session:
        session.add(Task(id="sb-2", prompt="مهمة", status="queued",
                         recommended_executor="gemini", created_at=1.0,
                         max_attempts=3, drive_artifacts=[], sandbox=True))
        session.commit()

    active: dict[str, threading.Thread] = {}
    worker.run_dispatch_cycle(session_factory, active, threading.Lock())
    for thread in list(active.values()):
        thread.join(timeout=10)

    with session_factory() as session:
        task = session.get(Task, "sb-2")
        assert task.status == "sandbox_wait"
        assert task.result == "print('النتيجة')"
        jobs = list(session.query(SandboxJob).all())
        assert len(jobs) == 1
        assert jobs[0].status == "queued"
        assert jobs[0].task_id == "sb-2"


def test_sandbox_task_without_script_retries(session_factory, monkeypatch):
    from app import worker

    monkeypatch.setitem(worker.EXECUTE, "gemini", lambda prompt, model=None: "لا سكربت هنا")
    with session_factory() as session:
        session.add(Task(id="sb-3", prompt="مهمة", status="queued",
                         recommended_executor="gemini", created_at=1.0,
                         max_attempts=3, drive_artifacts=[], sandbox=True))
        session.commit()

    active: dict[str, threading.Thread] = {}
    worker.run_dispatch_cycle(session_factory, active, threading.Lock())
    for thread in list(active.values()):
        thread.join(timeout=10)

    with session_factory() as session:
        task = session.get(Task, "sb-3")
        assert task.status == "retry_wait"
        assert session.query(SandboxJob).count() == 0


# ---------- sandbox_worker.py against a live local server ----------

def test_sandbox_worker_runs_script_and_reports():
    import sandbox_worker

    received: dict = {}

    class Fake(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length", 0))
            import json
            payload = json.loads(self.rfile.read(length) or b"{}")
            if self.path == "/api/worker/sandbox/claim":
                if not received.get("claimed"):
                    received["claimed"] = True
                    body = {"job": {"id": "j1", "task_id": "t1",
                                    "script": "print(21 * 2)"}}
                else:
                    body = {"job": None}
            else:
                received["result"] = payload
                body = {"status": "completed"}
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = HTTPServer(("127.0.0.1", 0), Fake)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        exit_code, output = sandbox_worker._run_script("print(21 * 2)")
        assert exit_code == 0
        assert output.strip() == "42"
    finally:
        server.shutdown()


def test_needs_sandbox_detection():
    from app.tasks import needs_sandbox
    for yes in ["make a godot project", "run this python script",
                "شغّل سكربت بايثون يحسب الفيبوناتشي", "نفذ الكود التالي"]:
        assert needs_sandbox(yes), yes
    for no in ["write a poem about the sea", "اشرح لي الفرق بين TCP و UDP",
               "summarize this article", "Export with Blender",
               "اكتب مشهد في Blender", "Explain blender -b --python-console"]:
        assert not needs_sandbox(no), no


def _job_for(session_factory, task_id: str, script: str = "open('missing.txt')") -> str:
    with session_factory() as session:
        job = task_service.create_sandbox_job(session, task_id, script)
        job.status = "running"
        job.attempt_count = 1
        session.commit()
        return job.id


def test_script_failure_goes_back_to_model_with_error(session_factory):
    _add_sandbox_task(session_factory, "fb-1")
    job_id = _job_for(session_factory, "fb-1")
    with session_factory() as session:
        task = session.get(Task, "fb-1")
        task.attempt_count = 1
        session.commit()
        task_service.fail_sandbox_job(
            session, job_id, "exit code 1: FileNotFoundError: missing.txt", "w1")
        session.commit()
    with session_factory() as session:
        task = session.get(Task, "fb-1")
        job = session.get(SandboxJob, job_id)
        assert job.status == "failed"
        assert task.status == "queued"
        assert "FileNotFoundError: missing.txt" in task.prompt
        assert "open('missing.txt')" in task.prompt
        assert task_service.FEEDBACK_MARKER in task.prompt


def test_feedback_block_is_replaced_not_stacked(session_factory):
    _add_sandbox_task(session_factory, "fb-2")
    for error in ("exit code 1: first error", "exit code 1: second error"):
        job_id = _job_for(session_factory, "fb-2")
        with session_factory() as session:
            task = session.get(Task, "fb-2")
            task.status = "sandbox_wait"
            task.attempt_count = 1
            session.commit()
            task_service.fail_sandbox_job(session, job_id, error, "w1")
            session.commit()
    with session_factory() as session:
        prompt = session.get(Task, "fb-2").prompt
        assert prompt.count(task_service.FEEDBACK_MARKER) == 1
        assert "second error" in prompt and "first error" not in prompt


def test_infrastructure_error_keeps_plain_requeue(session_factory):
    _add_sandbox_task(session_factory, "fb-3")
    job_id = _job_for(session_factory, "fb-3")
    with session_factory() as session:
        task_service.fail_sandbox_job(session, job_id, "bridge error: URLError", "w1")
        session.commit()
    with session_factory() as session:
        assert session.get(SandboxJob, job_id).status == "queued"
        assert session.get(Task, "fb-3").status == "sandbox_wait"


def test_no_feedback_retry_when_task_out_of_attempts(session_factory):
    _add_sandbox_task(session_factory, "fb-4")
    job_id = _job_for(session_factory, "fb-4")
    with session_factory() as session:
        session.get(Task, "fb-4").attempt_count = 3
        session.get(SandboxJob, job_id).attempt_count = 3
        session.commit()
        task_service.fail_sandbox_job(session, job_id, "exit code 1: boom", "w1")
        session.commit()
    with session_factory() as session:
        assert session.get(Task, "fb-4").status == "failed"
