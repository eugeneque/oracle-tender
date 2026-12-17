import { useEffect, useMemo, useState } from "react";

import { api, ApiError } from "../../api/client";
import type {
  ComplianceEntry,
  ComplianceMatrix,
  MeterParameterRef,
  Requirement,
  RequirementKind,
  RequirementTriage,
  TriageDecision,
} from "../../api/types";
import { Button } from "../board/Button";
import { Chip } from "../board/Chip";
import { toast } from "../board/Feedback";
import { Select } from "../board/Field";
import { formatDateTime } from "../../utils/format";
import { ParameterChip, PositionChip } from "./TenderRequirementsTab";
import { entriesByRequirement, unresolvedRequirements, type UnresolvedReason } from "./unresolved";

/**
 * Вкладка «Требования» — очередь того, что разбор не распознал или не определил (созвон
 * 17.12.2026, раздел 228). Полный перечень требований остаётся в «Ещё → Все требования».
 *
 * «Не определено» — требование к прибору, по которому у всех производителей «нет данных»: оно
 * ничего не решает в сравнении. «Не распознано» — требование не отнесено ни к одному параметру
 * «Параметров для ПУ»: модель отвечала без подсказки, какие поля карточки смотреть. Решение
 * специалиста записывается и применяется к похожим требованиям других закупок.
 */

const NOT_PRODUCT: { kind: RequirementKind; label: string }[] = [
  { kind: "supply", label: "Поставка" },
  { kind: "service", label: "Работы и услуги" },
  { kind: "participant", label: "Участник" },
];

const DECISION_LABELS: Record<TriageDecision, string> = {
  parameter: "отнесено к параметру",
  meets_all: "соответствуют все",
  not_product: "не о приборе",
};

let parametersCache: MeterParameterRef[] | null = null;

export function TenderUnresolvedTab({
  tenderId,
  matrix,
  onMatrixChange,
  readOnly,
  onShowAll,
}: {
  tenderId: string;
  matrix: ComplianceMatrix;
  onMatrixChange: (matrix: ComplianceMatrix) => void;
  readOnly: boolean;
  onShowAll: () => void;
}) {
  const [parameters, setParameters] = useState<MeterParameterRef[]>(parametersCache ?? []);
  useEffect(() => {
    if (parametersCache) return;
    void api.get<MeterParameterRef[]>("/catalog/meter-parameters").then((list) => {
      parametersCache = list;
      setParameters(list);
    });
  }, []);

  const queue = useMemo(() => unresolvedRequirements(matrix), [matrix]);
  const entries = useMemo(() => entriesByRequirement(matrix.entries), [matrix.entries]);
  const decided = useMemo(() => {
    const byId = new Map(matrix.requirements.map((item) => [item.id, item]));
    return (matrix.triage ?? []).map((item) => ({ triage: item, requirement: byId.get(item.requirement_id ?? "") ?? null }));
  }, [matrix]);
  const undetermined = queue.filter((item) => item.reason === "undetermined").length;

  if (matrix.requirements.length === 0) {
    return <p className="py-6 text-sm text-zinc-500">Требований к прибору нет — сверять нечего.</p>;
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="max-w-3xl text-[13px] leading-relaxed text-zinc-400">
          {queue.length === 0
            ? "Все требования к прибору распознаны и определены."
            : `Не определено ${undetermined}: у всех производителей «нет данных». Не распознано ${queue.length - undetermined}: требование не отнесено к параметру «Параметров для ПУ». Решение учитывается в этой закупке и в похожих требованиях других.`}
        </p>
        <button onClick={onShowAll} className="text-[12px] text-indigo-400 hover:text-indigo-300">
          Все требования →
        </button>
      </div>

      {queue.map(({ requirement, reason }) => (
        <UnresolvedRow
          key={requirement.id}
          tenderId={tenderId}
          requirement={requirement}
          reason={reason}
          cells={entries.get(requirement.id) ?? []}
          parameters={parameters}
          readOnly={readOnly}
          onMatrixChange={onMatrixChange}
        />
      ))}

      {decided.length > 0 && (
        <section className="pt-2">
          <h3 className="mb-2 text-xs font-medium text-zinc-500">Решено специалистом · {decided.length}</h3>
          <div className="divide-y divide-white/[0.05] rounded-xl border border-white/[0.08]">
            {decided.map(({ triage, requirement }) => (
              <DecidedRow key={triage.id} triage={triage} requirement={requirement} parameters={parameters} />
            ))}
          </div>
        </section>
      )}
    </div>
  );
}

