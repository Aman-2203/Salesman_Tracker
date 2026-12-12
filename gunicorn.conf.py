import os

# Gunicorn configuration tuned for a 512 MB RAM container (Render)
bind = f"0.0.0.0:{os.environ.get('PORT', '5000')}"

# Single worker + threads keeps baseline RAM low (~90-130 MB) while handling concurrent users
workers = 1
worker_class = "gthread"
threads = 4

# Recycle worker periodically to reclaim fragmented Python heap memory
max_requests = 500
max_requests_jitter = 50

timeout = 60
graceful_timeout = 30
keepalive = 5

accesslog = "-"
errorlog = "-"
loglevel = "info"
