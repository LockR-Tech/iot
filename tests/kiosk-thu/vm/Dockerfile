# Trạm thử kiosk ảo (tests/kiosk-thu) chạy thường trực trên VM — xem tests/kiosk-thu/README.md § Trạm thử trên VM.
# Ngữ cảnh build = gốc repo iot (bản `git archive` + `.kiosk-dist/` = bản build kiosk do vm/dung-kiosk.mjs tạo).
# Mỗi tủ ảo là một tiến trình con `main.py` THẬT (SIMULATION=true, phần cứng giả, không Postgres) — chỉ cần thư viện
# mà main.py import khi không có phần cứng; gpiod / bless / psycopg2 không cần (tu_ao.py thay kho, tắt Bluetooth).
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 PYTHONUTF8=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    KIOSK_THU_TU_AO_DIR=/data
# Cùng phiên bản với uv.lock của repo.
RUN pip install paho-mqtt==2.1.0 pyserial==3.5 python-dotenv==1.2.1 fastapi==0.136.0 uvicorn==0.44.0 \
        cryptography==50.0.2 pydantic==2.13.3 starlette==1.0.0 \
    && useradd --system --uid 10001 --no-create-home --home-dir /data thu

WORKDIR /app
COPY . /app
RUN test -f /app/.kiosk-dist/index.html && test -f /app/main.py \
    && python -m compileall -q /app/main.py /app/config /app/infracstructure /app/services /app/hardware \
        /app/utils /app/tests/kiosk-thu
USER thu
EXPOSE 3011
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:3011/api/trang-thai', timeout=4)"
STOPSIGNAL SIGTERM
CMD ["python", "tests/kiosk-thu/bang_dieu_khien.py", "--tram", "--nghe", "0.0.0.0", "--cong", "3011", \
     "--ten-mien", "api.locker-drone.tech", "--kiosk-dist", "/app/.kiosk-dist"]
