FROM python:3.15.3-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONIOENCODING=utf-8 PYTHONUTF8=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN python -m eval.run_eval
EXPOSE 8070 8071 8072 8073 8571
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8070"]
