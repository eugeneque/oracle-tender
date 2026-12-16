import { motion } from "motion/react";
import type { Variants } from "motion/react";
import { useCallback, useEffect, useState } from "react";
import type { CSSProperties, ReactNode } from "react";
import { ArrowRight, BookOpen, Check, ChevronDown, ChevronRight, Clock3, Copy, Link2, Lock, Plus, Search, ShieldCheck, SlidersHorizontal, Star, X } from "lucide-react";
import { Link } from "react-router-dom";

import { EASE_OUT, staggerContainer } from "../../utils/motion";
import type { Slide } from "../../content/homeSlides";

// Итоговый экран в духе Apple-кейноута: мозаика плиток разного размера вокруг яркой
// центральной плитки. На плитке — короткое имя и мини-иллюстрация нововведения; полный
// текст открывается по нажатию. Раскладка задаётся `grid-template-areas` (класс `.bento` в
// index.css): имя области = `id` плитки, центральная — `hero`. С 24.10.2026 центральная плитка
// необязательна: у нововведений её место занял блок Миры над мозаикой (MiraSpotlight.tsx).

// ——— Мини-иллюстрации плиток ————————————————————————————————————————————————
// Редизайн 24.10.2026 под новый облик: монохром на графите и один акцент — фирменный синий
// (`indigo`). Цветные точки — только там, где цвет и есть смысл (работает / ошибка).