function UnresolvedRow({
  tenderId,
  requirement,
  reason,
  cells,
  parameters,
  readOnly,
  onMatrixChange,
}: {
  tenderId: string;
  requirement: Requirement;
  reason: UnresolvedReason;
  cells: ComplianceEntry[];
  parameters: MeterParameterRef[];
  readOnly: boolean;
  onMatrixChange: (matrix: ComplianceMatrix) => void;
}) {
  const [mode, setMode] = useState<"meets_all" | "not_product" | null>(null);
  const [kind, setKind] = useState<RequirementKind>("supply");
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);

  const send = async (decision: TriageDecision, extra: { parameter_no?: number; kind?: RequirementKind }) => {
    setBusy(true);
    try {
      const matrix = await api.post<ComplianceMatrix>(`/tenders/${tenderId}/requirements/${requirement.id}/triage`, {
        decision,
        comment: comment.trim() || null,
        ...extra,
      });
      onMatrixChange(matrix);
      toast(
        decision === "parameter"
          ? "Параметр записан — модель учтёт его при следующем расчёте матрицы"
          : decision === "meets_all"
            ? "Записано «соответствует» всем производителям"
            : "Требование убрано из сравнения приборов",
      );
    } catch (err) {
      toast(err instanceof ApiError ? err.message : "Не удалось сохранить решение", "error");
    } finally {
      setBusy(false);
    }
  };

  const counts = cells.reduce<Record<string, number>>((acc, cell) => ({ ...acc, [cell.status]: (acc[cell.status] ?? 0) + 1 }), {});

  return (
    <div className="rounded-xl border border-white/[0.08] p-3.5">
      <div className="flex flex-wrap items-center gap-1.5">
        <Chip size="sm" color={reason === "undetermined" ? "amber" : "neutral"}>
          {reason === "undetermined" ? "не определено" : "не распознано"}
        </Chip>
        <ParameterChip requirement={requirement} />
        <PositionChip requirement={requirement} />
        {requirement.criticality === "critical" && (
          <Chip size="sm" color="red">
            критичное
          </Chip>
        )}
        <span className="text-[11px] text-zinc-500">
          {reason === "undetermined"
            ? `нет данных у всех ${cells.length} производителей`
            : [
                counts.meets && `соответствует ${counts.meets}`,
                counts.partial && `частично ${counts.partial}`,
                counts.not_meets && `не соответствует ${counts.not_meets}`,
                counts.no_data && `нет данных ${counts.no_data}`,
              ]
                .filter(Boolean)
                .join(" · ")}
        </span>
      </div>
      <p className="mt-2 text-[13px] leading-relaxed text-zinc-200">{requirement.text}</p>
      {requirement.normalized_text && requirement.normalized_text !== requirement.text && (
        <p className="mt-0.5 text-[12px] text-zinc-500">{requirement.normalized_text}</p>
      )}

      {!readOnly && (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <div className="w-72">
            <Select<string>
              size="sm"
              ariaLabel="Отнести к параметру"
              placeholder={requirement.parameter_no ? `П${requirement.parameter_no} — другой параметр…` : "Отнести к параметру…"}
              value={null}
              isDisabled={busy || parameters.length === 0}
              onChange={(value) => void send("parameter", { parameter_no: Number(value) })}
              options={parameters.map((item) => ({ id: String(item.no), label: `${item.no}. ${item.name}`, text: item.name }))}
            />
          </div>
          <Button size="sm" variant={mode === "meets_all" ? "primary" : "secondary"} onClick={() => setMode(mode === "meets_all" ? null : "meets_all")}>
            Соответствуют все
          </Button>
          <Button size="sm" variant={mode === "not_product" ? "primary" : "secondary"} onClick={() => setMode(mode === "not_product" ? null : "not_product")}>
            Не о приборе
          </Button>
        </div>
      )}

      {mode && (
        <div className="mt-3 space-y-2 rounded-lg bg-white/[0.02] p-3">
          {mode === "not_product" && (
            <div className="flex flex-wrap gap-1.5">
              {NOT_PRODUCT.map((item) => (
                <button
                  key={item.kind}
                  onClick={() => setKind(item.kind)}
                  className={`rounded-md border px-2 py-1 text-[12px] ${
                    kind === item.kind ? "border-indigo-500/40 bg-indigo-500/10 text-indigo-200" : "border-white/10 text-zinc-400 hover:text-zinc-200"
                  }`}
                >
                  {item.label}
                </button>
              ))}
            </div>
          )}
          <textarea
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            rows={2}
            placeholder={
              mode === "meets_all"
                ? "Почему отвечает любой прибор — этот текст увидит модель в похожих закупках"
                : "Комментарий (необязательно)"
            }
            className="w-full resize-y rounded-lg border border-white/10 bg-black/20 px-2.5 py-1.5 text-[13px] text-zinc-100 placeholder:text-zinc-600 focus:border-indigo-500/50 focus:outline-none"
          />
          <div className="flex gap-2">
            <Button
              size="sm"
              variant="primary"
              busy={busy}
              disabled={mode === "meets_all" && comment.trim().length < 5}
              onClick={() => void send(mode, mode === "not_product" ? { kind } : {})}
            >
              {mode === "meets_all" ? "Записать всем «соответствует»" : "Убрать из сравнения"}
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setMode(null)}>
              Отмена
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}

function DecidedRow({
  triage,
  requirement,
  parameters,
}: {
  triage: RequirementTriage;
  requirement: Requirement | null;
  parameters: MeterParameterRef[];
}) {
  const parameter = parameters.find((item) => item.no === triage.parameter_no);
  const detail =
    triage.decision === "parameter"
      ? `П${triage.parameter_no}${parameter ? ` · ${parameter.name}` : ""}`
      : triage.decision === "not_product"
        ? NOT_PRODUCT.find((item) => item.kind === triage.kind)?.label ?? ""
        : "";
  return (
    <div className="px-3.5 py-2.5">
      <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-zinc-500">
        <Chip size="sm" color="green">
          {DECISION_LABELS[triage.decision]}
        </Chip>
        {detail && <span className="text-zinc-400">{detail}</span>}
        <span>
          · {triage.user_name ?? "—"}, {formatDateTime(triage.created_at)}
        </span>
      </div>
      <p className="mt-1 text-[13px] text-zinc-300">{requirement?.text ?? triage.requirement_text}</p>
      {triage.comment && <p className="mt-0.5 text-[12px] text-zinc-500">{triage.comment}</p>}
    </div>
  );
}
