import os
import threading
import time
import urllib.request
from app import create_app

# WSGI entry point for Gunicorn:
#   gunicorn -c gunicorn.conf.py run:app
app = create_app()


def self_ping_worker():
    """Background worker that pings the Render /health URL every 10 minutes to prevent container sleep."""
    base_url = os.environ.get('RENDER_EXTERNAL_URL').rstrip('/')
    ping_url = f'{base_url}/health'
    time.sleep(30)  # Initial grace period while the app initializes
    while True:
        try:
            req = urllib.request.Request(ping_url, headers={'User-Agent': 'Render-SelfPing/1.0'})
            with urllib.request.urlopen(req, timeout=20) as resp:
                print(f"[Self-Ping] {ping_url} -> HTTP {resp.status}")
        except Exception as e:
            print(f"[Self-Ping] Note: {e}")
        time.sleep(600)  # Ping every 10 minutes (Render freezes after 15 minutes of inactivity)


# Start self-ping as a background daemon thread (only when running on Render)
if os.environ.get('RENDER') or os.environ.get('RENDER_EXTERNAL_URL'):
    threading.Thread(target=self_ping_worker, daemon=True).start()