function Pill({ children, className = "" }: { children: ReactNode; className?: string }) {
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full bg-white/[0.06] px-2.5 py-1 text-[11px] text-zinc-300 ${className}`}>
      {children}
    </span>
  );
}

/** Строка-плашка мини-иллюстрации: подпись слева, значение справа. */
function Row({ children, className = "" }: { children: ReactNode; className?: string }) {
  return (
    <div className={`flex items-center gap-2 rounded-lg bg-white/[0.05] px-2.5 py-1.5 text-[10.5px] ${className}`}>{children}</div>
  );
}

function StepsVisual() {
  return (
    <div className="flex items-center">
      {[1, 2, 3, 4, 5].map((n) => (
        <div key={n} className="flex items-center">
          {n > 1 && <span className="h-px w-3 bg-indigo-400/40 sm:w-5" />}
          <span
            className={`flex h-8 w-8 items-center justify-center rounded-full text-sm font-semibold ${
              n === 2 ? "bg-indigo-500 text-snow shadow-[0_0_24px_rgba(24,93,241,0.6)]" : "border border-white/15 text-zinc-400"
            }`}
          >
            {n}
          </span>
        </div>
      ))}
    </div>
  );
}

// Иллюстрации нововведений ноября и декабря (16.12.2026); октябрьские сняты вместе с плитками.
// Названия, числа и организации в них — примеры для картинки, не данные системы.
const VISUALS: Record<string, () => ReactNode> = {
  finished: () => (
    <div className="w-full max-w-[400px] space-y-1.5 text-left">
      {[
        { title: "Поставка ПУ, 1 200 шт.", winner: "МИРТЕК", price: "12,4 млн ₽", ours: true, note: "по договору" },
        { title: "Счётчики АСКУЭ для РЭС", winner: "ООО «Энергоучёт»", price: "6,1 млн ₽", ours: false, note: "по протоколу" },
      ].map((row) => (
        <div key={row.title} className="rounded-xl bg-white/[0.04] px-3 py-2 shadow-[inset_0_0_0_1px_rgb(var(--c-white)/0.07)]">
          <div className="flex items-center gap-2">
            <span className="min-w-0 flex-1 truncate text-[11.5px] font-medium text-zinc-100">{row.title}</span>
            <span className="shrink-0 rounded-full bg-white/[0.06] px-2 py-0.5 text-[9.5px] text-zinc-400">Завершён</span>
          </div>
          <div className="mt-1 flex items-center gap-2 text-[10.5px]">
            <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${row.ours ? "bg-emerald-400" : "bg-zinc-500"}`} />
            <span className={`min-w-0 flex-1 truncate ${row.ours ? "text-emerald-300" : "text-zinc-300"}`}>{row.winner}</span>
            <span className="shrink-0 tabular-nums text-zinc-300">{row.price}</span>
            <span className="hidden shrink-0 text-[10px] text-zinc-500 sm:inline">{row.note}</span>
          </div>
        </div>
      ))}
    </div>
  ),
  "share-link": () => (
    <div className="flex w-full max-w-[200px] flex-col items-center gap-2.5">
      <span className="flex items-center gap-1.5 rounded-full bg-indigo-500 px-3 py-1.5 text-[11px] font-medium text-snow">
        <Link2 size={12} /> Скопировать ссылку
      </span>
      <span className="flex w-full items-center gap-1.5 truncate rounded-lg bg-white/[0.05] px-2.5 py-1.5 text-[10px] text-zinc-400">
        <Copy size={10} className="shrink-0 text-indigo-300" />
        <span className="truncate">sova/tenders/32616712092</span>
      </span>
    </div>
  ),
  roles: () => (
    <div className="w-full max-w-[200px] space-y-1.5 text-left">
      {[
        ["Специалист", "проверяет", false],
        ["Менеджер", "на проверке", true],
      ].map(([role, note, locked]) => (
        <Row key={String(role)}>
          <span className="min-w-0 flex-1 truncate text-zinc-200">{role}</span>
          <span className="flex shrink-0 items-center gap-1 text-[10px] text-zinc-500">
            {locked ? <Lock size={9} /> : <Check size={10} className="text-indigo-300" />}
            {note}
          </span>
        </Row>
      ))}
      <span className="block text-center text-[10px] text-zinc-500">«Тендеры → Ответы»</span>
    </div>
  ),
  "eis-docs": () => (
    <div className="flex w-full max-w-[420px] items-center gap-3 text-left">
      <div className="flex-1 space-y-1">
        {[
          ["Техническое задание.docx", true],
          ["Проект договора.pdf", true],
          ["Извещение.odt", false],
        ].map(([name, done]) => (
          <Row key={String(name)}>
            <span className="min-w-0 flex-1 truncate text-zinc-200">{name}</span>
            {done ? (
              <Check size={11} className="shrink-0 text-indigo-300" />
            ) : (
              <span className="shrink-0 text-[10px] text-zinc-500">докачивается</span>
            )}
          </Row>
        ))}
      </div>
      <div className="hidden w-[40%] flex-col gap-1.5 rounded-xl bg-white/[0.03] p-2.5 text-[10.5px] shadow-[inset_0_0_0_1px_rgb(var(--c-white)/0.08)] sm:flex">
        <span className="text-[10px] font-medium text-zinc-300">Карточка ЕИС</span>
        <span className="text-zinc-400">из открытых данных ЕИС</span>
        <span className="flex items-center gap-1.5 tabular-nums text-zinc-500"><Clock3 size={10} />24 дек · 10:00 МСК</span>
      </div>
    </div>
  ),
  monitoring: () => (
    <div className="w-full max-w-[400px] space-y-1.5 text-left">
      {[
        ["Срок подачи", "24 дек", "28 дек"],
        ["НМЦК", "14,2 млн ₽", "13,8 млн ₽"],
      ].map(([label, before, after]) => (
        <Row key={label}>
          <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-emerald-400" />
          <span className="w-[34%] shrink-0 truncate text-zinc-400">{label}</span>
          <span className="truncate tabular-nums text-zinc-500 line-through">{before}</span>
          <ArrowRight size={10} className="shrink-0 text-zinc-600" />
          <span className="truncate tabular-nums text-zinc-100">{after}</span>
        </Row>
      ))}
      <span className="block px-1 text-[10px] text-zinc-500">в «Журнале событий» и в сделке Bitrix24</span>
    </div>
  ),
  "bitrix-deal": () => (
    <div className="w-full max-w-[400px] text-left">
      <div className="mb-2 flex gap-1 text-[10px]">
        {["ТЗ", "Договор", "Участники и цены"].map((tab, n) => (
          <span key={tab} className={`rounded-md px-1.5 py-0.5 ${n === 1 ? "bg-white/10 text-zinc-100" : "text-zinc-500"}`}>
            {tab}
          </span>
        ))}
      </div>
      <div className="space-y-1">
        {[
          ["Аванс", "30 %"],
          ["Обеспечение договора", "5 %"],
          ["Неустойка", "требует проверки"],
        ].map(([label, value]) => (
          <Row key={label}>
            <span className="min-w-0 flex-1 truncate text-zinc-200">{label}</span>
            <span className="shrink-0 tabular-nums text-zinc-400">{value}</span>
          </Row>
        ))}
      </div>
    </div>
  ),
  "matrix-positions": () => (
    <div className="w-full max-w-[210px] space-y-1.5 text-left">
      <div className="flex gap-1 text-[10px]">
        {["Поз. 1", "Поз. 2", "Общие"].map((tab, n) => (
          <span key={tab} className={`rounded-md px-1.5 py-0.5 ${n === 0 ? "bg-white/10 text-zinc-100" : "text-zinc-500"}`}>
            {tab}
          </span>
        ))}
      </div>
      {[
        ["МИРТЕК", 96, true],
        ["Энергомера", 71, false],
      ].map(([maker, percent, best]) => (
        <Row key={String(maker)}>
          <span className="min-w-0 flex-1 truncate text-zinc-200">{maker}</span>
          <span className={`shrink-0 tabular-nums ${best ? "text-indigo-300" : "text-zinc-400"}`}>{percent} %</span>
        </Row>
      ))}
    </div>
  ),
  "price-vat": () => (
    <div className="w-full max-w-[200px] space-y-1 text-left text-[10.5px]">
      {[
        ["с НДС", "14 640 000 ₽"],
        ["без НДС", "12 000 000 ₽"],
      ].map(([label, value]) => (
        <Row key={label}>
          <span className="min-w-0 flex-1 text-zinc-500">{label}</span>
          <span className="tabular-nums text-zinc-100">{value}</span>
        </Row>
      ))}
      <span className="block px-1 pt-0.5 text-[10px] text-zinc-500">НДС 22 % · по цитате из документации</span>
    </div>
  ),
  "tenders-ui": () => (
    <div className="flex w-full max-w-[420px] items-center gap-3 text-left">
      <div className="flex-1 space-y-2">
        <div className="flex items-center gap-2 text-[10.5px]">
          <span className="text-zinc-200">Тендеры</span>
          <span className="tabular-nums text-zinc-500">1 240</span>
          <span className="tabular-nums text-emerald-400">+18</span>
          <span className="tabular-nums text-rose-400">−312</span>
        </div>
        <div className="flex items-center gap-2 rounded-full bg-white/[0.07] px-3 py-1.5 text-[11px] text-zinc-400">
          <Search size={12} />
          <span className="flex-1">Поиск</span>
          <span className="flex items-center gap-1 rounded-full bg-white/[0.08] px-2 py-0.5 text-[10px] text-zinc-200">
            <SlidersHorizontal size={10} /> Фильтры
          </span>
        </div>
      </div>
      <div className="hidden w-[38%] flex-col gap-1 rounded-xl bg-white/[0.03] p-2 text-[10px] shadow-[inset_0_0_0_1px_rgb(var(--c-white)/0.08)] sm:flex">
        {[
          ["Ресурсы", true],
          ["Профили отбора", true],
          ["Даты", false],
        ].map(([label, chosen]) => (
          <span key={String(label)} className={`flex items-center justify-between rounded-md px-1.5 py-1 ${chosen ? "text-zinc-200" : "text-zinc-500"}`}>
            {label}
            {chosen && <Check size={10} className="text-indigo-300" />}
          </span>
        ))}
      </div>
    </div>
  ),
  speed: () => (
    <div className="flex flex-col items-center gap-1.5">
      <span className="text-3xl font-semibold tabular-nums tracking-tight text-zinc-50">
        ×<span className="text-indigo-300">30</span>
      </span>
      <span className="text-[10px] text-zinc-500">поиск по слову</span>
      <Pill>
        <span className="h-1.5 w-1.5 rounded-full bg-indigo-400" /> «Все» — за доли секунды
      </Pill>
    </div>
  ),
  "all-sources": () => (
    <div className="flex w-full max-w-[210px] flex-col items-center gap-2.5">
      <div className="flex flex-wrap justify-center gap-1.5">
        {["ЕИС", "Госплан", "Тендерплан"].map((name) => (
          <Pill key={name}>{name}</Pill>
        ))}
      </div>
      <span className="flex items-center gap-1.5 text-[10px] tabular-nums text-zinc-500">
        <Clock3 size={11} /> с 1 января 2024 года
      </span>
    </div>
  ),
  "search-inn": () => (
    <div className="w-full max-w-[400px] space-y-2 text-left">
      <div className="flex items-center gap-2 rounded-full bg-white/[0.07] px-3 py-1.5 text-[11px] text-zinc-200 ring-1 ring-indigo-400/40">
        <Search size={12} className="text-indigo-300" />
        Костромская 223-ФЗ
      </div>
      <Row>
        <span className="min-w-0 flex-1 truncate text-zinc-300">Филиал «Костромаэнерго»</span>
        <span className="shrink-0 text-zinc-100">ИНН «Россети Центр»</span>
      </Row>
      <span className="block px-1 text-[10px] text-zinc-500">ИНН головной организации · до разбора</span>
    </div>
  ),
  "catalog-matrix": () => (
    <div className="w-full max-w-[400px] space-y-1 text-left text-[10.5px]">
      <Row>
        <ChevronDown size={11} className="shrink-0 text-zinc-400" />
        <span className="min-w-0 flex-1 truncate text-zinc-100">CE207 R7</span>
        <span className="shrink-0 text-[10px] text-zinc-500">6 исполнений</span>
      </Row>
      {["CE207 R7.849…", "CE207 R7.845…"].map((name) => (
        <div key={name} className="ml-5 truncate rounded-lg bg-white/[0.03] px-2.5 py-1.5 text-zinc-400">
          {name}
        </div>
      ))}
      <Row>
        <ChevronRight size={11} className="shrink-0 text-zinc-500" />
        <span className="min-w-0 flex-1 truncate text-zinc-300">Высоковольтные</span>
        <span className="shrink-0 text-[10px] text-zinc-500">одной строкой</span>
      </Row>
    </div>
  ),
  "ai-checks": () => (
    <div className="w-full max-w-[210px] space-y-1.5 text-left">
      <Row>
        <Check size={11} className="shrink-0 text-indigo-300" />
        <span className="min-w-0 flex-1 truncate text-zinc-200">ГИСП: свой корпус</span>
      </Row>
      <Row>
        <X size={11} className="shrink-0 text-zinc-500" />
        <span className="min-w-0 flex-1 truncate text-zinc-500 line-through">«проверила на сайте»</span>
      </Row>
      <div className="flex justify-center pt-0.5">
        <Pill>
          <ShieldCheck size={11} className="text-indigo-300" /> проверено кодом
        </Pill>
      </div>
    </div>
  ),
  wiki: () => (
    <div className="flex w-full max-w-[460px] items-center gap-3 text-left">
      <span className="hidden h-12 w-12 shrink-0 items-center justify-center rounded-2xl bg-white/[0.06] text-zinc-100 sm:flex">
        <BookOpen size={22} />
      </span>
      <div className="flex-1 space-y-1">
        <div className="flex items-center gap-2 rounded-full bg-white/[0.07] px-3 py-1.5 text-[11px] text-zinc-500">
          <Search size={12} /> Поиск по Wiki
        </div>
        <div className="flex flex-wrap gap-1.5 pt-1">
          {["Тендеры", "Разбор ИИ", "Матрица", "Каталог", "Частые вопросы"].map((name) => (
            <Pill key={name}>{name}</Pill>
          ))}
        </div>
      </div>
    </div>
  ),
  "meter-market": () => (
    <div className="w-full max-w-[400px] space-y-1.5 text-left text-[10.5px]">
      {[
        ["Производитель А", 100],
        ["Производитель Б", 72],
        ["Производитель В", 48],
        ["Производитель Г", 30],
      ].map(([label, width], n) => (
        <div key={String(label)} className="flex items-center gap-2.5">
          <span className="w-[34%] shrink-0 truncate text-zinc-400">{label}</span>
          <span className="flex-1">
            <span className={`block h-2 rounded-full ${n === 0 ? "bg-indigo-400" : "bg-white/[0.12]"}`} style={{ width: `${width}%` }} />
          </span>
        </div>
      ))}
      <span className="block pt-0.5 text-[10px] text-zinc-500">поверки ФГИС «Аршин» · год, квартал, месяц</span>
    </div>
  ),
  "market-preview": () => (
    <div className="w-full max-w-[400px] space-y-1 text-left text-[10.5px]">
      <Row className="bg-rose-500/10">
        <span className="w-3 shrink-0 text-rose-300">−</span>
        <span className="min-w-0 flex-1 truncate text-rose-200/80">Интерфейс: RS-485</span>
      </Row>
      <Row className="bg-emerald-500/10">
        <span className="w-3 shrink-0 text-emerald-300">+</span>
        <span className="min-w-0 flex-1 truncate text-emerald-200">Интерфейс: RS-485, PLC</span>
      </Row>
      <div className="flex justify-end gap-1.5 pt-1">
        <span className="rounded-full bg-white/[0.05] px-2.5 py-1 text-[10px] text-zinc-400">Ошибка?</span>
        <span className="rounded-full bg-indigo-500 px-2.5 py-1 text-[10px] font-medium text-snow">Применить</span>
      </div>
    </div>
  ),
  "meter-code-dictionary": () => (
    <div className="w-full max-w-[400px] space-y-1 text-left text-[10.5px]">
      {[
        ["G", "GSM"],
        ["P", "PLC"],
        ["D", "DIN-рейка"],
      ].map(([code, value]) => (
        <Row key={code}>
          <span className="w-6 shrink-0 font-semibold text-indigo-300">{code}</span>
          <span className="min-w-0 flex-1 truncate text-zinc-200">{value}</span>
          <span className="shrink-0 text-[10px] text-zinc-500">аналитик</span>
        </Row>
      ))}
    </div>
  ),
  "meter-device-catalog": () => (
    <div className="w-full max-w-[400px] space-y-1 text-left text-[10.5px]">
      {[
        ["Фаза", "3", false],
        ["Интерфейс", "RS-485, GSM", true],
        ["МПИ", "16 лет", false],
      ].map(([label, value, proposed]) => (
        <Row key={String(label)}>
          <span className="min-w-0 flex-1 truncate text-zinc-500">{label}</span>
          <span className="flex items-center gap-1 text-zinc-100">
            {value}
            {proposed && <span className="h-1.5 w-1.5 rounded-full bg-amber-400" />}
          </span>
        </Row>
      ))}
    </div>
  ),
  "users-activity": () => (
    <div className="w-full max-w-[400px] space-y-2">
      <div className="grid grid-cols-[repeat(14,minmax(0,1fr))] gap-1">
        {Array.from({ length: 42 }, (_, n) => {
          const level = (n * 7 + (n % 5) * 3) % 4;
          return (
            <span
              key={n}
              className={`aspect-square rounded-[3px] ${
                level === 3 ? "bg-indigo-400" : level === 2 ? "bg-indigo-400/50" : level === 1 ? "bg-indigo-400/20" : "bg-white/[0.06]"
              }`}
            />
          );
        })}
      </div>
      <div className="flex justify-between text-[10px] text-zinc-500">
        <span>активность за год</span>
        <span className="text-zinc-300">Скачать PDF</span>
      </div>
    </div>
  ),
  "system-update": () => (
    <div className="flex w-full max-w-[400px] items-center gap-3 text-left">
      <span className="relative flex h-11 w-11 shrink-0 items-center justify-center">
        <svg viewBox="0 0 36 36" className="h-11 w-11 -rotate-90">
          <circle cx="18" cy="18" r="15" fill="none" strokeWidth="3" className="stroke-white/10" />
          <circle cx="18" cy="18" r="15" fill="none" strokeWidth="3" strokeLinecap="round" strokeDasharray="94.2" strokeDashoffset="33" className="stroke-indigo-400" />
        </svg>
      </span>
      <div className="flex-1 space-y-1">
        <Row>
          <span className="rounded bg-white/[0.08] px-1.5 py-0.5 font-mono text-[9.5px] text-zinc-200">0e4a1ea</span>
          <span className="min-w-0 flex-1 truncate text-zinc-300">новая версия</span>
        </Row>
        <span className="block px-1 text-[10px] text-zinc-500">резервная копия · миграции · перезапуск</span>
      </div>
    </div>
  ),
  // ——— Гайд «С чего начать» ———
  "catalog-steps": StepsVisual,
  catalog: StepsVisual,
  manual: () => (
    <div className="flex h-20 w-28 flex-col items-center justify-center gap-1 rounded-2xl border border-dashed border-rose-300/40 text-rose-300">
      <Plus size={22} />
      <span className="text-[10px] text-zinc-400">файл документации</span>
    </div>
  ),
  tenders: () => (
    <div className="w-full max-w-[210px] space-y-1.5">
      {[0, 1, 2, 3].map((n) => (
        <div key={n} className="flex items-center gap-2 rounded-lg bg-white/[0.05] px-2.5 py-2">
          <span className={`h-1.5 w-1.5 rounded-full ${n === 1 ? "bg-zinc-600" : "bg-sky-400"}`} />
          <span className="h-1.5 flex-1 rounded-full bg-white/15" style={{ maxWidth: `${90 - n * 12}%` }} />
          <Star size={11} className={n === 0 ? "fill-amber-400 text-amber-400" : "text-zinc-700"} />
        </div>
      ))}
      <div className="flex items-center gap-1.5 pt-1 text-[10px] text-zinc-400">
        <span className="flex h-3 w-3 items-center justify-center rounded-[3px] bg-indigo-500">
          <Check size={9} className="text-snow" />
        </span>
        Только подобранные ИИ
      </div>
    </div>
  ),
  "tender-card": () => (
    <div className="w-full max-w-[210px] rounded-2xl bg-white/[0.05] p-3">
      <div className="flex gap-1 text-[10px]">
        <span className="rounded-md bg-white/10 px-1.5 py-0.5 text-zinc-100">Требования</span>
        <span className="px-1.5 py-0.5 text-zinc-500">Соответствие</span>
      </div>
      <div className="mt-3 space-y-1.5">
        {["bg-emerald-400", "bg-emerald-400", "bg-rose-400"].map((dot, n) => (
          <div key={n} className="flex items-center gap-2">
            <span className={`h-1.5 w-1.5 rounded-full ${dot}`} />
            <span className="h-1.5 flex-1 rounded-full bg-white/15" />
          </div>
        ))}
      </div>
      <div className="mt-3 rounded-full bg-emerald-500 py-1.5 text-center text-[10px] font-medium text-snow">Разобрать закупку</div>
    </div>
  ),
  company: () => (
    <div className="flex flex-col items-center gap-1.5">
      <Pill className="bg-violet-500/10 text-violet-200">Профиль компании</Pill>
      <Pill>История участий</Pill>
    </div>
  ),
  analytics: () => (
    <div className="flex h-16 items-end gap-1.5">
      {[40, 65, 50, 85, 60, 100].map((h, n) => (
        <span key={n} className="w-3 rounded-t-md bg-gradient-to-t from-sky-600/60 to-sky-300" style={{ height: `${h}%` }} />
      ))}
    </div>
  ),
  settings: () => (
    <div className="w-full max-w-[260px] space-y-2">
      {[
        ["Счётчики электроэнергии", true],
        ["АСКУЭ и УСПД", true],
        ["Трансформаторы тока", false],
      ].map(([label, on]) => (
        <div key={String(label)} className="flex items-center justify-between rounded-xl bg-white/[0.05] px-3 py-2 text-[11px] text-zinc-300">
          {label}
          <span className={`flex h-4 w-7 items-center rounded-full p-0.5 ${on ? "justify-end bg-amber-400" : "bg-white/15"}`}>
            <span className="h-3 w-3 rounded-full bg-white" />
          </span>
        </div>
      ))}
    </div>
  ),
  done: () => (
    <span className="flex h-16 w-16 items-center justify-center rounded-full bg-emerald-500/15 text-emerald-300">
      <Check size={30} />
    </span>
  ),
};

