"""Launch all 8 DocAgent microservices locally as independent processes."""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent

SERVICES = [
    ("hr-data-product", 8011),
    ("procurement-data-product", 8012),
    ("finance-data-product", 8013),
    ("mcp-service", 8005),
    ("evaluation-service", 8004),
    ("extraction-service", 8003),
    ("document-processing-service", 8002),
    ("ingestion-service", 8001),
]


def wait_for_health(name: str, port: int, timeout: float = 20.0) -> bool:
    deadline = time.monotonic() + timeout
    url = f"http://localhost:{port}/health"
    while time.monotonic() < deadline:
        try:
            r = httpx.get(url, timeout=1.0)
            if r.status_code == 200:
                return True
        except Exception:
            pass
        time.sleep(0.3)
    print(f"[warn] {name} did not become healthy on :{port} within {timeout}s")
    return False


def main() -> None:
    python = sys.executable
    procs: list[tuple[str, subprocess.Popen]] = []

    def shutdown(*_args) -> None:
        print("\nStopping all services...")
        for _name, p in procs:
            if p.poll() is None:
                p.terminate()
        for _name, p in procs:
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()
        sys.exit(0)

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    print("Starting DocAgent microservices (local mode)...")
    for name, port in SERVICES:
        svc_dir = ROOT / "services" / name
        env = os.environ.copy()
        env["PYTHONPATH"] = os.pathsep.join([str(ROOT), str(svc_dir)])
        env.setdefault("CLOUD_MODE", "local")
        env.setdefault("TEXTRACT_MODE", "mock")
        env.setdefault("LLM_MODE", "mock")
        proc = subprocess.Popen(
            [python, "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", str(port)],
            cwd=str(svc_dir),
            env=env,
        )
        procs.append((name, proc))
        print(f"  -> {name} starting on http://localhost:{port}")

    print("Waiting for health checks...")
    for name, port in SERVICES:
        ok = wait_for_health(name, port)
        print(f"  [{'OK' if ok else '!!'}] {name} (:{port})")

    print("\nAll services up. Press Ctrl+C to stop.")
    while True:
        time.sleep(1.0)
        for name, p in procs:
            if p.poll() is not None:
                print(f"[error] {name} exited unexpectedly with code {p.returncode}")
                shutdown()


if __name__ == "__main__":
    main()
