import pathlib
p=pathlib.Path(r"C:\Users\dalin\Documents\REA\luna-token-gen\automation\luna_runner.py")
for i,l in enumerate(p.read_text(encoding="utf-8").splitlines(),1):
    if "Repair setup" in l and "Settings" in l:
        print(i, repr(l))
