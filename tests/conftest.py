import os
import sys
import tempfile
from pathlib import Path

# Configure BEFORE the app is imported: offline mock LLM, lexical retrieval, temp data dir.
os.environ["LLM_PROVIDER"] = "mock"
os.environ["EMBEDDING_BACKEND"] = os.environ.get("TEST_EMBEDDING_BACKEND", "none")
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="slcm-test-")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
SAMPLE = ROOT / "sample_data"
if not (SAMPLE / "OS_Unit1_Process_Management.pptx").exists():
    import subprocess

    subprocess.run([sys.executable, str(ROOT / "scripts" / "make_sample_data.py")], check=True)
