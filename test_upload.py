import requests
import json

url = 'http://127.0.0.1:8000/api/process'
files = {'files': ('test.txt', b'This is a test file for debugging.')}
try:
    response = requests.post(url, files=files)
    print("STATUS CODE:", response.status_code)
    print("HEADERS:", response.headers)
    print("BODY:", response.text)
except Exception as e:
    print("ERROR:", e)
