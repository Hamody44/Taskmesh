"""Deployment entry point for the workshop background worker.

Run this as a second persistent process/service (e.g. a second Codnex app
whose "APP PY FILE" is this file, or a supervisor command if the plan
supports one). It shares DATABASE_URL and the other environment variables
with the web service.
"""
from __future__ import annotations

from app.worker import run_worker_loop

if __name__ == "__main__":
    run_worker_loop()
