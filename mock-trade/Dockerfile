FROM python:3.12.9-slim-bookworm

WORKDIR /app

COPY tests/mock_trade_api.py /app/mock_trade_api.py
COPY tests/fixtures /app/fixtures

ENV PYTHONUNBUFFERED=1
ENV PORT=8110
ENV FIXTURE_PATH=/app/fixtures/section_232_fixture.json

EXPOSE 8110

CMD ["python3", "-u", "/app/mock_trade_api.py"]
