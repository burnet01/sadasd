import re, pathlib
p=pathlib.Path(r"C:\Users\dalin\Documents\REA\luna-token-gen\automation\discord_register.py")
s=p.read_text(encoding="utf-8")
start=s.index("async def tos_state")
end=s.index("async def click_page_point")
print(s[start:end])
