import { useState } from "react";
import { ChevronDown, Eye, RefreshCw, Send, Sparkles, Users } from "lucide-react";

import { Button } from "@/components/base/buttons/button";
import { Chip } from "@/components/base/badges/chip";
import { Tip } from "../board/Tip";

import type { PersonRef, TenderInfo } from "../../api/types";
import { formatDateTime, verdictLabel } from "../../utils/format";
import { ROLE_LABELS } from "../../utils/access";
import { AvatarStack, PersonAvatar } from "../board/Avatar";
import { Card } from "../board/Surface";
import { SkeletonBlocks } from "../board/Skeleton";

/**
 * Вкладка «Информация» (15.12.2026, раздел 197): кто и когда работал с закупкой.
 *
 * Сверху — счётчики: просмотры (карточка открыта 20 секунд; повтор того же человека за полчаса
 * не считается), участники, версии разбора, выгрузки в Bitrix24. Ниже — люди с аватарами BoardUI,
 * все версии заключения ИИ с автором (прежние не теряются при «Разобрать заново»), выгрузки в
 * Bitrix24 и лента действий из журнала пользователей.
 */

const KIND_LABELS: Record<string, string> = {
  analysis: "Разбор ИИ",
  ai_review: "Ответ ИИ",
  tenders: "Закупка",
  export: "Выгрузка",
};

function Who({ person, fallback = "Система" }: { person: PersonRef | null; fallback?: string }) {
  if (!person?.user_id) return <span className="text-zinc-500">{fallback}</span>;
  return (
    <span className="inline-flex min-w-0 items-center gap-1.5">
      <PersonAvatar size="xs" person={person} />
      <span className="truncate text-zinc-200">{person.name ?? "Пользователь"}</span>
    </span>
  );
}

function Counter({ icon: Icon, label, value }: { icon: typeof Eye; label: string; value: number }) {
  return (
    <div className="flex items-center gap-3 rounded-2xl border border-white/[0.08] bg-zinc-900/60 px-4 py-3">
      <Icon size={16} className="shrink-0 text-zinc-500" />
      <div className="min-w-0">
        <div className="text-xl font-semibold tabular-nums text-white">{value}</div>
        <div className="truncate text-[11px] text-zinc-500">{label}</div>
      </div>
    </div>
  );
}

function AnalysisRow({ item }: { item: TenderInfo["analyses"][number] }) {
  const [open, setOpen] = useState(false);
  const score = item.overall_score !== null ? Math.round(Number(item.overall_score)) : null;
  return (
    <li className="py-2.5">
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        className="flex w-full items-start gap-3 text-left"
        aria-expanded={open}
      >
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
            <span className="tabular-nums text-zinc-400">{formatDateTime(item.calculated_at)}</span>
            <Who person={item.by} fallback="Запуск без пользователя" />
            {item.is_current && (
              <Chip variant="caption" color="lime">
                Текущая
              </Chip>
            )}
            {item.ai_model && <span className="truncate text-zinc-600">{item.ai_model}</span>}
          </div>
          <div className="mt-1 flex flex-wrap items-baseline gap-x-2 text-sm">
            {score !== null && <span className="font-medium tabular-nums text-zinc-100">AI {score}%</span>}
            {item.fit_label && <span className="text-zinc-300">{item.fit_label}</span>}
            {!item.fit_label && item.verdict && <span className="text-zinc-300">{verdictLabel(item.verdict)}</span>}
          </div>
          {item.headline && (
            <p className={`mt-0.5 text-xs leading-relaxed text-zinc-400 ${open ? "" : "line-clamp-2"}`}>
              {item.headline}
            </p>
          )}
        </div>
        {item.rationale && (
          <ChevronDown
            size={14}
            className={`mt-1 shrink-0 text-zinc-600 transition-transform ${open ? "rotate-180" : ""}`}
          />
        )}
      </button>
      {open && item.rationale && (
        <p className="mt-2 whitespace-pre-line border-l-2 border-white/10 pl-3 text-xs leading-relaxed text-zinc-400">
          {item.rationale}
        </p>
      )}
    </li>
  );
}

