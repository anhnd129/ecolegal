import os
import shutil
import json
import asyncio
import re
from pathlib import Path
from typing import List
from datetime import datetime, timezone

from fastapi import FastAPI, Request, File, UploadFile, Form, Depends, HTTPException, status, BackgroundTasks
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from dotenv import load_dotenv, set_key

from notebooklm.client import NotebookLMClient

load_dotenv()

app = FastAPI(title="EcoLegal Lookup")

@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    return JSONResponse(
        status_code=500,
        content={"error": f"Lỗi nội bộ Server (Global): {str(exc)}", "error_code": "INTERNAL_ERROR"}
    )

app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")

security = HTTPBasic()
ADMIN_USERNAME = "admin"
ADMIN_PASSWORD = "password123"

UPLOAD_DIR = Path("/tmp/uploads")
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

# Strict Path Security for NotebookLM Storage State
NOTEBOOKLM_DIR = Path(os.path.expanduser("~/.notebooklm"))
NOTEBOOKLM_DIR.mkdir(parents=True, exist_ok=True)
STATE_FILE_PATH = NOTEBOOKLM_DIR / "storage_state.json"

ENV_FILE = Path(".env")

# --- Persistent NotebookLM Client ---
# Giữ MỘT Playwright browser instance duy nhất suốt vòng đời app.
# Tạo browser mới mỗi request → Google phát hiện fingerprint khác nhau → revoke session.
_notebooklm_cm = None    # context manager object (chưa enter)
_notebooklm_client = None  # client đang active (đã enter)
_client_lock = asyncio.Lock()

# Lock serialize toàn bộ pipeline NotebookLM (process + chat + keepalive).
# Chỉ 1 operation chạy tại 1 thời điểm → tránh concurrent Playwright crash.
_operation_lock = asyncio.Lock()

async def _start_client():
    """Khởi tạo Playwright browser và giữ nguyên cho đến khi reset."""
    global _notebooklm_cm, _notebooklm_client
    if not STATE_FILE_PATH.exists():
        raise RuntimeError("storage_state.json không tồn tại. Vui lòng upload tại trang Admin.")
    cm = await NotebookLMClient.from_storage(str(STATE_FILE_PATH))
    client = await cm.__aenter__()
    _notebooklm_cm = cm
    _notebooklm_client = client
    print("[Client] Persistent Playwright browser started.")
    return client

async def get_client(force_reset: bool = False) -> "NotebookLMClient":
    """Trả về persistent client. Tự tạo mới nếu chưa có hoặc force_reset=True."""
    global _notebooklm_cm, _notebooklm_client
    async with _client_lock:
        if force_reset and _notebooklm_cm is not None:
            try:
                await _notebooklm_cm.__aexit__(None, None, None)
                print("[Client] Force-reset: old browser closed.")
            except Exception as e:
                print(f"[Client] Warning on force-reset: {e}")
            _notebooklm_cm = None
            _notebooklm_client = None
        if _notebooklm_client is None:
            await _start_client()
        return _notebooklm_client

def is_rpc_error(e: Exception) -> bool:
    """Phát hiện lỗi RPC từ notebooklm-py (do Google thay đổi internal API)."""
    msg = str(e).lower()
    return "rpc" in msg or "null result" in msg or "parameter mismatch" in msg

async def reset_client():
    """Đóng browser cũ và khởi tạo lại từ storage_state.json mới.
    Gọi sau khi admin upload storage_state.json mới."""
    global _notebooklm_cm, _notebooklm_client
    async with _client_lock:
        if _notebooklm_cm is not None:
            try:
                await _notebooklm_cm.__aexit__(None, None, None)
                print("[Client] Old Playwright browser closed.")
            except Exception as e:
                print(f"[Client] Warning closing old browser: {e}")
        _notebooklm_cm = None
        _notebooklm_client = None
        if STATE_FILE_PATH.exists():
            await _start_client()

