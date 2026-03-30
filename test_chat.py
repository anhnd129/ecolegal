import requests
import json

url = 'http://127.0.0.1:8000/api/chat'
data = {
    'project_info': 'Dự án sản xuất linh kiện điện tử, công suất 1000 sản phẩm/năm, diện tích 500m2. Không có công đoạn xi mạ.',
    'message': 'Dự án này có cần lập báo cáo đánh giá tác động môi trường (ĐTM) không?'
}
try:
    response = requests.post(url, data=data)
    print("STATUS:", response.status_code)
    print("BODY:", response.text)
except Exception as e:
    print("ERROR:", e)
