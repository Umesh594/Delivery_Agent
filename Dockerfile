FROM node:24-slim AS console-build
WORKDIR /console
COPY console/package.json console/package-lock.json* ./
RUN npm install
COPY console .
RUN npm run build

FROM python:3.12-slim
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY alembic.ini .
COPY alembic ./alembic
COPY data ./data
COPY --from=console-build /console/out ./console/out

ENV PORT=8000
EXPOSE 8000

CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port ${PORT}"]
