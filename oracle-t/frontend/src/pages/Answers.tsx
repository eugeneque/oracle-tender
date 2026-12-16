import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  Check,
  Clock,
  ExternalLink,
  Lock,
  MessagesSquare,
  PenLine,
  Sparkles,
  ThumbsDown,
  ThumbsUp,
  X,
} from "lucide-react";
import { Link, useSearchParams } from "react-router-dom";

import { Chip } from "@/components/base/badges/chip";
import { LinkButton } from "@/components/base/buttons/link-button";
import { Button } from "@/components/base/buttons/button";
import { Textarea } from "@/components/base/textarea/textarea";

import { ApiError, api } from "../api/client";
import type {
  AiFeedbackCreated,
  AnswersView,
  BackgroundJob,
  ConclusionSnapshot,
  ManagerAnswer,
  ManagerAnswerPage,
} from "../api/types";
import { AppShell } from "../components/AppShell";
import { ReviewVerdict } from "../components/answers/ReviewLock";
import { PersonAvatar } from "../components/board/Avatar";
import { Breadcrumbs } from "../components/board/Breadcrumbs";
import { BusyIcon } from "../components/board/BusyIcon";
import { Tip } from "../components/board/Tip";
import { Checkbox } from "../components/board/Field";
import { toast } from "../components/board/Feedback";
import { Segmented } from "../components/board/Segmented";
import { SkeletonBlocks } from "../components/board/Skeleton";
import { EmptyState } from "../components/board/Surface";
import { PageHeaderPortal } from "../components/nav/PageHeaderSlot";
import { useAuth } from "../context/useAuth";
import { isTenderAdmin } from "../utils/access";
import { ANSWERS_CHANGED } from "../hooks/useAwaitingAnswers";
import { daysLeft, formatDateTime, formatPrice, verdictLabel } from "../utils/format";

/**
 * «Тендеры → Ответы» (15.12.2026, раздел 197 ARCHITECTURE.md).
 *
 * Ответ менеджера на заключение ИИ модели сразу не передаётся: его проверяет администратор. Блок —
 * сверху закупка, ниже заключение модели (то, на которое отвечал менеджер; если закупку разобрали
 * заново — пометка и нынешнее), ещё ниже тредом ответ менеджера: согласен или нет и почему.
 * Под ним — решение администратора: принять (как есть или с правкой — тогда несогласие уходит на
 * пересмотр и может стать прецедентом), отклонить с причиной, разобрать закупку заново или ответить
 * самому (ответ менеджера будет «заменён»). Менеджер видит здесь свои ответы и решения по ним.
 */

const PAGE = 20;
const JOB_POLL_MS = 3_000;

const VIEWS: { id: AnswersView; label: string }[] = [
  { id: "awaiting", label: "На проверке" },
  { id: "accepted", label: "Принятые" },
  { id: "rejected", label: "Отклонённые" },
  { id: "all", label: "Все" },
];

function errorText(err: unknown, fallback: string): string {
  return err instanceof ApiError ? err.message : fallback;
}

function Conclusion({ value, title }: { value: ConclusionSnapshot; title: string }) {
  const score = value.overall_score !== null ? Math.round(value.overall_score) : null;
  const products = value.our_products.map((item) => item.model).filter(Boolean);
  const competitors = value.competitors
    .map((item) => [item.manufacturer, item.model].filter(Boolean).join(" "))
    .filter(Boolean);
  return (
    <div>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] uppercase tracking-wide text-zinc-500">
        <Sparkles size={12} className="text-indigo-300" />
        {title}
        {value.calculated_at && (
          <span className="normal-case tracking-normal text-zinc-600">· {formatDateTime(value.calculated_at)}</span>
        )}
      </div>
      <div className="mt-1.5 flex flex-wrap items-baseline gap-x-2 text-sm">
        {score !== null && <span className="font-semibold tabular-nums text-white">AI {score}%</span>}
        {value.fit_label && <span className="text-zinc-200">{value.fit_label}</span>}
        {!value.fit_label && value.verdict && <span className="text-zinc-200">{verdictLabel(value.verdict)}</span>}
      </div>
      {value.headline && <p className="mt-1 text-sm leading-relaxed text-zinc-300">{value.headline}</p>}
      {value.rationale && (
        <p className="mt-1 line-clamp-3 text-xs leading-relaxed text-zinc-500" title={value.rationale}>
          {value.rationale}
        </p>
      )}
      {(products.length > 0 || competitors.length > 0) && (
        <div className="mt-2 space-y-0.5 text-[11px] text-zinc-500">
          {products.length > 0 && <div>Наши приборы: {products.join(", ")}</div>}
          {competitors.length > 0 && <div>Конкуренты: {competitors.slice(0, 4).join(", ")}</div>}
        </div>
      )}
    </div>
  );
}

