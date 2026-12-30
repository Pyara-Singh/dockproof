import os
from pathlib import Path

os.environ["DOCKPROOF_ENVIRONMENT"] = "test"
os.environ["DOCKPROOF_DATABASE_URL"] = os.environ.get(
    "DOCKPROOF_TEST_DATABASE_URL", "sqlite+aiosqlite:///./DockProof-test.db"
)
os.environ["DOCKPROOF_LLM_PROVIDER"] = "deterministic"
os.environ["DOCKPROOF_QUEUE_BACKEND"] = "memory"


def pytest_sessionstart(session):
    del session
    Path("DockProof-test.db").unlink(missing_ok=True)


def pytest_sessionfinish(session, exitstatus):
    del session, exitstatus
    try:
        Path("DockProof-test.db").unlink(missing_ok=True)
    except PermissionError:
        # Windows can briefly retain SQLite handles while async cleanup completes.
        pass
