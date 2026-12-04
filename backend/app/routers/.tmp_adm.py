import pathlib
p = pathlib.Path("admin.py")
s = p.read_text(encoding="utf-8")
start = s.index('@router.get("/voice-key")')
s = s[:start].rstrip() + "\n"
p.write_text(s, encoding="utf-8")
print("admin trimmed, lines:", s.count("\n"))
