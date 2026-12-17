FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir django djangorestframework gunicorn
COPY app.py ./
EXPOSE 8000
CMD ["gunicorn", "app:application", "--bind", "0.0.0.0:8000", "--workers", "1"]
