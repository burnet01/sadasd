import json, base64, websocket
ws = websocket.create_connection("ws://127.0.0.1:53999/devtools/page/194B325316A878932E89C9BBA0A02ECF", timeout=30)
ws.send(json.dumps({"id":1,"method":"Page.captureScreenshot","params":{"format":"png"}}))
msg = json.loads(ws.recv())
open(r"C:\Users\dalin\AppData\Local\Temp\opencode\luna\page1.png","wb").write(base64.b64decode(msg["result"]["data"]))
print("ok", len(msg["result"]["data"]))
ws.close()
