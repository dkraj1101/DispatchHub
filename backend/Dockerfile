FROM python:3.12-slim
WORKDIR /app
COPY requirements*.txt ./
RUN pip install --no-cache-dir -r requirements-operations.txt
COPY *.py *_schema.sql sample_dispatch.txt ./
EXPOSE 8000
CMD ["uvicorn","operations:app","--host","0.0.0.0","--port","8000"]

