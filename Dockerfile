FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 DATA_DIR=/data
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
 && python -m compileall -q -f --invalidation-mode unchecked-hash /usr/local/lib/python3.12/site-packages/telethon
COPY main.py core.py live.py parser.py finder.py server_login.py bot.py analytics.py claude_api.py worker.py config.toml ./
CMD ["python", "-u", "worker.py"]
