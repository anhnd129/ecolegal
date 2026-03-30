FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV DISPLAY=:99

WORKDIR /app

# Cài system packages: Xvfb (virtual display), x11vnc (VNC server), noVNC (web VNC client)
RUN apt-get update && apt-get install -y --no-install-recommends \
    xvfb \
    x11vnc \
    novnc \
    websockify \
    && rm -rf /var/lib/apt/lists/*

# Cài Python dependencies
COPY requirements.txt /app/
RUN pip install --no-cache-dir -r requirements.txt

# Cài Playwright + Chromium (cần cho notebooklm login)
RUN pip install "playwright" && python -m playwright install chromium --with-deps

# Tạo thư mục uploads
RUN mkdir -p /tmp/uploads

# Copy toàn bộ project
COPY . /app/

EXPOSE 8000 6080

# Khởi động: Xvfb (virtual display) → x11vnc (VNC) → websockify/noVNC → uvicorn
CMD ["sh", "-c", "\
  Xvfb :99 -screen 0 1280x800x24 -ac & \
  x11vnc -display :99 -forever -nopw -shared -rfbport 5900 -quiet & \
  websockify --web /usr/share/novnc 6080 localhost:5900 & \
  uvicorn main:app --host 0.0.0.0 --port 8000 \
"]
