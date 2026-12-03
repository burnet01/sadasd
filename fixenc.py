import pathlib
m = {
    "ΓÇª": "…", "ΓÇö": "—", "ΓåÆ": "→", "ΓÇ£": "“", "ΓÇ¥": "”",
    "ΓÇÿ": "‘", "ΓÇÖ": "’", "┬╖": "·", "┬á": " ", "ΓëÑ": "≥",
    "Γëñ": "≤", "ΓêÆ": "−", "├ù": "×", "Γû╢": "▶", "ΓÇó": "•", "ΓÇÄ": "",
}
for p in pathlib.Path(r"C:\Users\dalin\Documents\REA\luna-token-gen\automation").glob("*.py"):
    t = p.read_text(encoding="utf-8")
    for k, v in m.items():
        t = t.replace(k, v)
    p.write_text(t, encoding="utf-8")
print("done")
