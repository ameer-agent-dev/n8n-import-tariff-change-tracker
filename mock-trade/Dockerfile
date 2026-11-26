FROM python:3.12.9-slim-bookworm

WORKDIR /app

RUN useradd --create-home --uid 10001 appuser

COPY tests/mock_trade_api.py /app/mock_trade_api.py
COPY tests/fixtures /app/fixtures
RUN chown -R appuser:appuser /app

USER appuser

ENV PYTHONUNBUFFERED=1
ENV PORT=8110
ENV FIXTURE_PATH=/app/fixtures/section_232_fixture.json

EXPOSE 8110

HEALTHCHECK --interval=10s --timeout=3s --start-period=5s --retries=3 \
  CMD python3 -c "import urllib.request; r = urllib.request.urlopen('http://127.0.0.1:8110/health', timeout=2); assert r.status == 200"

CMD ["python3", "-u", "/app/mock_trade_api.py"]