# --- Global Session Status (in-memory) ---
session_status = {
    "is_valid": False,
    "last_checked": None,
    "last_valid": None,
    "error": None,
    "cookie_expires_in_days": None,   # Số ngày còn lại trước khi cookie hết hạn
    "cookie_expires_at": None,        # ISO timestamp cookie gần hết hạn nhất
}

# Cookie quan trọng cần theo dõi expiry
AUTH_COOKIE_NAMES = {"SID", "SSID", "HSID", "APISID", "SAPISID",
                     "__Secure-1PSID", "__Secure-3PSID", "__Secure-1PAPISID"}

def check_cookie_expiry() -> tuple[int | None, str | None]:
    """Đọc storage_state.json và trả về (số ngày còn lại, ISO timestamp) của cookie sắp hết hạn nhất.
    Trả về (None, None) nếu không đọc được hoặc không có expiry."""
    if not STATE_FILE_PATH.exists():
        return None, None
    try:
        with open(STATE_FILE_PATH, "r", encoding="utf-8") as f:
            storage = json.load(f)

        now_ts = datetime.now(timezone.utc).timestamp()
        min_expires_ts = None

        for cookie in storage.get("cookies", []):
            name = cookie.get("name", "")
            expires = cookie.get("expires", -1)
            if name not in AUTH_COOKIE_NAMES:
                continue
            if expires is None or expires < 0:
                continue  # Session cookie (không có expiry cứng)
            if min_expires_ts is None or expires < min_expires_ts:
                min_expires_ts = expires

        if min_expires_ts is None:
            return None, None

        days_left = int((min_expires_ts - now_ts) / 86400)
        expires_iso = datetime.fromtimestamp(min_expires_ts, tz=timezone.utc).isoformat()
        return days_left, expires_iso
    except Exception as e:
        print(f"[CookieCheck] Error reading storage_state: {e}")
        return None, None

# --- Error Classification ---
def classify_error(e: Exception):
    """Returns (http_status, error_code, user_message)."""
    msg = str(e).lower()
    auth_keywords = ["unauthorized", "login", "401", "session expired", "cookie", "authentication", "not authenticated", "sign in"]
    if any(k in msg for k in auth_keywords):
        return 401, "SESSION_EXPIRED", "Phiên đăng nhập Google đã hết hạn. Vui lòng vào trang Admin để tải lại storage_state.json."
    return 500, "PROCESSING_FAILED", str(e)

# --- Auth ---
def get_current_admin(credentials: HTTPBasicCredentials = Depends(security)):
    if credentials.username != ADMIN_USERNAME or credentials.password != ADMIN_PASSWORD:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
            headers={"WWW-Authenticate": "Basic"}
        )
    return credentials.username

# --- Session Keep-Alive ---
async def ping_notebooklm_session():
    """Pings NotebookLM with a lightweight request to keep Google session alive."""
    global session_status
    now = datetime.now(timezone.utc).isoformat()
    session_status["last_checked"] = now

    if not STATE_FILE_PATH.exists():
        session_status.update({"is_valid": False, "error": "storage_state.json không tồn tại",
                               "cookie_expires_in_days": None, "cookie_expires_at": None})
        print(f"[KeepAlive] {now} — Skipped: state file not found.")
        return

    # Kiểm tra cookie expiry (không phụ thuộc vào kết quả ping)
    days_left, expires_at = check_cookie_expiry()
    if days_left is not None:
        if days_left <= 0:
            print(f"[KeepAlive] ⚠️ Cookie đã HẾT HẠN ({expires_at}). Cần đăng nhập lại!")
        elif days_left <= 7:
            print(f"[KeepAlive] ⚠️ Cookie sắp hết hạn: còn {days_left} ngày ({expires_at})")
        else:
            print(f"[KeepAlive] Cookie còn hạn: {days_left} ngày ({expires_at})")

    # Cố lấy _operation_lock trong 5 giây. Nếu hệ thống đang bận xử lý
    # một request thật thì bỏ qua lần ping này — tránh interrupt giữa chừng.
    try:
        await asyncio.wait_for(_operation_lock.acquire(), timeout=5)
    except asyncio.TimeoutError:
        print(f"[KeepAlive] {now} — Skipped: system busy with active request.")
        return

    try:
        client = await get_client()
        await client.notebooks.list()
        session_status.update({
            "is_valid": True,
            "last_valid": now,
            "error": None,
            "cookie_expires_in_days": days_left,
            "cookie_expires_at": expires_at,
        })
        print(f"[KeepAlive] {now} — Session OK ✓")
    except Exception as e:
        session_status.update({
            "is_valid": False,
            "error": str(e),
            "cookie_expires_in_days": days_left,
            "cookie_expires_at": expires_at,
        })
        print(f"[KeepAlive] {now} — Session FAILED: {e}")
    finally:
        _operation_lock.release()

