FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --system --create-home portal
COPY portal ./portal
COPY tests/design_rehearsal.py tests/test_design_program.py tests/test_workflow.py tests/test_supply.py ./tests/
USER portal
CMD ["sh", "-c", "exec gunicorn --bind 0.0.0.0:${PORT:-8080} --workers 1 --threads 8 --timeout 90 portal.app:app"]
