FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN --mount=type=secret,id=ca if [ -f /run/secrets/ca ]; then export PIP_CERT=/run/secrets/ca; fi; pip install --no-cache-dir -r requirements.txt
COPY --chown=10001:10001 app app
COPY --chown=10001:10001 tests tests
USER 10001
CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","3000","--workers","3"]
