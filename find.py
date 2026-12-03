import pathlib, re
for p in pathlib.Path(r"C:\Users\dalin\Documents\REA\luna-token-gen\automation").glob("*.py"):
    for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
        if "Settings  " in line or "  Repair" in line or "  Token Gen" in line or "  Captcha" in line:
            print(p.name, i, line.strip()[:160])