async def session_keepalive_loop():
    """Background loop: ping NotebookLM every 15 minutes to keep Google session alive."""
    while True:
        await asyncio.sleep(15 * 60)  # 15 phút — an toàn hơn 25 phút
        await ping_notebooklm_session()

@app.on_event("startup")
async def startup_event():
    # Ping ngay khi khởi động (không chờ 15 phút)
    asyncio.create_task(ping_notebooklm_session())
    # Sau đó chạy vòng lặp định kỳ
    asyncio.create_task(session_keepalive_loop())
    print("[Startup] Session keep-alive loop started (immediate ping + interval: 15 min).")

# --- Routes: Pages ---
@app.get("/", response_class=HTMLResponse)
async def read_root(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})

@app.get("/admin", response_class=HTMLResponse)
async def admin_dashboard(request: Request, admin: str = Depends(get_current_admin)):
    return templates.TemplateResponse("admin.html", {
        "request": request,
        "legal_notebook_id": os.getenv("LEGAL_NOTEBOOK_ID", "")
    })

# --- Routes: Admin API ---
@app.get("/health")
async def health_check():
    return {"status": "ok"}

@app.get("/admin/status")
async def admin_status(admin: str = Depends(get_current_admin)):
    return JSONResponse(content={
        "is_authenticated": STATE_FILE_PATH.exists(),
        "session": session_status,
    })

@app.get("/admin/session-status")
async def get_session_status(admin: str = Depends(get_current_admin)):
    return JSONResponse(content=session_status)

@app.post("/admin/session-ping")
async def manual_session_ping(admin: str = Depends(get_current_admin)):
    """Manually trigger a session ping (useful after uploading new storage_state.json)."""
    await ping_notebooklm_session()
    return JSONResponse(content=session_status)

@app.post("/admin/config")
async def save_config(
        admin: str = Depends(get_current_admin),
        legal_notebook_id: str = Form(...),
        storage_state: UploadFile = File(None)
):
    set_key(str(ENV_FILE), "LEGAL_NOTEBOOK_ID", legal_notebook_id)
    os.environ["LEGAL_NOTEBOOK_ID"] = legal_notebook_id

    if storage_state and storage_state.filename:
        with open(STATE_FILE_PATH, "wb") as buffer:
            shutil.copyfileobj(storage_state.file, buffer)
        # Set strict permissions 0o600
        os.chmod(STATE_FILE_PATH, 0o600)
        # Đóng browser cũ, khởi tạo lại từ storage_state.json mới
        # rồi ping để xác nhận session hợp lệ
        asyncio.create_task(reset_client())
        asyncio.create_task(ping_notebooklm_session())

    return {"status": "success", "message": "Cấu hình đã được lưu thành công."}

# --- In-Container Login (noVNC approach) ---
_login_process: asyncio.subprocess.Process | None = None
_login_log: list[str] = []

async def _stream_login_output(proc: asyncio.subprocess.Process):
    """Đọc stdout/stderr của notebooklm login và lưu vào _login_log."""
    global _login_log
    async for line in proc.stdout:
        _login_log.append(line.decode(errors="replace").rstrip())
    await proc.wait()
    if proc.returncode == 0:
        _login_log.append("[✓] Đăng nhập thành công! Đang cập nhật session...")
        asyncio.create_task(reset_client())
        asyncio.create_task(ping_notebooklm_session())
    else:
        _login_log.append(f"[✗] Quá trình đăng nhập kết thúc với mã lỗi: {proc.returncode}")

