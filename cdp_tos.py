import json, websocket
ws = websocket.create_connection("ws://127.0.0.1:53999/devtools/page/194B325316A878932E89C9BBA0A02ECF", timeout=20)
expr = r"""
(() => {
  const out = [];
  for (const el of document.querySelectorAll('div,label,span,p,section')) {
    const t = (el.innerText||'').replace(/\s+/g,' ').trim();
    if (/I have read|Terms of Service/i.test(t) && t.length < 300) out.push({tag:el.tagName, cls:el.className, text:t, html:el.outerHTML.slice(0,500)});
  }
  return out.slice(-8);
})()
"""
ws.send(json.dumps({"id":1,"method":"Runtime.evaluate","params":{"expression":expr,"returnByValue":True,"awaitPromise":True}}))
print(ws.recv())
ws.close()
