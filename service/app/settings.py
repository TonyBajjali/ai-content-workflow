"""Settings. Every value has a safe local default and none of them is a secret."""
import os
from pathlib import Path

DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
N8N_URL = os.environ.get("N8N_URL", "http://n8n:5678")
PUBLIC_PORT = 8000    # Web pages, reached through the gateway
INTERNAL_PORT = 8001  # Workflow API and mock AI, reachable only from the internal network
ALLOWED_HOSTS = set(os.environ.get("ALLOWED_HOSTS", "localhost,127.0.0.1").split(","))

MAX_AI_ATTEMPTS = 3       # Per stage: one try and two retries
MAX_QUALITY_RETRIES = 2   # Automatic rewrites after failed quality checks
MAX_REVISIONS = 3         # Revision rounds a reviewer can request
RETRY_WAIT_SECONDS = 2
STALLED_SECONDS = 300      # A run without progress for this long is closed as failed