// ——— Описание по нажатию ————————————————————————————————————————————————————

export function SlideDetails({ slide, onClose }: { slide: Slide; onClose: () => void }) {
  const Icon = slide.icon;

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="keynote-fade fixed inset-0 z-50 flex items-center justify-center bg-scrim/60 p-4 backdrop-blur-sm" onClick={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-label={slide.title}
        onClick={(e) => e.stopPropagation()}
        className="keynote-rise relative max-h-[85vh] w-full max-w-2xl overflow-y-auto rounded-3xl border border-white/10 bg-zinc-900 p-8 shadow-[0_20px_60px_rgba(0,0,0,0.5)]"
      >
        <button
          onClick={onClose}
          title="Закрыть (Esc)"
          className="absolute right-4 top-4 rounded-full p-2 text-zinc-500 hover:bg-white/5 hover:text-zinc-200"
        >
          <X size={18} />
        </button>
        <div className="mb-5 flex h-11 w-11 items-center justify-center rounded-2xl bg-white/[0.06] text-zinc-100">
          <Icon size={21} />
        </div>
        <div className="text-xs font-medium text-zinc-500">{slide.kicker}</div>
        <h2 className="mt-1.5 text-2xl font-semibold tracking-tight text-zinc-50">{slide.title}</h2>
        <p className="mt-2 text-[15px] text-zinc-400">{slide.lead}</p>
        <div className="mt-5 space-y-3 text-[15px] leading-relaxed text-zinc-300">
          {slide.details.map((paragraph) => (
            <p key={paragraph}>{paragraph}</p>
          ))}
        </div>
        {slide.link && (
          <Link
            to={slide.link.to}
            className="mt-7 inline-flex items-center gap-2 rounded-full bg-indigo-500 px-4 py-2 text-sm font-medium text-snow hover:bg-indigo-400"
          >
            {slide.link.label} <ArrowRight size={15} />
          </Link>
        )}
      </div>
    </div>
  );
}