export function TenderInfoTab({ info, onRefresh }: { info: TenderInfo | null; onRefresh: () => void }) {
  if (info === null) return <SkeletonBlocks rows={4} blockClassName="h-20" />;

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-2 lg:grid-cols-4">
        <Counter icon={Eye} label="Просмотров" value={info.views.count} />
        <Counter icon={Users} label="Работали с закупкой" value={info.participants.length} />
        <Counter icon={Sparkles} label="Версий разбора ИИ" value={info.analyses.length} />
        <Counter icon={Send} label="Выгрузок в Bitrix24" value={info.bitrix.length} />
      </div>

      <Card
        title="Кто работал с закупкой"
        description="Разбор, ответы на заключение, теги, выгрузки и другие действия"
        actions={
          <Tip label="Обновить">
            <Button variant="secondary" size="small" iconOnly leadingIcon={RefreshCw} aria-label="Обновить" onClick={onRefresh} />
          </Tip>
        }
      >
        {info.participants.length === 0 ? (
          <p className="text-sm text-zinc-500">С закупкой ещё никто не работал.</p>
        ) : (
          <>
            <AvatarStack people={info.participants} size="md" fan="start" className="mb-3" />
            <ul className="divide-y divide-white/[0.06]">
              {info.participants.map((person) => (
                <li key={person.user_id ?? "system"} className="flex items-center gap-3 py-2 text-sm">
                  <Who person={person} />
                  {person.role && (
                    <span className="text-[11px] text-zinc-500">{ROLE_LABELS[person.role] ?? person.role}</span>
                  )}
                  <span className="ml-auto shrink-0 text-xs tabular-nums text-zinc-500">
                    {person.actions} {person.actions === 1 ? "действие" : person.actions < 5 ? "действия" : "действий"} ·{" "}
                    {formatDateTime(person.last_at)}
                  </span>
                </li>
              ))}
            </ul>
          </>
        )}
      </Card>

      <Card title="Версии разбора ИИ" description="Все заключения по закупке — кто и когда запускал разбор">
        {info.analyses.length === 0 ? (
          <p className="text-sm text-zinc-500">Закупку ещё не разбирали.</p>
        ) : (
          <ul className="-my-2.5 divide-y divide-white/[0.06]">
            {info.analyses.map((item) => (
              <AnalysisRow key={item.id} item={item} />
            ))}
          </ul>
        )}
      </Card>

      {info.bitrix.length > 0 && (
        <Card title="Выгрузки в Bitrix24">
          <ul className="divide-y divide-white/[0.06]">
            {info.bitrix.map((item, index) => (
              <li key={index} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2 text-xs">
                <span className="tabular-nums text-zinc-400">{formatDateTime(item.at)}</span>
                <Who person={item.by} />
                {item.accepted ? (
                  <Chip variant="caption" color="lime">
                    {item.deal_id ? `Сделка ${item.deal_id}` : "Принято"}
                  </Chip>
                ) : (
                  <span className="text-red-300" title={item.error ?? undefined}>
                    Отказ портала{item.error ? `: ${item.error}` : ""}
                  </span>
                )}
              </li>
            ))}
          </ul>
        </Card>
      )}

      <Card
        title="Просмотры"
        description="Карточка открыта дольше 20 секунд; повтор того же человека за полчаса не считается"
      >
        {info.views.viewers.length === 0 ? (
          <p className="text-sm text-zinc-500">Пока никто не смотрел.</p>
        ) : (
          <ul className="divide-y divide-white/[0.06]">
            {info.views.viewers.map((viewer) => (
              <li key={viewer.user_id ?? "?"} className="flex items-center gap-3 py-2 text-sm">
                <Who person={viewer} />
                <span className="ml-auto flex shrink-0 items-center gap-1 text-xs tabular-nums text-zinc-500">
                  <Eye size={12} />
                  {viewer.count} · {formatDateTime(viewer.last_viewed_at)}
                </span>
              </li>
            ))}
          </ul>
        )}
      </Card>

      <Card title="Действия" description="Последние 100 — из журнала действий пользователей">
        {info.events.length === 0 ? (
          <p className="text-sm text-zinc-500">Действий пока не было.</p>
        ) : (
          <ul className="divide-y divide-white/[0.06]">
            {info.events.map((event, index) => (
              <li key={index} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2 text-xs">
                <span className="w-28 shrink-0 tabular-nums text-zinc-500">{formatDateTime(event.at)}</span>
                <Who person={event.by} />
                <span className="text-zinc-300">{event.label}</span>
                {KIND_LABELS[event.kind] && (
                  <span className="ml-auto text-[11px] text-zinc-600">{KIND_LABELS[event.kind]}</span>
                )}
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}
