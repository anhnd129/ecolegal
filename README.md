# EcoLegal Lookup

Ứng dụng tra cứu thủ tục môi trường tích hợp Google NotebookLM, chạy trên Docker container của NAS Synology DS918+.

---

## Yêu cầu hệ thống

- Synology NAS với **Docker** và **Docker Compose** đã cài (qua Package Center)
- RAM tối thiểu: 512MB dành riêng cho container
- Kết nối internet (để gọi Google NotebookLM)

---

## Bước 1: Tạo `storage_state.json`

File này chứa session cookies Google để xác thực với NotebookLM. Thực hiện **trên máy tính cá nhân** (không phải NAS):

### Cài đặt

```bash
pip install playwright notebooklm-py
playwright install chromium
```

### Chạy script lấy session

```python
# save_session.py
from playwright.sync_api import sync_playwright
import json, time

with sync_playwright() as p:
    browser = p.chromium.launch(headless=False)
    context = browser.new_context()
    page = context.new_page()

    # Đăng nhập Google
    page.goto("https://notebooklm.google.com")
    print("Hãy đăng nhập Google trên cửa sổ trình duyệt vừa mở, sau đó quay lại terminal...")
    input("Nhấn Enter sau khi đăng nhập xong: ")

    # Lưu session
    context.storage_state(path="storage_state.json")
    browser.close()
    print("Đã lưu storage_state.json")
```

```bash
python save_session.py
```

Giữ file `storage_state.json` để upload lên NAS ở bước sau.

---

## Bước 2: Tạo Legal Notebook trên NotebookLM

1. Vào [notebooklm.google.com](https://notebooklm.google.com)
2. Tạo notebook mới, upload toàn bộ văn bản pháp luật môi trường (Luật BVMT, Nghị định 08, 80, Thông tư liên quan...)
3. Lấy **Notebook ID** từ URL: `https://notebooklm.google.com/notebook/**<NOTEBOOK_ID>**`

---

## Bước 3: Deploy lên NAS Synology

### 3.1 Copy code lên NAS

Dùng File Station hoặc SSH để copy toàn bộ thư mục dự án vào NAS, ví dụ:

```
/volume1/docker/ecolegal/
```

Đảm bảo các thư mục sau tồn tại:

```bash
mkdir -p /volume1/docker/ecolegal/notebooklm_data
mkdir -p /volume1/docker/ecolegal/tmp_uploads
```

### 3.2 Build và khởi động container

SSH vào NAS, vào thư mục dự án:

```bash
cd /volume1/docker/ecolegal
docker-compose up -d --build
```

Kiểm tra container đang chạy:

```bash
docker-compose ps
docker-compose logs -f
```

Kết quả mong đợi trong log:

```
[Startup] Session keep-alive loop started (interval: 25 min).
INFO:     Application startup complete.
```

---

## Bước 4: Cấu hình ứng dụng

1. Mở trình duyệt, vào: `http://<IP_NAS>:8000/admin`
2. Đăng nhập: **admin** / **password123**
3. Nhập **Legal Notebook ID** (lấy từ Bước 2)
4. Upload file **storage_state.json** (từ Bước 1)
5. Bấm **Lưu Cấu Hình**

Sau khi lưu, hệ thống tự động ping NotebookLM để kiểm tra session. Trạng thái sẽ hiển thị **"Session hợp lệ ✓"**.

---

## Bước 5: Sử dụng

Vào `http://<IP_NAS>:8000/` → kéo thả file PDF/DOCX của dự án → bấm **Tra Cứu Dự Án Này**.

---

## Bảo trì

### Session hết hạn

Ứng dụng tự động giữ session sống bằng cách ping NotebookLM mỗi **25 phút**. Nếu session vẫn bị hết hạn (ví dụ do Google đổi chính sách):

1. Chạy lại `save_session.py` trên máy tính cá nhân để lấy `storage_state.json` mới
2. Vào `/admin` → upload file mới → lưu cấu hình
3. Bấm **"Kiểm tra ngay"** để xác nhận session hoạt động

### Cập nhật code

```bash
cd /volume1/docker/ecolegal
docker-compose down
# (copy code mới vào thư mục)
docker-compose up -d --build
```

### Xem log

```bash
docker-compose logs -f --tail=100
```

### Kiểm tra health

```bash
curl http://localhost:8000/health
# → {"status":"ok"}
```

---

## Thông tin kỹ thuật

| Thành phần | Chi tiết |
|-----------|---------|
| Backend | FastAPI + Uvicorn (Python 3.11) |
| AI | Google NotebookLM qua notebooklm-py |
| Frontend | Vanilla JS + Tailwind CSS + Mermaid.js |
| Container | Docker, giới hạn 512MB RAM, 1 CPU core |
| Port | 8000 |
| Persistent data | `./notebooklm_data/` (session), `./tmp_uploads/` (temp files) |
