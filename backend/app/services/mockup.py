"""Template demo mockup generator.

Produces a static, script-free visual preview only. There is intentionally no
backend wiring, no working forms, no admin, no domain and no export endpoint.
"""
from __future__ import annotations

import html
import re

ACCENT_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
NICHES = {
    "auto": ("Автосервис", "Ремонт и обслуживание автомобилей", "Записаться на диагностику"),
    "beauty": ("Студия красоты", "Стрижки, окрашивание, уход", "Записаться онлайн"),
    "dental": ("Стоматология", "Лечение, имплантация, гигиена", "Записаться к врачу"),
    "repair": ("Ремонт квартир", "Отделка и ремонт", "Рассчитать стоимость"),
    "food": ("Доставка еды", "Готовые блюда каждый день", "Сделать заказ"),
    "b2b": ("B2B-услуги", "Решения для бизнеса", "Получить предложение"),
}

BANNER = (
    "Это визуальный шаблонный демо-макет без рабочего функционала: "
    "формы не отправляются, домен и приём заявок не подключаются."
)


def clean_name(value: str) -> str:
    value = re.sub(r"[\x00-\x1f\x7f<>]", "", value or "").strip()
    return value[:60] or "Ваш бизнес"


def generate(business_name: str, niche: str, accent: str) -> dict[str, str]:
    niche_key = niche if niche in NICHES else "auto"
    title, subtitle, cta = NICHES[niche_key]
    accent = accent if ACCENT_RE.match(accent or "") else "#5E6AD2"
    name = clean_name(business_name)
    safe = html.escape(name)

    page = f"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy"
      content="default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'">
<meta name="robots" content="noindex">
<title>{safe} — шаблонный демо-макет AI.Voice</title>
<style>
  *{{box-sizing:border-box;margin:0;padding:0}}
  body{{font-family:-apple-system,'Segoe UI',Roboto,Arial,sans-serif;background:#0b0d13;color:#e8ebf5;
       padding:64px 20px 40px;line-height:1.55}}
  .demo-banner{{position:fixed;inset:0 0 auto 0;z-index:9;background:linear-gradient(90deg,#5E6AD2,#06B6D4);
       color:#fff;font-size:12.5px;line-height:1.35;padding:10px 18px;display:flex;flex-wrap:wrap;
       gap:8px 14px;align-items:center;justify-content:center;text-align:center}}
  .wrap{{max-width:980px;margin:0 auto}}
  .eyebrow{{color:{accent};font-size:12px;letter-spacing:.14em;text-transform:uppercase;margin-bottom:10px}}
  h1{{font-size:clamp(28px,6vw,54px);line-height:1.05;letter-spacing:-.03em;margin-bottom:14px}}
  h1 span{{background:linear-gradient(90deg,{accent},#06B6D4);-webkit-background-clip:text;background-clip:text;color:transparent}}
  .sub{{color:#9aa3b8;max-width:560px;margin-bottom:22px}}
  .cta{{display:inline-block;background:linear-gradient(135deg,{accent},#06B6D4);color:#fff;border:0;
       border-radius:10px;padding:13px 22px;font-size:15px;font-weight:600;opacity:.75;cursor:not-allowed}}
  .hint{{font-size:12px;color:#7c869c;margin-top:8px}}
  .grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px;margin-top:38px}}
  .card{{background:rgba(20,25,38,.7);border:1px solid rgba(255,255,255,.08);border-radius:14px;padding:18px}}
  .card h3{{font-size:15px;margin-bottom:6px}} .card p{{color:#9aa3b8;font-size:13px}}
  .fake-form{{margin-top:34px;background:rgba(20,25,38,.7);border:1px solid rgba(255,255,255,.08);
       border-radius:16px;padding:20px;max-width:460px}}
  .fake-form label{{display:block;font-size:12px;color:#9aa3b8;margin:10px 0 5px}}
  .fake-form input{{width:100%;background:#0d111b;border:1px solid rgba(255,255,255,.1);border-radius:9px;
       padding:11px 12px;color:#e8ebf5;font-size:14px}}
  .stamp{{position:fixed;right:14px;bottom:14px;font-size:11px;letter-spacing:.18em;text-transform:uppercase;
       color:rgba(255,255,255,.28);transform:rotate(-4deg);border:1px dashed rgba(255,255,255,.2);
       padding:6px 9px;border-radius:8px}}
  .footer{{margin-top:30px;border-top:1px solid rgba(255,255,255,.08);padding-top:16px;color:#7c869c;font-size:12px}}
  @media(max-width:520px){{body{{padding-top:96px}}}}
</style>
</head>
<body>
<div class="demo-banner" role="note">
  <span><strong>ДЕМО-МАКЕТ.</strong> {html.escape(BANNER)}</span>
</div>
<div class="wrap">
  <div class="eyebrow">Шаблонный демо-макет · {html.escape(title)}</div>
  <h1>{safe}<br><span>{html.escape(subtitle)}</span></h1>
  <p class="sub">Пример визуальной подачи для вашей сферы. Это шаблон без рабочего
     функционала: формы не отправляют данные, домен и приём заявок не подключены.</p>
  <button class="cta" type="button" disabled>{html.escape(cta)}</button>
  <div class="hint">Кнопка отключена: это шаблон без рабочего функционала.</div>

  <div class="grid">
    <div class="card"><h3>Почему мы</h3><p>Блок преимуществ, который можно наполнить смыслом
      и цифрами под ваш бизнес.</p></div>
    <div class="card"><h3>Услуги</h3><p>Карточки услуг с ценами и понятным призывом к действию.</p></div>
    <div class="card"><h3>Отзывы</h3><p>Социальное доказательство: клиенты и результаты.</p></div>
  </div>

  <div class="fake-form" aria-label="Пример формы заявки (не работает)">
    <strong style="font-size:14px">Пример формы заявки</strong>
    <label>Имя</label><input type="text" placeholder="Иван" disabled>
    <label>Телефон</label><input type="tel" placeholder="+7 ___ ___-__-__" disabled>
    <div style="margin-top:14px"><button class="cta" type="button" disabled>Отправить (демо)</button></div>
    <div class="hint">Отправка недоступна: шаблон не подключается к приёму заявок.</div>
  </div>

  <div class="footer">
    Шаблонный демо-макет AI.Voice. Только визуальный пример:
    без рабочего функционала, домена и выгрузки исходников.
  </div>
</div>
<div class="stamp">demo · no code</div>
</body>
</html>"""
    return {"title": f"{name} — шаблонный демо-макет", "html": page, "banner": BANNER}
