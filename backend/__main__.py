"""Запуск миграций, локального сервера и обработчика одной командой."""

import os
import subprocess
import sys

from backend.app.config import PROJECT_ROOT


def main():
    os.chdir(PROJECT_ROOT)
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True)
    processes = []
    try:
        processes.append(subprocess.Popen([sys.executable, "-m", "backend.app.worker"]))
        processes.append(subprocess.Popen([
            sys.executable, "-m", "uvicorn", "backend.app.main:app", "--host", "127.0.0.1", "--port", "8000",
        ]))
        print("Visual Dataset Scope: http://127.0.0.1:8000 (Ctrl+C для остановки)", flush=True)
        while True:
            for process in processes:
                try:
                    code = process.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    continue
                if code:
                    raise SystemExit(code)
                return
    except KeyboardInterrupt:
        pass
    finally:
        for process in reversed(processes):
            if process.poll() is None:
                process.terminate()
        for process in processes:
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == "__main__":
    main()
