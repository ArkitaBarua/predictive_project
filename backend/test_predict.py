import json
import urllib.error
import urllib.request

url = "http://127.0.0.1:8000/predict"
data = json.dumps({"steps": 7, "commodity": "Onion"}).encode("utf-8")
req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})

try:
    with urllib.request.urlopen(req) as r:
        print("STATUS", r.status)
        print(r.read().decode())
except urllib.error.HTTPError as e:
    print("HTTPERROR", e.code)
    try:
        print(e.read().decode())
    except Exception as inner:
        print("BODY READ FAILED", inner)
except Exception as e:
    print("ERROR", e)
    import traceback
    traceback.print_exc()
