import pathlib
p = pathlib.Path("app.js")
s = p.read_text(encoding="utf-8")

old_tpl = """  const I18N_TEMPLATES = Object.keys(I18N)
    .filter((key) => key.includes('${'))
    .sort((a, b) => b.length - a.length)
    .map((key) => {
      const parts = key.split(/\\$\\{[^}]*\\}/);
      const source = parts.map((part) => part.replace(/[.*+?^${}()|[\\]\\\\]/g, '\\\\$&')).join('(.+?)');
      return { key, regex: new RegExp(`^${source}$`, 's'), slots: (key.match(/\\$\\{[^}]*\\}/g) || []).length };
    });"""
new_tpl = """  const I18N_TEMPLATES = Object.keys(I18N)
    .filter((key) => key.includes('${'))
    .map((key) => {
      const parts = key.split(/\\$\\{[^}]*\\}/);
      const literal = parts.join('');
      const source = parts.map((part) => part.replace(/[.*+?^${}()|[\\]\\\\]/g, '\\\\$&')).join('(.+?)');
      return { key, literalLen: literal.trim().length, regex: new RegExp(`^${source}$`, 's') };
    })
    /* Specific templates first: long literal text beats generic "(.+?) (.+?)" patterns. */
    .filter((item) => item.literalLen >= 4)
    .sort((a, b) => b.literalLen - a.literalLen);"""
assert old_tpl in s
s = s.replace(old_tpl, new_tpl)

old_lookup = """    if (map === I18N) {
      for (const item of I18N_TEMPLATES) {
        const match = trimmed.match(item.regex);
        if (!match) continue;
        let out = map[item.key] || '';
        for (let i = 1; i < match.length; i += 1) out = out.replace(/\\$\\{[^}]*\\}/, match[i]);
        return out;
      }
    }"""
new_lookup = """    if (map === I18N) {
      for (const item of I18N_TEMPLATES) {
        const match = trimmed.match(item.regex);
        if (!match) continue;
        let out = map[item.key] || '';
        for (let i = 1; i < match.length; i += 1) out = out.replace(/\\$\\{[^}]*\\}/, match[i]);
        if (out && !/[А-Яа-яЁё]/.test(out)) return out;
      }
    }"""
assert old_lookup in s
s = s.replace(old_lookup, new_lookup)

# drop the temporary debug hook
s = s.replace("  window.__dbg = { ruLookup, templates: I18N_TEMPLATES, dict: I18N };\n\n", "")
p.write_text(s, encoding="utf-8")
print("template ordering fixed, debug removed")
