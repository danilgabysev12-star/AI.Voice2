/* D.Studio — движок сайта.
   Один и тот же код рисует превью в конструкторе и генерирует standalone HTML
   для публикации. Никаких внешних зависимостей: только строки и CSS. */
(function (global) {
  'use strict';

  var STUDIO_URL = 'https://danilgabysev12-star.github.io/AI.Voice2/studio/';
  var STUDIO_NAME = 'D.Studio';
  var SELLER_WA = '79241628305';

  var NICHES = {
    auto: {
      label: 'Автосервис', theme: 'noir', accent: '#ff5a1f', cta: 'Записаться',
      tagline: 'Ремонт и обслуживание авто в {cityPrep} — с ценой до начала работ',
      services: [
        ['Диагностика', 'Подвеска, двигатель, электрика. Называем причину и цену до работ.', 'от 800 ₽'],
        ['ТО по регламенту', 'Масло, фильтры, жидкости. Отметка в сервисной книжке.', 'от 2 500 ₽'],
        ['Шиномонтаж', 'Сезонная замена, балансировка, ремонт проколов.', 'от 1 200 ₽'],
        ['Ремонт двигателя', 'От замены ремня до капитального ремонта.', 'по диагностике'],
        ['Кузовной ремонт', 'Полировка, покраска элемента, устранение вмятин.', 'по осмотру'],
        ['Электрика', 'Поиск неисправностей, установка оборудования.', 'от 1 000 ₽']
      ],
      advantages: [
        ['Цена до работ', 'Сначала согласуем смету — потом берём ключи.'],
        ['Гарантия на работы', 'Письменная гарантия, а не «так получилось».'],
        ['Без навязывания', 'Предлагаем только то, что действительно нужно.']
      ]
    },
    beauty: {
      label: 'Салон красоты', theme: 'warm', accent: '#a86b4a', cta: 'Записаться',
      tagline: 'Стрижки, окрашивание и уход в {cityPrep} — без спешки и навязывания',
      services: [
        ['Стрижка', 'Женская и мужская, с укладкой или без.', 'от 1 500 ₽'],
        ['Окрашивание', 'Однотонное, мелирование, тонирование, уход после.', 'от 3 500 ₽'],
        ['Уход за волосами', 'Восстановление, питание, блеск.', 'от 1 800 ₽'],
        ['Маникюр', 'Аппаратный, с покрытием или без.', 'от 1 500 ₽'],
        ['Брови и ресницы', 'Коррекция, окрашивание, ламинирование.', 'от 900 ₽'],
        ['Укладка и причёска', 'На каждый день или на событие.', 'от 1 200 ₽']
      ],
      advantages: [
        ['Запись без ожидания', 'Приходите к своему времени, а не «на весь день».'],
        ['Мастера с опытом', 'Работы можно посмотреть до записи.'],
        ['Честные цены', 'Стоимость называем до процедуры.']
      ]
    },
    barber: {
      label: 'Барбершоп', theme: 'noir', accent: '#c9a227', cta: 'Записаться',
      tagline: 'Стрижка и борода в {cityPrep} — запись на удобное время',
      services: [
        ['Стрижка', 'Машинка и ножницы, укладка, консультация по форме.', 'от 1 200 ₽'],
        ['Оформление бороды', 'Контур, триммер, горячее полотенце.', 'от 700 ₽'],
        ['Бритьё', 'Опасная бритва, уход после.', 'от 900 ₽'],
        ['Камуфляж седины', 'Тонирование без резкого контраста.', 'от 800 ₽'],
        ['Детская стрижка', 'Спокойно и без слёз.', 'от 800 ₽']
      ],
      advantages: [
        ['Своё время', 'Запись по слотам — без очередей.'],
        ['Инструмент и уход', 'Стерилизация, одноразовые расходники.'],
        ['Мастер под задачу', 'Подскажем форму под тип волос.']
      ]
    },
    cafe: {
      label: 'Кофейня', theme: 'cafe', accent: '#7a4a2b', cta: 'Заказать',
      tagline: 'Кофе, выпечка и завтраки в {cityPrep} — с собой и на месте',
      services: [
        ['Эспрессо', 'Классика, двойной, ристретто.', '150 ₽'],
        ['Капучино / латте', 'На альтернативном молоке — без доплаты.', '220 ₽'],
        ['Фильтр', 'Свежая обжарка, меняем зерно каждую неделю.', '200 ₽'],
        ['Круассаны и выпечка', 'Печём утром, разбирают к обеду.', 'от 150 ₽'],
        ['Завтраки', 'Сырники, омлет, каша. До 12:00.', 'от 290 ₽']
      ],
      advantages: [
        ['Своя обжарка', 'Зерно под эспрессо и под фильтр.'],
        ['Быстро', 'Кофе за 2–3 минуты, даже в утренний час.'],
        ['С собой', 'Свой стакан — скидка.']
      ]
    },
    dental: {
      label: 'Стоматология', theme: 'mint', accent: '#0f8f7a', cta: 'Записаться',
      tagline: 'Стоматология в {cityPrep} — лечение с планом и понятной сметой',
      services: [
        ['Консультация', 'Осмотр, снимок, план лечения со сроками и ценами.', 'бесплатно'],
        ['Гигиена', 'Ультразвук, полировка, фторирование.', 'от 3 500 ₽'],
        ['Лечение кариеса', 'Пломбы под цвет зуба.', 'от 4 000 ₽'],
        ['Имплантация', 'Консультация хирурга, план, сроки.', 'по плану'],
        ['Ортодонтия', 'Брекеты и элайнеры для взрослых и подростков.', 'по плану']
      ],
      advantages: [
        ['План до лечения', 'Смета и этапы — на бумаге, а не «по ходу».'],
        ['Без боли', 'Современная анестезия, седация по показаниям.'],
        ['Гарантия', 'На пломбы и коронки — письменная.']
      ]
    },
    cleaning: {
      label: 'Клининг', theme: 'mint', accent: '#2f7de1', cta: 'Рассчитать',
      tagline: 'Уборка квартир и офисов в {cityPrep} — по чек-листу, без «на глаз»',
      services: [
        ['Поддерживающая уборка', 'Пыль, полы, кухня, санузел.', 'от 2 500 ₽'],
        ['Генеральная', 'Всё, включая труднодоступные места.', 'от 5 500 ₽'],
        ['После ремонта', 'Строительная пыль, следы краски, окна.', 'от 7 000 ₽'],
        ['Офисы', 'По графику, вечером или в выходные.', 'по площади'],
        ['Химчистка мебели', 'Диван, кресла, ковры.', 'от 1 500 ₽']
      ],
      advantages: [
        ['Чек-лист', 'Проверяем по пунктам — вы принимаете работу.'],
        ['Свои средства', 'Профессиональная химия, безопасная для детей и животных.'],
        ['Фиксированная цена', 'Считаем до выезда, доплат «на месте» нет.']
      ]
    },
    furniture: {
      label: 'Мебель на заказ', theme: 'sand', accent: '#8a6a3f', cta: 'Обсудить проект',
      tagline: 'Мебель на заказ в {cityPrep} — по вашим размерам и материалам',
      services: [
        ['Кухни', 'От замера до монтажа, с фурнитурой на выбор.', 'по проекту'],
        ['Шкафы и гардеробные', 'Встроенные, до потолка, с подсветкой.', 'по проекту'],
        ['Столы и стеллажи', 'Под нишу или нестандартное помещение.', 'по проекту'],
        ['Мебель для ванной', 'Влагостойкие материалы.', 'по проекту'],
        ['Замер и проект', 'Бесплатно по городу.', '0 ₽']
      ],
      advantages: [
        ['Свой замер', 'Учитываем розетки, трубы и проходы.'],
        ['Материалы на выбор', 'Показываем образцы, а не «каталог на фото».'],
        ['Сроки в договоре', 'Дата монтажа фиксируется.']
      ]
    },
    repair: {
      label: 'Ремонт квартир', theme: 'sand', accent: '#b3542e', cta: 'Обсудить смету',
      tagline: 'Ремонт квартир в {cityPrep} — со сметой, сроками и фотоотчётом',
      services: [
        ['Косметический ремонт', 'Стены, потолок, полы, замена покрытий.', 'от 4 500 ₽/м²'],
        ['Капитальный', 'Стяжка, штукатурка, электрика, сантехника.', 'от 8 000 ₽/м²'],
        ['Санузел под ключ', 'Плитка, разводка, установка.', 'от 90 000 ₽'],
        ['Электрика', 'Щиток, розетки, освещение по плану.', 'по смете'],
        ['Дизайн-проект', 'Планировка, визуализация, ведомости.', 'от 1 500 ₽/м²']
      ],
      advantages: [
        ['Смета до старта', 'Понятно, за что платите.'],
        ['Фотоотчёт', 'Каждый этап — в чате, без «приезжайте и смотрите».'],
        ['Своя бригада', 'Без случайных людей с улицы.']
      ]
    },
    tutor: {
      label: 'Репетитор', theme: 'mono', accent: '#3b5bdb', cta: 'Записаться',
      tagline: 'Подготовка к экзаменам в {cityPrep} — по плану, без воды',
      services: [
        ['Подготовка к ОГЭ', 'Математика, русский, физика.', 'от 800 ₽/час'],
        ['Подготовка к ЕГЭ', 'Разбор заданий и пробные экзамены.', 'от 1 000 ₽/час'],
        ['Школьная программа', '5–9 класс, закрываем пробелы.', 'от 700 ₽/час'],
        ['Онлайн-занятия', 'Та же программа, доска и записи уроков.', 'от 700 ₽/час']
      ],
      advantages: [
        ['План на месяц', 'Видно, что и зачем учим.'],
        ['Пробные экзамены', 'Проверка по критериям.'],
        ['Отчёты родителям', 'Раз в две недели.']
      ]
    },
    other: {
      label: 'Бизнес', theme: 'warm', accent: '#a86b4a', cta: 'Связаться',
      tagline: 'Дело, которому доверяют — в {cityPrep}',
      services: [
        ['Услуга 1', 'Коротко: что входит и для кого.', 'цена'],
        ['Услуга 2', 'Коротко: что входит и для кого.', 'цена'],
        ['Услуга 3', 'Коротко: что входит и для кого.', 'цена']
      ],
      advantages: [
        ['Понятно', 'Без мелкого шрифта и скрытых условий.'],
        ['Быстро', 'Отвечаем и приезжаем в срок.'],
        ['Честно', 'Если не берёмся — скажем сразу.']
      ]
    }
  };

  var THEMES = {
    warm: { name: 'Тёплая', paper: '#faf5f1', ink: '#161011', accent: '#a86b4a', soft: '#e8c3a5', em: '#f3c3ad', muted: '#6d6a66', line: 'rgba(0,0,0,.12)', display: "Georgia,'Times New Roman',serif", heroImg: 'radial' },
    noir: { name: 'Графит', paper: '#f2f3f5', ink: '#0b0d10', accent: '#ff5a1f', soft: '#9fb4c7', em: '#ffb08a', muted: '#5f646b', line: 'rgba(0,0,0,.13)', display: "-apple-system,'Segoe UI',Roboto,sans-serif", heroImg: 'radial' },
    mint: { name: 'Мята', paper: '#f4faf8', ink: '#0b1f1c', accent: '#0f8f7a', soft: '#bfe8de', em: '#9fe0d2', muted: '#5d6b68', line: 'rgba(0,0,0,.11)', display: "-apple-system,'Segoe UI',Roboto,sans-serif", heroImg: 'radial' },
    sand: { name: 'Песок', paper: '#f4f1ea', ink: '#1b1a17', accent: '#8a6a3f', soft: '#ddc9a8', em: '#e6c9a3', muted: '#6b665c', line: 'rgba(0,0,0,.13)', display: "Georgia,'Times New Roman',serif", heroImg: 'radial' },
    cafe: { name: 'Кофе', paper: '#fbf6ee', ink: '#241a12', accent: '#7a4a2b', soft: '#e3c9a8', em: '#f0c9a0', muted: '#6f6357', line: 'rgba(0,0,0,.12)', display: "Georgia,'Times New Roman',serif", heroImg: 'radial' },
    mono: { name: 'Моно', paper: '#f5f5f3', ink: '#121314', accent: '#3b5bdb', soft: '#c9d3f7', em: '#b9c6ff', muted: '#62666d', line: 'rgba(0,0,0,.12)', display: "-apple-system,'Segoe UI',Roboto,sans-serif", heroImg: 'radial' }
  };

  var SITE_CSS = `
:root{--r:18px}
*,*::before,*::after{box-sizing:border-box}
html{scroll-behavior:smooth;-webkit-text-size-adjust:100%}
body{margin:0;background:var(--paper);color:var(--ink);font-family:var(--sans);font-size:17px;line-height:1.65;-webkit-font-smoothing:antialiased;text-rendering:optimizeLegibility;overflow-x:hidden}
img,svg{display:block;max-width:100%}
a{color:inherit}
.wrap{max-width:1120px;margin:0 auto;padding:0 28px}
.nav{position:absolute;top:0;left:0;right:0;z-index:5}
.nav .wrap{display:flex;align-items:center;justify-content:space-between;height:78px;gap:16px}
.brand{display:flex;align-items:center;gap:12px;font-size:12.5px;letter-spacing:.18em;text-transform:uppercase;color:rgba(255,255,255,.75);text-decoration:none;white-space:nowrap}
.brand b{width:30px;height:30px;border-radius:9px;background:var(--accent);color:#fff;display:grid;place-items:center;font-family:var(--display);font-size:15px;letter-spacing:0;flex:0 0 auto}
.nav .tel{font-size:13.5px;letter-spacing:.04em;color:rgba(255,255,255,.88);text-decoration:none;border-bottom:1px solid rgba(255,255,255,.25);padding-bottom:2px;white-space:nowrap}
.hero{position:relative;background:var(--ink);color:#fff;padding:clamp(118px,14vw,180px) 0 clamp(70px,9vw,110px);overflow:hidden}
.hero::before{content:'';position:absolute;z-index:0;inset:-45% -12%;background:
 radial-gradient(42% 38% at 16% 6%,var(--accent) 0%,transparent 62%),
 radial-gradient(38% 36% at 84% 0%,var(--soft) 0%,transparent 60%),
 radial-gradient(60% 48% at 56% 112%,var(--accent) 0%,transparent 66%);
 opacity:.9;filter:blur(78px);mix-blend-mode:screen}
.hero::after{content:'';position:absolute;z-index:1;inset:0;background:linear-gradient(180deg,rgba(0,0,0,.34) 0%,rgba(0,0,0,.04) 46%,rgba(0,0,0,.42) 100%)}
.hero>.wrap{position:relative;z-index:2}
.mark{position:absolute;right:-3%;top:3%;z-index:0;font-family:var(--display);font-style:italic;font-size:clamp(190px,32vw,540px);line-height:.68;color:#fff;opacity:.055;pointer-events:none;user-select:none}
.eyebrow{margin:0 0 24px;font-size:11.5px;letter-spacing:.24em;text-transform:uppercase;color:var(--soft)}
.eyebrow span{opacity:.5;margin:0 10px}
h1{margin:0;font-size:clamp(36px,6.4vw,80px);line-height:.99;letter-spacing:-.035em;font-weight:800;max-width:16ch}
h1 em{font-family:var(--display);font-style:italic;font-weight:400;letter-spacing:-.01em;color:var(--em,var(--soft))}
.hero .sub{margin:24px 0 0;font-size:clamp(16px,1.9vw,20px);line-height:1.55;color:rgba(255,255,255,.76);max-width:47ch}
.chip{display:inline-flex;align-items:center;gap:9px;margin:30px 0 0;padding:8px 16px;border-radius:999px;border:1px solid rgba(255,255,255,.22);font-size:13px;color:rgba(255,255,255,.9)}
.chip i{font-style:normal;color:#ffce4d}
.chip s{text-decoration:none;opacity:.55;font-size:11.5px;letter-spacing:.1em;text-transform:uppercase}
.actions{display:flex;flex-wrap:wrap;gap:12px;margin-top:34px}
.btn{display:inline-flex;align-items:center;gap:9px;padding:15px 26px;border-radius:13px;text-decoration:none;font-size:15px;font-weight:600;letter-spacing:-.01em;transition:transform .18s ease,box-shadow .18s ease,background .18s ease}
.btn:hover{transform:translateY(-2px)}
.btn--primary{background:var(--accent);color:#fff;box-shadow:0 14px 34px -12px rgba(0,0,0,.55)}
.btn--ghost{border:1px solid rgba(255,255,255,.28);color:#fff}
.btn--ghost:hover{background:rgba(255,255,255,.08)}
.sec{padding:clamp(62px,8.5vw,108px) 0}
.label{margin:0 0 18px;font-size:11.5px;letter-spacing:.24em;text-transform:uppercase;color:var(--accent)}
h2{margin:0;font-size:clamp(26px,3.5vw,42px);line-height:1.09;letter-spacing:-.03em;font-weight:750;max-width:22ch}
.about{display:grid;grid-template-columns:1.02fr .98fr;gap:clamp(28px,5vw,68px);align-items:start}
.about p{margin:0;color:var(--muted);font-size:16px;max-width:52ch}
.about .lead{color:var(--ink);font-size:clamp(19px,2.05vw,24px);line-height:1.45;letter-spacing:-.015em;max-width:46ch}
.about p+p{margin-top:14px}
.rule{height:1px;background:var(--line);margin:22px 0}
.svc{border-top:1px solid var(--line);padding:22px 0}
.svc:last-child{border-bottom:1px solid var(--line)}
.svc .row{display:grid;grid-template-columns:52px 1fr auto;gap:clamp(12px,2.4vw,26px);align-items:start}
.svc .n{font-family:var(--display);font-style:italic;font-size:19px;color:var(--accent);padding-top:3px}
.svc h3{margin:0;font-size:clamp(18px,2vw,22px);letter-spacing:-.02em;font-weight:700}
.svc p{margin:5px 0 0;color:var(--muted);font-size:15px;max-width:52ch}
.svc .price{font-size:15px;font-weight:650;white-space:nowrap;padding-top:3px;color:var(--ink)}
.cards{display:grid;grid-template-columns:repeat(3,1fr);gap:16px;margin-top:clamp(28px,4vw,44px)}
.card{background:#fff;border:1px solid var(--line);border-radius:var(--r);padding:26px 24px}
.card h3{margin:0 0 8px;font-size:17px;letter-spacing:-.015em}
.card p{margin:0;color:var(--muted);font-size:14.5px;line-height:1.55}
.quote{margin:0;padding:clamp(54px,8vw,92px) 0;border-top:1px solid var(--line);border-bottom:1px solid var(--line);text-align:center}
.quote blockquote{margin:0 auto;font-family:var(--display);font-style:italic;font-size:clamp(22px,3.3vw,36px);line-height:1.28;letter-spacing:-.01em;max-width:24ch}
.quote figcaption{margin-top:20px;font-size:11.5px;letter-spacing:.2em;text-transform:uppercase;color:var(--muted)}
.contact{background:var(--ink);color:#fff;border-radius:26px;padding:clamp(38px,6vw,70px);position:relative;overflow:hidden}
.contact::before{content:'';position:absolute;left:-20%;right:-20%;bottom:-62%;height:72%;background:radial-gradient(50% 60% at 50% 100%,var(--accent) 0%,transparent 70%);opacity:.5;filter:blur(60px)}
.contact .label{color:var(--soft)}
.contact h2{color:#fff;position:relative}
.contact .phone{display:block;margin-top:26px;font-size:clamp(25px,4vw,42px);font-weight:700;letter-spacing:-.03em;text-decoration:none;color:#fff}
.contact .actions{margin-top:26px;position:relative}
.contact .notes{margin:24px 0 0;color:rgba(255,255,255,.62);font-size:14px;position:relative}
footer{padding:40px 0 54px;font-size:13px;color:var(--muted);display:flex;justify-content:space-between;gap:16px;flex-wrap:wrap}
footer a{color:var(--muted);text-decoration:none;border-bottom:1px solid var(--line)}
.hint{display:inline-block;margin-left:8px;padding:2px 7px;border-radius:6px;background:rgba(0,0,0,.06);color:var(--muted);font-size:10.5px;letter-spacing:.08em;text-transform:uppercase;vertical-align:middle}
.demo-bar{position:fixed;left:0;right:0;bottom:0;z-index:60;display:flex;gap:10px;align-items:center;justify-content:center;flex-wrap:wrap;padding:10px 16px;background:rgba(12,12,13,.94);color:#fff;font-size:13px;backdrop-filter:blur(10px)}
.demo-bar b{font-weight:600}
.demo-bar a{color:#fff;text-decoration:none;border-bottom:1px solid rgba(255,255,255,.45);padding-bottom:1px}
body.has-demo-bar{padding-bottom:52px}
@keyframes rise{from{opacity:0;transform:translateY(16px)}to{opacity:1;transform:none}}
.hero .eyebrow,.hero h1,.hero .sub,.hero .chip,.hero .actions{animation:rise .8s cubic-bezier(.2,.7,.2,1) both}
.hero h1{animation-delay:.06s}.hero .sub{animation-delay:.13s}.hero .chip{animation-delay:.19s}.hero .actions{animation-delay:.25s}
@media(max-width:820px){
 .about{grid-template-columns:1fr}
 .cards{grid-template-columns:1fr}
 .svc .row{grid-template-columns:34px 1fr;gap:12px}
 .svc .price{grid-column:2;padding-top:6px;color:var(--accent)}
 .contact{border-radius:18px}
 footer{flex-direction:column;gap:8px}
 .nav .tel{font-size:12.5px}
 .mark{display:none}
 .demo-bar{font-size:12px;padding:8px 12px;gap:6px;text-align:center}
 .demo-more{display:none}
 body.has-demo-bar{padding-bottom:76px}
}
@media(prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
@media print{.demo-bar,.nav{display:none}.hero{background:#fff;color:#000}}
`;

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function digits(s) { return String(s || '').replace(/\D+/g, ''); }
  function waPhone(s) {
    var d = digits(s);
    if (!d) return '';
    if (d.length === 11 && d[0] === '8') d = '7' + d.slice(1);
    if (d.length === 10) d = '7' + d;
    return d;
  }
  function telHref(s) {
    var d = digits(s);
    return d ? 'tel:+' + (d.length === 11 && d[0] === '8' ? '7' + d.slice(1) : d) : '';
  }
  function fmtPhone(s) {
    var d = digits(s);
    if (d.length === 11) d = d.slice(1);
    if (d.length !== 10) return String(s || '');
    return '+' + '7' + ' (' + d.slice(0, 3) + ') ' + d.slice(3, 6) + '-' + d.slice(6, 8) + '-' + d.slice(8, 10);
  }
  function mapHref(q) { return 'https://yandex.ru/maps/?text=' + encodeURIComponent(q); }
  function cityPrep(city) {
    var c = String(city || '').trim();
    if (!c) return '';
    var low = c.toLowerCase();
    if (/[\u0438\u043e\u0435\u0443\u044e\u044b\u044d]$/.test(low)) return c;
    if (/[\u0430\u044f]$/.test(low)) return c.slice(0, -1) + '\u0435';
    if (/\u044c$/.test(low)) return c.slice(0, -1) + '\u0438';
    return c + '\u0435';
  }
  function heroTitle(tag) {
    var t = String(tag || '').trim();
    var m = t.match(/^(.+?)\s+[—–-]\s+(.+)$/);
    if (m) return esc(m[1]) + ' <em>' + esc(m[2]) + '</em>';
    var w = t.split(/\s+/);
    if (w.length > 4) {
      var i = Math.ceil(w.length / 2);
      return esc(w.slice(0, i).join(' ')) + ' <em>' + esc(w.slice(i).join(' ')) + '</em>';
    }
    return esc(t);
  }
  function firstLetter(name) {
    var m = String(name || '').trim().match(/[A-Za-zА-Яа-яЁё0-9]/);
    return m ? m[0].toUpperCase() : 'D';
  }
  function normalize(spec) {
    var s = Object.assign({}, spec || {});
    var niche = NICHES[s.niche] ? s.niche : 'other';
    var P = NICHES[niche];
    s.niche = niche;
    s.brand = String(s.brand || '').trim() || 'Ваш бизнес';
    s.city = String(s.city || '').trim() || 'Якутск';
    s.cityPrep = cityPrep(s.city);
    s.theme = THEMES[s.theme] ? s.theme : P.theme;
    s.accent = /^#[0-9a-f]{6}$/i.test(String(s.accent || '')) ? s.accent : P.accent;
    s.sub = String(s.sub || '').trim() ||
      'Позвоните или напишите в WhatsApp — ответим на вопросы и подскажем по услугам и ценам.';
    s.tagline = String(s.tagline || '').trim() ||
      P.tagline.replace(/\{cityPrep\}/g, s.cityPrep).replace(/\{city\}/g, s.city);
    s.about = String(s.about || '').trim();
    s.phone = String(s.phone || '').trim();
    s.wa = waPhone(s.wa || s.phone);
    s.addr = String(s.addr || '').trim();
    s.hours = String(s.hours || '').trim();
    s.rating = String(s.rating || '').trim();
    s.reviews = String(s.reviews || '').trim();
    s.quote = String(s.quote || '').trim();

    s.services = Array.isArray(s.services) ? s.services.filter(function (x) { return x && (x.name || x[0]); }) : [];
    if (!s.services.length) {
      s.services = P.services.map(function (r) { return { name: r[0], desc: r[1], price: r[2] }; });
      s.servicesFromPreset = true;
    } else {
      s.services = s.services.map(function (x) {
        return Array.isArray(x)
          ? { name: x[0], desc: x[1], price: x[2] }
          : { name: x.name || '', desc: x.desc || '', price: x.price || '' };
      });
    }
    s.advantages = Array.isArray(s.advantages) ? s.advantages.filter(function (x) { return x && (x.title || x[0]); }) : [];
    if (!s.advantages.length) {
      s.advantages = P.advantages.map(function (r) { return { title: r[0], text: r[1] }; });
      s.advantagesFromPreset = true;
    } else {
      s.advantages = s.advantages.map(function (x) {
        return Array.isArray(x) ? { title: x[0], text: x[1] } : { title: x.title || '', text: x.text || '' };
      });
    }
    s.demo = s.demo !== false;
    s.label = P.label;
    s.cta = P.cta;
    return s;
  }

  function servicesHtml(s) {
    return s.services.map(function (x, i) {
      var n = String(i + 1); if (n.length < 2) n = '0' + n;
      var price = x.price ? '<span class="price">' + esc(x.price) + '</span>' : '<span class="price"></span>';
      return '<div class="svc"><div class="row"><span class="n">' + n + '</span><div><h3>' +
        esc(x.name) + '</h3>' + (x.desc ? '<p>' + esc(x.desc) + '</p>' : '') + '</div>' + price + '</div></div>';
    }).join('');
  }

  function cardsHtml(s) {
    return s.advantages.map(function (x) {
      return '<div class="card"><h3>' + esc(x.title) + '</h3>' + (x.text ? '<p>' + esc(x.text) + '</p>' : '') + '</div>';
    }).join('');
  }

  function renderSite(rawSpec) {
    var s = normalize(rawSpec);
    var T = THEMES[s.theme];
    var tel = telHref(s.phone);
    var wa = s.wa ? 'https://wa.me/' + s.wa : '';
    var mapQ = [s.brand, s.addr, s.city].filter(Boolean).join(' ');
    var map = mapHref(mapQ);
    var year = new Date().getFullYear();
    var title = s.brand + ' — ' + s.label + ' в ' + s.cityPrep;
    var desc = (s.about || s.tagline).replace(/\s+/g, ' ').slice(0, 180);
    var demoHint = s.demo ? '<span class="hint">пример</span>' : '';

    var ratingChip = '';
    if (s.rating) {
      ratingChip = '<p class="chip"><i>★</i>' + esc(s.rating) +
        (s.reviews ? '<s>' + esc(s.reviews) + ' отзывов · 2ГИС</s>' : '<s>2ГИС</s>') + '</p>';
    }

    var heroActions = [];
    if (tel) heroActions.push('<a class="btn btn--primary" href="' + esc(tel) + '">Позвонить</a>');
    if (wa) heroActions.push('<a class="btn btn--ghost" href="' + esc(wa) + '" target="_blank" rel="noopener">WhatsApp</a>');
    heroActions.push('<a class="btn btn--ghost" href="' + esc(map) + '" target="_blank" rel="noopener">На карте</a>');

    var contactActions = [];
    if (wa) contactActions.push('<a class="btn btn--primary" href="' + esc(wa) + '" target="_blank" rel="noopener">Написать в WhatsApp</a>');
    if (tel) contactActions.push('<a class="btn btn--ghost" href="' + esc(tel) + '">Позвонить</a>');

    var notes = [];
    if (s.hours) notes.push(esc(s.hours));
    if (s.addr) notes.push(esc(s.addr));
    if (!notes.length) notes.push('Позвоните или напишите — подскажем по услугам и свободному времени.');

    var aboutText = s.about ||
      ('«' + s.brand + '» — ' + s.label.toLowerCase() + ' в ' + s.cityPrep + '. ' + s.tagline +
       '. Позвоните или напишите в WhatsApp: подскажем по услугам, ценам и свободному времени.');
    var aboutExtra = '';
    if (s.rating) aboutExtra = (s.reviews ? s.reviews + ' отзывов' : 'Отзывы') + ' и оценка ' + s.rating + ' в 2ГИС — это то, что видит клиент до звонка.';

    var quoteHtml = s.quote ? (
      '<section class="quote"><div class="wrap"><figure style="margin:0">' +
      '<blockquote>«' + esc(s.quote) + '»</blockquote>' +
      '<figcaption>' + esc(s.brand) + ' · ' + esc(s.city) + '</figcaption>' +
      '</figure></div></section>') : '';

    var schema = {
      '@context': 'https://schema.org',
      '@type': 'LocalBusiness',
      name: s.brand,
      description: desc,
      telephone: s.phone || undefined,
      address: s.addr ? { '@type': 'PostalAddress', streetAddress: s.addr, addressLocality: s.city, addressCountry: 'RU' } : undefined,
      url: s.url || undefined,
      image: undefined,
      areaServed: s.city
    };
    if (s.rating) {
      schema.aggregateRating = {
        '@type': 'AggregateRating',
        ratingValue: String(s.rating).replace(',', '.'),
        reviewCount: s.reviews || undefined,
        bestRating: '5'
      };
    }
    Object.keys(schema).forEach(function (k) { if (schema[k] === undefined) delete schema[k]; });

    var head = [
      '<!DOCTYPE html>',
      '<html lang="ru">',
      '<head>',
      '<meta charset="utf-8">',
      '<meta name="viewport" content="width=device-width, initial-scale=1">',
      '<title>' + esc(title) + '</title>',
      '<meta name="description" content="' + esc(desc) + '">',
      '<meta name="robots" content="' + (s.demo ? 'noindex, follow' : 'index, follow') + '">',
      '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; img-src data:; base-uri \'none\'; form-action \'none\'">',
      '<meta name="theme-color" content="' + T.ink + '">',
      '<meta property="og:type" content="website">',
      '<meta property="og:title" content="' + esc(title) + '">',
      '<meta property="og:description" content="' + esc(desc) + '">',
      '<meta property="og:locale" content="ru_RU">',
      s.url ? '<link rel="canonical" href="' + esc(s.url) + '"><meta property="og:url" content="' + esc(s.url) + '">' : '',
      '<link rel="icon" href="data:image/svg+xml,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="16" fill="' + s.accent + '"/><text x="32" y="44" font-family="Georgia,serif" font-size="30" fill="#fff" text-anchor="middle">' + esc(firstLetter(s.brand)) + '</text></svg>') + '">',
      '<script type="application/ld+json">' + JSON.stringify(schema).replace(/</g, '\\u003c') + '</script>',
      '<style>' + SITE_CSS + '</style>',
      '</head>'
    ].join('\n');

    var bodyStyles = '--ink:' + T.ink + ';--paper:' + T.paper + ';--accent:' + s.accent +
      ';--soft:' + T.soft + ';--em:' + T.em + ';--muted:' + T.muted + ';--line:' + T.line + ';--display:' + T.display +
      ';--sans:-apple-system,BlinkMacSystemFont,\'Segoe UI\',Roboto,\'Helvetica Neue\',Arial,sans-serif';

    var body = [
      '<body data-theme="' + s.theme + '" data-niche="' + s.niche + '" style="' + bodyStyles + '"' + (s.demo ? ' class="has-demo-bar"' : '') + '>',
      '<section class="hero" id="top">',
      '<header class="nav"><div class="wrap">',
      '<a class="brand" href="#top"><b>' + esc(firstLetter(s.brand)) + '</b>' + esc(s.brand) + '</a>',
      tel ? '<a class="tel" href="' + esc(tel) + '">' + esc(fmtPhone(s.phone)) + '</a>' : '',
      '</div></header>',
      '<div class="wrap">',
      '<span class="mark" aria-hidden="true">' + esc(firstLetter(s.brand)) + '</span>',
      '<p class="eyebrow">' + esc(s.city) + '<span>·</span>' + esc(s.label) + '</p>',
      '<h1>' + heroTitle(s.tagline) + '</h1>',
      '<p class="sub">' + esc(s.sub) + '</p>',
      ratingChip,
      '<div class="actions">' + heroActions.join('') + '</div>',
      '</div>',
      '</section>',

      '<section class="sec"><div class="wrap about">',
      '<div><p class="label">О нас</p><h2>' + esc(s.label) + ' в ' + esc(s.cityPrep) + '</h2></div>',
      '<div><p class="lead">' + esc(aboutText) + '</p>' +
      (aboutExtra ? '<div class="rule"></div><p>' + esc(aboutExtra) + '</p>' : '') +
      '</div></div></section>',

      '<section class="sec" id="services" style="padding-top:0"><div class="wrap">',
      '<p class="label">Услуги' + demoHint + '</p>',
      '<h2>Что мы делаем</h2>',
      '<div style="margin-top:clamp(28px,4vw,46px)">' + servicesHtml(s) + '</div>',
      '</div></section>',

      '<section class="sec" style="padding-top:0"><div class="wrap">',
      '<p class="label">Почему мы' + demoHint + '</p>',
      '<div class="cards">' + cardsHtml(s) + '</div>',
      '</div></section>',

      quoteHtml,

      '<section class="sec"><div class="wrap"><div class="contact">',
      '<p class="label">Контакты</p>',
      '<h2>' + esc(s.cta) + '</h2>',
      tel ? '<a class="phone" href="' + esc(tel) + '">' + esc(fmtPhone(s.phone)) + '</a>' : '',
      '<div class="actions">' + contactActions.join('') + '</div>',
      '<p class="notes">' + notes.join(' · ') + '</p>',
      '</div></div></section>',

      '<footer class="wrap"><span>© ' + year + ' · ' + esc(s.brand) + '</span>' +
      '<span>Сайт: <a href="' + STUDIO_URL + '" target="_blank" rel="noopener">' + STUDIO_NAME + '</a></span></footer>',

      s.demo ? '<div class="demo-bar"><b>Демо-макет</b> для «' + esc(s.brand) + '»<span class="demo-more"> · тексты и цены — пример</span>' +
        ' <a href="' + STUDIO_URL + '" target="_blank" rel="noopener">Забрать сайт →</a></div>' : '',

      '</body></html>'
    ].join('\n');

    return head + '\n' + body;
  }

  global.DS = {
    renderSite: renderSite,
    normalize: normalize,
    cityPrep: cityPrep,
    NICHES: NICHES,
    THEMES: THEMES,
    STUDIO_URL: STUDIO_URL,
    SELLER_WA: SELLER_WA
  };
})(window);
