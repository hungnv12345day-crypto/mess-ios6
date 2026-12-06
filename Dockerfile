FROM python:3.10-slim
ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 DISPLAY=:99
RUN apt-get update && apt-get install -y --no-install-recommends xvfb x11vnc novnc websockify chromium nginx curl tar fonts-liberation && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN mkdir -p /app/data/chrome_profile && chmod +x /app/start.sh && rm -f /etc/nginx/sites-enabled/default && cp nginx.conf /etc/nginx/conf.d/default.conf
EXPOSE 8000
CMD ["/app/start.sh"]