// ——— Мозаика ————————————————————————————————————————————————————————————————

// Плитки проявляются каскадом, центральная — первой и с лёгким «вдохом» масштаба.
const tileVariants: Variants = {
  initial: { opacity: 0, y: 14, scale: 0.97 },
  animate: { opacity: 1, y: 0, scale: 1, transition: { duration: 0.45, ease: EASE_OUT } },
};
const heroVariants: Variants = {
  initial: { opacity: 0, scale: 0.92 },
  animate: { opacity: 1, scale: 1, transition: { type: "spring", bounce: 0.2, duration: 0.7 } },
};

// Плитка в новом стиле (24.10.2026): поверхность `.surface`, как у блоков на страницах, текст
// слева — имя и дата, под ними одна фраза, ниже мини-иллюстрация. Без цветной заливки и
// цветных значков: на тёмном графите акцент — только синий в самой иллюстрации.
function Tile({ slide, onOpen }: { slide: Slide; onOpen: (slide: Slide) => void }) {
  const Visual = VISUALS[slide.id];
  const Icon = slide.icon;
  return (
    <motion.button
      variants={tileVariants}
      whileHover={{ y: -3 }}
      whileTap={{ scale: 0.98 }}
      onClick={() => onOpen(slide)}
      style={{ "--area": slide.id } as CSSProperties}
      aria-label={`${slide.tile}. Открыть описание`}
      className="bento-tile bento-card surface group relative flex min-h-[200px] flex-col overflow-hidden rounded-[22px] p-5 text-left"
    >
      <span className="flex w-full items-baseline justify-between gap-3">
        <span className="text-[15px] font-semibold leading-snug tracking-tight text-zinc-100">{slide.tile}</span>
        <span className="shrink-0 text-[11px] text-zinc-500">{slide.kicker}</span>
      </span>
      <span className="mt-1 line-clamp-2 text-[12.5px] leading-snug text-zinc-500">{slide.lead}</span>
      <span className="flex w-full flex-1 items-center justify-center pb-1 pt-4">
        {Visual ? (
          <Visual />
        ) : (
          <span className="flex h-14 w-14 items-center justify-center rounded-2xl bg-white/[0.06] text-zinc-200">
            <Icon size={26} />
          </span>
        )}
      </span>
      <span className="absolute bottom-3 right-3 flex h-7 w-7 items-center justify-center rounded-full bg-white/[0.06] text-zinc-400 opacity-0 transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100">
        <Plus size={15} />
      </span>
    </motion.button>
  );
}