function TenderHead({ answer }: { answer: ManagerAnswer }) {
  const tender = answer.tender;
  if (!tender) return <div className="text-sm text-zinc-500">Закупка удалена</div>;
  const price = tender.price && Number(tender.price) > 0 ? formatPrice(tender.price, tender.currency ?? "RUB") : null;
  const left = daysLeft(tender.application_end);
  return (
    <div>
      <div className="flex flex-wrap items-center gap-x-2 text-xs text-zinc-500">
        {tender.source_name && <span className="font-medium text-zinc-400">{tender.source_name}</span>}
        {tender.number && <span className="tabular-nums">№ {tender.number}</span>}
        {tender.finished && (
          <Chip variant="caption" color="yellow">
            Завершена
          </Chip>
        )}
      </div>
      <Link
        to={`/tenders/${tender.id}`}
        target="_blank"
        rel="noopener noreferrer"
        className="mt-1 inline-flex items-start gap-1.5 text-[15px] font-semibold leading-snug text-white hover:text-indigo-300"
        title="Открыть закупку в новой вкладке"
      >
        {tender.title}
        <ExternalLink size={13} className="mt-1 shrink-0 text-zinc-500" />
      </Link>
      <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-zinc-500">
        {tender.customer_name && <span className="truncate">{tender.customer_name}</span>}
        {price && <span className="tabular-nums text-zinc-300">{price}</span>}
        {left !== null && (
          <span className={`inline-flex items-center gap-1 ${left >= 0 && left <= 5 ? "text-red-400" : ""}`}>
            <Clock size={11} />
            {left >= 0 ? `${left} дн.` : "срок истёк"}
          </span>
        )}
      </div>
    </div>
  );
}

type Mode = "idle" | "edit" | "reject" | "own";

