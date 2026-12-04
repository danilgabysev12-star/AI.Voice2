import pathlib
p = pathlib.Path("app.js")
s = p.read_text(encoding="utf-8")
s = s.replace("  const EN_SERVICES = {", "  window.__dbg = { ruLookup, templates: I18N_TEMPLATES, dict: I18N };\n\n  const EN_SERVICES = {", 1)
p.write_text(s, encoding="utf-8")
print("debug hook added")