export function BentoRecap({
  hero,
  heroSlide,
  slides,
  areas,
}: {
  /** Центральная плитка с градиентом (гайд); без неё мозаика — только из плиток. */
  hero?: { title: string; subtitle: string };
  /** Что открывается по нажатию на центральную плитку; без него она не нажимается. */
  heroSlide?: Slide;
  slides: Slide[];
  /** `grid-template-areas` на широком экране: четыре колонки, область центральной плитки — `hero`. */
  areas: string[];
}) {
  const [openSlide, setOpenSlide] = useState<Slide | null>(null);
  const closeDetails = useCallback(() => setOpenSlide(null), []);

  const heroContent = hero && (
    <>
      {/* Переливающийся градиент, как у центральной плитки итогов WWDC */}
      <span className="bento-hero-gradient absolute inset-0" />
      <span className="absolute -left-10 top-6 h-40 w-40 rounded-full bg-[#bae6fd]/50 blur-3xl" />
      <span className="absolute -bottom-10 right-4 h-44 w-44 rounded-full bg-[#fda4af]/50 blur-3xl" />
      <span className="relative text-center">
        <span className="block text-5xl font-semibold tracking-tight text-snow drop-shadow-sm xl:text-6xl">{hero.title}</span>
        <span className="mt-3 block text-sm font-medium text-snow/80">{hero.subtitle}</span>
      </span>
    </>
  );
  // Две колонки — только до 1024px: Tailwind выводит `sm:`-варианты в конце таблицы стилей,
  // и `sm:grid-cols-2` перебивал четыре колонки `.bento` — колонки мозаики выходили разной ширины.
  const heroClass =
    "bento-tile relative flex min-h-[260px] items-center justify-center overflow-hidden rounded-[28px] sm:max-lg:col-span-2";

  return (
    <>
      <motion.div
        variants={staggerContainer}
        initial="initial"
        animate="animate"
        className="bento grid grid-cols-1 gap-3 sm:max-lg:grid-cols-2"
        style={{ "--bento-areas": areas.map((row) => `"${row}"`).join(" ") } as CSSProperties}
      >
        {hero &&
          (heroSlide ? (
            <motion.button
              variants={heroVariants}
              whileHover={{ y: -3 }}
              whileTap={{ scale: 0.99 }}
              onClick={() => setOpenSlide(heroSlide)}
              aria-label={`${hero.title}. Открыть описание`}
              style={{ "--area": "hero" } as CSSProperties}
              className={heroClass}
            >
              {heroContent}
            </motion.button>
          ) : (
            <motion.div variants={heroVariants} style={{ "--area": "hero" } as CSSProperties} className={heroClass}>
              {heroContent}
            </motion.div>
          ))}
        {slides.map((slide) => (
          <Tile key={slide.id} slide={slide} onOpen={setOpenSlide} />
        ))}
      </motion.div>
      {openSlide && <SlideDetails slide={openSlide} onClose={closeDetails} />}
    </>
  );
}