function AnswerCard({
  answer,
  isAdmin,
  focused,
  onChanged,
}: {
  answer: ManagerAnswer;
  isAdmin: boolean;
  focused: boolean;
  onChanged: () => Promise<void>;
}) {
  const ref = useRef<HTMLElement>(null);
  const [mode, setMode] = useState<Mode>("idle");
  const [text, setText] = useState(answer.text ?? "");
  const [note, setNote] = useState("");
  const [ownKind, setOwnKind] = useState<"agree" | "disagree">("disagree");
  const [share, setShare] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showCurrent, setShowCurrent] = useState(false);
  // Разбор закупки, идущий сейчас (запущенный здесь или кем-то ещё): кнопка не ставит второй.
  const [job, setJob] = useState<BackgroundJob | null>(null);

  const awaiting = answer.status === "awaiting_review";
  const disagree = answer.kind === "disagree";
  const tenderId = answer.tender?.id ?? null;

  useEffect(() => {
    if (focused) ref.current?.scrollIntoView({ behavior: "smooth", block: "center" });
  }, [focused]);

  // Идёт ли разбор этой закупки — спрашиваем при показе и опрашиваем, пока идёт.
  useEffect(() => {
    if (!tenderId || !awaiting || !isAdmin) return;
    let cancelled = false;
    let timer: number | undefined;
    const check = async () => {
      try {
        const active = await api.get<BackgroundJob[]>(`/jobs?tender_id=${tenderId}&active_only=true&limit=1`);
        if (cancelled) return;
        const running = active[0] ?? null;
        setJob((previous) => {
          if (previous && !running) void onChanged(); // разбор закончился — новое заключение
          return running;
        });
        if (running) timer = window.setTimeout(() => void check(), JOB_POLL_MS);
      } catch {
        // состояние разбора — подсказка, не мешаем работе
      }
    };
    void check();
    return () => {
      cancelled = true;
      if (timer) window.clearTimeout(timer);
    };
    // `job?.id`: новый запуск — новый цикл опроса.
  }, [tenderId, awaiting, isAdmin, job?.id, onChanged]);

  const act = async (key: string, request: () => Promise<unknown>, done: string) => {
    setBusy(key);
    setError(null);
    try {
      await request();
      toast(done);
      setMode("idle");
      window.dispatchEvent(new Event(ANSWERS_CHANGED));
      await onChanged();
    } catch (err) {
      setError(errorText(err, "Не удалось сохранить решение"));
      // 409 — уже решил кто-то другой: показать его решение.
      if (err instanceof ApiError && err.status === 409) await onChanged();
    } finally {
      setBusy(null);
    }
  };

  const accept = (edited: boolean) =>
    act(
      edited ? "edit" : "accept",
      () =>
        api.post<AiFeedbackCreated>(`/ai-feedback/${answer.id}/accept`, {
          text: edited ? text : null,
          share_as_precedent: share,
        }),
      disagree ? "Ответ принят — ИИ пересматривает заключение" : "Согласие принято",
    );
  const reject = () =>
    act(
      "reject",
      () => api.post(`/ai-feedback/${answer.id}/reject`, { note }),
      "Ответ отклонён — модели он не передан",
    );
  const replace = () =>
    act(
      "own",
      () =>
        api.post<AiFeedbackCreated>(`/ai-feedback/${answer.id}/replace`, {
          kind: ownKind,
          text: ownKind === "disagree" ? text : text || null,
          share_as_precedent: share,
        }),
      "Ваш ответ сохранён, ответ менеджера заменён",
    );
  const reanalyze = async () => {
    if (!tenderId) return;
    setBusy("rerun");
    setError(null);
    try {
      setJob(await api.post<BackgroundJob>(`/tenders/${tenderId}/ai-score`));
    } catch (err) {
      setError(errorText(err, "Не удалось запустить разбор"));
    } finally {
      setBusy(null);
    }
  };

  const author = {
    user_id: answer.user_id,
    name: answer.user_name,
    has_avatar: Boolean(answer.user_has_avatar),
  };
  const textArea = (value: string, onChange: (value: string) => void, placeholder: string) => (
    <Textarea
      aria-label={placeholder}
      value={value}
      onChange={onChange}
      rows={3}
      autoResize
      maxRows={12}
      autoFocus
      placeholder={placeholder}
    />
  );
  const shareBox = (
    <Checkbox isSelected={share} onChange={setShare} size="sm">
      <span className="text-xs text-zinc-400">Учитывать в похожих закупках (прецедент)</span>
    </Checkbox>
  );

  return (
    <article
      ref={ref}
      className={`rounded-2xl border bg-zinc-900/60 p-5 transition-shadow ${
        focused ? "border-indigo-400/60 shadow-[0_0_0_3px_rgba(99,102,241,0.15)]" : "border-white/[0.08]"
      }`}
    >
      {/* Широкий экран — две колонки: слева закупка и заключение, справа ответ и решение (раздел 207). */}
      <div className="grid gap-x-6 gap-y-3 xl:grid-cols-2">
        <div className="min-w-0">
          <TenderHead answer={answer} />

          <div className="mt-4 rounded-xl bg-white/[0.03] p-3.5">
            {answer.before ? (
              <Conclusion value={answer.before} title="Заключение модели" />
            ) : (
              <p className="text-sm text-zinc-500">Заключение не сохранилось</p>
            )}
            {answer.conclusion_changed && answer.current && (
              <div className="mt-3 border-t border-white/[0.06] pt-3">
                <LinkButton
                  variant="secondary"
                  size="small"
                  leadingIcon={AlertTriangle}
                  aria-expanded={showCurrent}
                  onClick={() => setShowCurrent((value) => !value)}
                  className="text-amber-300 active:text-amber-200"
                >
                  Закупку разобрали заново после ответа — {showCurrent ? "скрыть" : "показать"} нынешнее заключение
                </LinkButton>
                {showCurrent && (
                  <div className="mt-2">
                    <Conclusion value={answer.current} title="Сейчас" />
                  </div>
                )}
              </div>
            )}
          </div>
        </div>

        {/* Тред: ответ менеджера под заключением (на широком экране — рядом). */}
        <div className="ml-3 min-w-0 border-l-2 border-white/[0.08] pl-4 xl:ml-0 xl:self-start">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <PersonAvatar person={author} size="sm" />
            <span className="font-medium text-zinc-200">{answer.user_name ?? "Менеджер"}</span>
            <span className="text-zinc-600">{formatDateTime(answer.created_at)}</span>
            <Chip variant="caption" color={disagree ? "rose" : "lime"} className="gap-1">
              {disagree ? <ThumbsDown size={12} aria-hidden /> : <ThumbsUp size={12} aria-hidden />}
              {disagree ? "Не согласен" : "Согласен"}
            </Chip>
            {awaiting && (
              <Chip variant="caption" color="yellow" className="gap-1">
                <Lock size={12} aria-hidden />
                На валидации
              </Chip>
            )}
          </div>
          {answer.text ? (
            <p className="mt-1.5 whitespace-pre-line text-sm leading-relaxed text-zinc-200">{answer.text}</p>
          ) : (
            <p className="mt-1.5 text-sm text-zinc-500">Без комментария</p>
          )}
          <ReviewVerdict item={answer} />

          {isAdmin && awaiting && (
            <div className="mt-4 space-y-3">
              {job && (
                <div className="flex items-center gap-2 rounded-lg border border-indigo-500/20 bg-indigo-500/[0.06] px-3 py-2 text-xs text-indigo-300">
                  <Sparkles size={13} className="animate-pulse" />
                  Закупка разбирается
                  {job.created_by_name ? ` (запустил(а) ${job.created_by_name})` : ""} — новое заключение появится здесь
                  само.
                </div>
              )}

              {mode === "idle" && (
                <div className="flex flex-wrap items-center gap-2">
                  <Tip
                    label={
                      disagree
                        ? "Согласиться с менеджером: замечание уйдёт модели на пересмотр"
                        : "Согласиться с менеджером: согласие будет записано"
                    }
                  >
                    <Button
                      size="small"
                      variant="primary"
                      leadingIcon={busy === "accept" ? BusyIcon : Check}
                      disabled={busy !== null}
                      onClick={() => void accept(false)}
                    >
                      Принять
                    </Button>
                  </Tip>
                  <Tip label="Не согласиться с менеджером — ответ модели не передаётся">
                    <Button
                      variant="secondary"
                      size="small"
                      leadingIcon={X}
                      disabled={busy !== null}
                      onClick={() => {
                        setNote("");
                        setMode("reject");
                      }}
                    >
                      Отклонить
                    </Button>
                  </Tip>
                  <Button
                    size="small"
                    variant="secondary"
                    leadingIcon={PenLine}
                    disabled={busy !== null}
                    onClick={() => {
                      setText(answer.text ?? "");
                      setMode("edit");
                    }}
                  >
                    Править
                  </Button>
                  <Button
                    size="small"
                    variant="secondary"
                    leadingIcon={MessagesSquare}
                    disabled={busy !== null}
                    onClick={() => {
                      setText("");
                      setOwnKind("disagree");
                      setMode("own");
                    }}
                  >
                    Свой ответ
                  </Button>
                  <Tip
                    label={
                      answer.tender?.finished
                        ? "Закупка завершена — повторно не разбирается"
                        : "Разобрать закупку заново; прежнее заключение сохранится во вкладке «Информация»"
                    }
                  >
                    <Button
                      size="small"
                      variant="secondary"
                      leadingIcon={busy === "rerun" ? BusyIcon : Sparkles}
                      disabled={busy !== null || job !== null || Boolean(answer.tender?.finished)}
                      onClick={() => void reanalyze()}
                    >
                      Разобрать заново
                    </Button>
                  </Tip>
                </div>
              )}

              {mode === "edit" && (
                <div className="space-y-2">
                  <p className="text-xs text-zinc-400">
                    Поправьте текст — модели уйдёт ваш вариант, исходный ответ менеджера сохранится в архиве.
                  </p>
                  {textArea(text, setText, "Текст замечания")}
                  {disagree && shareBox}
                  <div className="flex gap-2">
                    <Button
                      size="small"
                      variant="primary"
                      leadingIcon={busy === "edit" ? BusyIcon : Check}
                      disabled={busy !== null || (disagree && text.trim().length < 5)}
                      onClick={() => void accept(true)}
                    >
                      Принять с правкой
                    </Button>
                    <Button size="small" variant="secondary" onClick={() => setMode("idle")}>
                      Отмена
                    </Button>
                  </div>
                </div>
              )}

              {mode === "reject" && (
                <div className="space-y-2">
                  <p className="text-xs text-zinc-400">
                    Почему не согласны? Менеджер увидит причину в уведомлении. Модели ответ не передаётся.
                  </p>
                  {textArea(note, setNote, "Например: запись в ПП 719 истекла в ноябре")}
                  <div className="flex gap-2">
                    <Button
                      size="small"
                      variant="danger"
                      leadingIcon={busy === "reject" ? BusyIcon : X}
                      disabled={busy !== null}
                      onClick={() => void reject()}
                    >
                      Отклонить ответ
                    </Button>
                    <Button size="small" variant="secondary" onClick={() => setMode("idle")}>
                      Отмена
                    </Button>
                  </div>
                </div>
              )}

              {mode === "own" && (
                <div className="space-y-2">
                  <Segmented<"agree" | "disagree">
                    label="Ваш ответ"
                    size="sm"
                    value={ownKind}
                    onChange={setOwnKind}
                    items={[
                      { id: "disagree", label: "Не согласен" },
                      { id: "agree", label: "Согласен" },
                    ]}
                  />
                  {textArea(
                    text,
                    setText,
                    ownKind === "disagree"
                      ? "С чем вы не согласны — модель пересмотрит заключение"
                      : "Комментарий (необязательно)",
                  )}
                  {ownKind === "disagree" && shareBox}
                  <div className="flex gap-2">
                    <Button
                      size="small"
                      variant="primary"
                      leadingIcon={busy === "own" ? BusyIcon : Check}
                      disabled={busy !== null || (ownKind === "disagree" && text.trim().length < 5)}
                      onClick={() => void replace()}
                    >
                      Ответить вместо менеджера
                    </Button>
                    <Button size="small" variant="secondary" onClick={() => setMode("idle")}>
                      Отмена
                    </Button>
                  </div>
                </div>
              )}
              {error && <p className="text-xs text-red-300">{error}</p>}
            </div>
          )}
        </div>
      </div>
    </article>
  );
}