@app.post("/admin/login-start")
async def start_notebooklm_login(admin: str = Depends(get_current_admin)):
    """Chạy 'notebooklm login' trong container với Xvfb virtual display."""
    global _login_process, _login_log
    if _login_process is not None and _login_process.returncode is None:
        return JSONResponse(status_code=400, content={
            "error": "Đang có phiên đăng nhập đang chạy. Vui lòng hoàn tất hoặc đợi."
        })
    _login_log = ["[→] Đang khởi động Chromium trên màn hình ảo (DISPLAY :99)..."]
    env = {**os.environ, "DISPLAY": ":99", "NOTEBOOKLM_HOME": str(NOTEBOOKLM_DIR)}
    try:
        _login_process = await asyncio.create_subprocess_exec(
            "notebooklm", "login",
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        asyncio.create_task(_stream_login_output(_login_process))
        return JSONResponse(content={"status": "started"})
    except FileNotFoundError:
        _login_log.append("[✗] Lệnh 'notebooklm' không tìm thấy. Kiểm tra cài đặt thư viện.")
        return JSONResponse(status_code=500, content={"error": "Lệnh notebooklm không tìm thấy trong container."})

@app.get("/admin/login-status")
async def get_login_status(admin: str = Depends(get_current_admin)):
    """Trả về log và trạng thái của quá trình đăng nhập."""
    done = _login_process is not None and _login_process.returncode is not None
    success = done and _login_process.returncode == 0
    return JSONResponse(content={"log": _login_log, "done": done, "success": success})

@app.post("/admin/login-confirm")
async def confirm_login(admin: str = Depends(get_current_admin)):
    """Gửi ENTER vào stdin của notebooklm login để xác nhận đã đăng nhập xong."""
    global _login_process
    if _login_process is None or _login_process.returncode is not None:
        return JSONResponse(status_code=400, content={"error": "Không có phiên đăng nhập nào đang chạy."})
    try:
        _login_process.stdin.write(b"\n")
        await _login_process.stdin.drain()
        _login_log.append("[→] Đã gửi xác nhận, đang lưu session...")
        return JSONResponse(content={"status": "confirmed"})
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": str(e)})

# --- Background Cleanup ---
async def cleanup_task(notebook_id: str, file_paths: List[str]):
    print(f"[Cleanup] Started for notebook: {notebook_id}")
    if notebook_id:
        try:
            client = await get_client()
            await client.notebooks.delete(notebook_id)
            print(f"[Cleanup] Deleted temp notebook: {notebook_id}")
        except Exception as e:
            print(f"[Cleanup] Error deleting notebook {notebook_id}: {e}")

    for fpath in file_paths:
        pf = Path(fpath)
        if pf.exists():
            try:
                pf.unlink()
            except Exception as e:
                print(f"[Cleanup] Error deleting file {fpath}: {e}")

# --- Routes: Main API ---
@app.post("/api/process")
async def process_files(background_tasks: BackgroundTasks, files: List[UploadFile] = File(...)):
    if not STATE_FILE_PATH.exists():
        return JSONResponse(status_code=400, content={
            "error": "Server chưa được xác thực NotebookLM. Vui lòng kiểm tra Admin.",
            "error_code": "NOT_CONFIGURED"
        })

    legal_notebook_id = os.getenv("LEGAL_NOTEBOOK_ID")
    if not legal_notebook_id:
        return JSONResponse(status_code=400, content={
            "error": "Server chưa cấu hình LEGAL_NOTEBOOK_ID. Vui lòng kiểm tra Admin.",
            "error_code": "NOT_CONFIGURED"
        })

    import uuid
    import time

    saved_files = []
    session_id = f"{int(time.time())}_{uuid.uuid4().hex[:8]}"

    try:
        for file in files:
            ext = os.path.splitext(file.filename)[1]
            safe_filename = f"upload_{session_id}{ext}"
            fpath = UPLOAD_DIR / safe_filename

            with open(fpath, "wb") as buffer:
                shutil.copyfileobj(file.file, buffer)
            saved_files.append(str(fpath))
    except Exception as e:
        return JSONResponse(status_code=500, content={
            "error": f"Lỗi lưu trữ (Có thể do phân quyền NAS/Docker trên thư mục tmp_uploads): {str(e)}",
            "error_code": "STORAGE_ERROR"
        })

    # Serialize: chỉ 1 request xử lý tại 1 thời điểm.
    # Nếu có request khác đang chạy, đợi tối đa 5 phút rồi mới bắt đầu.
    try:
        await asyncio.wait_for(_operation_lock.acquire(), timeout=300)
    except asyncio.TimeoutError:
        return JSONResponse(status_code=503, content={
            "error": "Hệ thống đang xử lý một yêu cầu khác. Vui lòng thử lại sau ít phút.",
            "error_code": "SERVER_BUSY"
        })

    temp_notebook_id = None
    try:
        client = await get_client()

        temp_notebook = await client.notebooks.create("Temp Project Data")
        temp_notebook_id = temp_notebook.id

        for fpath in saved_files:
            await client.sources.add_file(temp_notebook_id, fpath, wait=False)

        print(f"[Process] Polling sources for readiness in notebook {temp_notebook_id}...")
        while True:
            sources = await client.sources.list(temp_notebook_id)
            if not sources:
                await asyncio.sleep(2)
                continue
            all_ready = all(s.is_ready or s.is_error for s in sources)
            if all_ready:
                break
            await asyncio.sleep(2)

        print("[Process] All sources READY. Querying project details...")
        ext_prompt = "Kiểm tra  và liệt kê thông tin của dự án: Tên gọi của dự án; Chủ đầu tư; Tổng vốn đầu tư của dự án; Địa điểm thực hiện dự án (có nằm trong khu/cụm công nghiệp đã có trạm xử lý nước thải tập trung không); Mục tiêu sản xuất; Quy mô, công suất; Loại hình sản xuất; Các yếu tố nhạy cảm về môi trường; Diện tích dự án; Quy trình công nghệ sản xuất; Thông tin về phát sinh chất thải (Nước thải có đấu nối trạm xử lý nước thải tập trung hay xả thải trực tiếp ra môi trường; có bụi, khí thải phát sinh không); Dự án đã có ĐTM, Giấy phép môi trường, Đăng ký môi trường chưa; Dự án đầu tư mới hay dự án được điều chỉnh. Lưu ý: Chỉ nêu các thông tin được hỏi, không đặt thêm câu hỏi gợi mở, giới hạn câu trả lời trong 3000 ký tự"

        ext_response = None
        for i in range(3):
            ext_response = await client.chat.ask(temp_notebook_id, ext_prompt)
            if ext_response and ext_response.answer and len(str(ext_response.answer).strip()) > 0:
                break
            print(f"[Process] Ext query empty, retrying {i+1}/3...")
            await asyncio.sleep(2)

        extracted_info = ext_response.answer if ext_response and ext_response.answer else ""

        if not extracted_info or len(extracted_info.strip()) == 0:
            background_tasks.add_task(cleanup_task, temp_notebook_id, saved_files)
            return JSONResponse(status_code=500, content={
                "error": "Lỗi: NotebookLM không thể trích xuất thông tin sau nhiều lần thử.",
                "error_code": "PROCESSING_FAILED"
            })

        print("[Process] Querying Legal Notebook...")
        legal_prompt = f"Tra cứu thủ tục dự án {extracted_info} Lưu ý: Chỉ nêu các thông tin được hỏi, không đặt thêm câu hỏi gợi mở"

        legal_response = None
        for i in range(3):
            legal_response = await client.chat.ask(legal_notebook_id, legal_prompt)
            if legal_response and legal_response.answer and len(str(legal_response.answer).strip()) > 0:
                break
            print(f"[Process] Legal query empty, retrying {i+1}/3...")
            await asyncio.sleep(2)

        legal_answer = legal_response.answer if legal_response and legal_response.answer else ""

        if not legal_answer or len(legal_answer.strip()) == 0:
            background_tasks.add_task(cleanup_task, temp_notebook_id, saved_files)
            return JSONResponse(status_code=500, content={
                "error": "Lỗi: NotebookLM Pháp Lý phản hồi rỗng sau nhiều lần thử.",
                "error_code": "PROCESSING_FAILED"
            })

        background_tasks.add_task(cleanup_task, temp_notebook_id, saved_files)
        return JSONResponse(content={"result": legal_answer, "project_info": extracted_info})

    except Exception as e:
        background_tasks.add_task(cleanup_task, temp_notebook_id, saved_files)
        http_status, error_code, user_message = classify_error(e)
        return JSONResponse(status_code=http_status, content={"error": user_message, "error_code": error_code})
    finally:
        _operation_lock.release()


@app.post("/api/chat")
async def chat_project(project_info: str = Form(...), message: str = Form(...)):
    if not STATE_FILE_PATH.exists():
        return JSONResponse(status_code=400, content={
            "error": "Server chưa được xác thực NotebookLM. Vui lòng kiểm tra Admin.",
            "error_code": "NOT_CONFIGURED"
        })

    legal_notebook_id = os.getenv("LEGAL_NOTEBOOK_ID")
    if not legal_notebook_id:
        return JSONResponse(status_code=400, content={
            "error": "Server chưa cấu hình LEGAL_NOTEBOOK_ID.",
            "error_code": "NOT_CONFIGURED"
        })

    # Truncate project_info to avoid exceeding NotebookLM prompt limits
    MAX_CONTEXT_CHARS = 1500
    truncated_info = project_info[:MAX_CONTEXT_CHARS] + ("..." if len(project_info) > MAX_CONTEXT_CHARS else "")

    chat_prompt = f"""Dưới đây là thông tin tóm tắt của dự án đang xét:
{truncated_info}

Dựa vào thông tin dự án phía trên và các tài liệu pháp lý có trong sổ tay của bạn, hãy trả lời câu hỏi sau của người dùng:
"{message}"

Yêu cầu: Trả lời ngắn gọn, đúng trọng tâm pháp lý. Nếu thông tin trong tài liệu không đủ để kết luận, hãy nêu rõ là chưa đủ cơ sở."""

    # Serialize: đợi tối đa 5 phút nếu hệ thống đang bận.
    try:
        await asyncio.wait_for(_operation_lock.acquire(), timeout=300)
    except asyncio.TimeoutError:
        return JSONResponse(status_code=503, content={
            "error": "Hệ thống đang xử lý một yêu cầu khác. Vui lòng thử lại sau ít phút.",
            "error_code": "SERVER_BUSY"
        })

    try:
        client = await get_client()
        max_retries = 5
        chat_response = None
        for i in range(max_retries):
            chat_response = await client.chat.ask(legal_notebook_id, chat_prompt)
            if chat_response and chat_response.answer and len(chat_response.answer.strip()) > 0:
                break
            print(f"[Chat] NotebookLM returned empty, retrying {i+1}/{max_retries}...")
            await asyncio.sleep(3)

        if not chat_response or not chat_response.answer or len(chat_response.answer.strip()) == 0:
            return JSONResponse(status_code=500, content={
                "error": "NotebookLM phản hồi rỗng sau nhiều lần thử. Vui lòng rút gọn câu hỏi và thử lại.",
                "error_code": "PROCESSING_FAILED"
            })

        return JSONResponse(content={"result": chat_response.answer})
    except Exception as e:
        http_status, error_code, user_message = classify_error(e)
        return JSONResponse(status_code=http_status, content={"error": user_message, "error_code": error_code})
    finally:
        _operation_lock.release()
