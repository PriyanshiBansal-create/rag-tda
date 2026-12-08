"""Start RAG-SLCM:  python run.py   (then open http://localhost:8000)"""
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)  # so "python C:\\path\\to\\run.py" works from any folder
sys.path.insert(0, str(ROOT))

try:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")  # before reading HOST/PORT
except ImportError:
    sys.exit("Dependencies are not installed. Run:  pip install -r requirements.txt")

import uvicorn  # noqa: E402

if __name__ == "__main__":
    # Keep downloaded embedding/reranking models on the persistent data volume in hosted deployments.
    data_dir = Path(os.environ.get("DATA_DIR", str(ROOT / "data"))).expanduser()
    if not data_dir.is_absolute():
        data_dir = (ROOT / data_dir).resolve()
    (data_dir / "models").mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("HF_HOME", str(data_dir / "models"))

    host = os.environ.get("HOST", "127.0.0.1").strip() or "127.0.0.1"
    port = int(os.environ.get("PORT", "8000").strip() or 8000)
    shown = "localhost" if host in ("127.0.0.1", "0.0.0.0") else host
    url = f"http://{shown}:{port}"
    print(f"\n  RAG-SLCM is starting at  {url}\n  Press Ctrl+C to stop.\n")
    if "--open" in sys.argv:  # open the browser once the server actually answers
        import threading
        import urllib.request
        import webbrowser

        def open_when_ready() -> None:
            for _ in range(120):
                try:
                    urllib.request.urlopen(f"{url}/api/health", timeout=1)
                    webbrowser.open(url)
                    return
                except Exception:
                    time.sleep(0.5)

        threading.Thread(target=open_when_ready, daemon=True).start()
    try:
        uvicorn.run("app.main:app", host=host, port=port, reload=False)
    except OSError as exc:  # most often: port already in use
        sys.exit(f"Could not start on port {port}: {exc}\nSet another port, e.g. PORT=8010 in .env")