export function AnswersPage() {
  const { user } = useAuth();
  // Проверяют ответы менеджеров администратор и тендерный специалист (раздел 203).
  const isAdmin = isTenderAdmin(user);
  const [params, setParams] = useSearchParams();
  const view = (VIEWS.find((item) => item.id === params.get("view"))?.id ?? "awaiting") as AnswersView;
  const focus = params.get("focus");
  const [page, setPage] = useState<ManagerAnswerPage | null>(null);
  const [limit, setLimit] = useState(PAGE);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setPage(await api.get<ManagerAnswerPage>(`/ai-feedback/answers?view=${view}&limit=${limit}`));
      setError(null);
    } catch (err) {
      setError(errorText(err, "Не удалось загрузить ответы"));
    }
  }, [view, limit]);

  useEffect(() => {
    void load();
  }, [load]);

  // Ответ, отправленный в карточке закупки, пока страница открыта, — тоже сюда.
  useEffect(() => {
    window.addEventListener(ANSWERS_CHANGED, load);
    return () => window.removeEventListener(ANSWERS_CHANGED, load);
  }, [load]);

  const setView = (next: AnswersView) => {
    setPage(null);
    setLimit(PAGE);
    setParams(next === "awaiting" ? {} : { view: next });
  };

  return (
    <AppShell>
      <div className="h-full overflow-auto px-6 pb-10 pt-4">
        <PageHeaderPortal>
          <div className="flex min-w-0 flex-1 items-center gap-3">
            <Breadcrumbs
              items={[
                { id: "tenders", label: "Тендеры", href: "/tenders" },
                { id: "answers", label: "Ответы", icon: MessagesSquare },
              ]}
              size="lg"
              className="shrink-0"
            />
            <span className="hidden text-sm text-zinc-500 md:inline">
              {isAdmin
                ? "Ответы менеджеров на заключение ИИ — модели они уходят только после вашей проверки"
                : "Ваши ответы на заключение ИИ и решения проверяющего по ним"}
            </span>
          </div>
        </PageHeaderPortal>

        <div>
          <Segmented
            label="Какие ответы показать"
            value={view}
            onChange={setView}
            items={VIEWS.map((item) => ({
              ...item,
              count: page?.counts[item.id] ?? null,
            }))}
            className="mb-4"
          />

          {error && <p className="mb-3 text-sm text-red-300">{error}</p>}

          {page === null ? (
            <SkeletonBlocks rows={3} blockClassName="h-56" />
          ) : page.items.length === 0 ? (
            <EmptyState
              icon={MessagesSquare}
              title={view === "awaiting" ? "Ответов на проверке нет" : "Здесь пока пусто"}
              description={
                isAdmin
                  ? "Когда менеджер ответит на заключение ИИ, ответ появится здесь — модели он не уйдёт, пока вы его не примете."
                  : "Ответьте на заключение ИИ в карточке закупки — ответ уйдёт сюда на проверку администратору или тендерному специалисту."
              }
            />
          ) : (
            <div className="space-y-4">
              {page.items.map((answer) => (
                <AnswerCard
                  key={answer.id}
                  answer={answer}
                  isAdmin={isAdmin}
                  focused={answer.id === focus}
                  onChanged={load}
                />
              ))}
              {page.total > page.items.length && (
                <div className="flex justify-center">
                  <Button variant="secondary" size="small" onClick={() => setLimit((value) => value + PAGE)}>
                    Показать ещё ({page.total - page.items.length})
                  </Button>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </AppShell>
  );
}
