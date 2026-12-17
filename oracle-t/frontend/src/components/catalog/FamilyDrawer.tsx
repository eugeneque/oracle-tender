import { useCallback, useEffect, useState } from "react";

import { ApiError, api } from "../../api/client";
import type { FamilyOverview, FamilyValue, Product } from "../../api/types";
import { Button } from "../board/Button";
import { Chip } from "../board/Chip";
import { Drawer, DrawerBody, DrawerHeader, DrawerSection } from "../board/Drawer";
import { toast } from "../board/Feedback";
import { Skeleton } from "../board/Skeleton";
import { TableFrame, THead, Td, Th, Tr } from "../board/Table";

// Запись каталога «серия + корпус» (замечание Акулова 17.12.2026, раздел 227): «модификации сократить
// до наименования и корпуса, а остальное расписать внутри записи — CE207 R7, и внутри неё возможные
// исполнения». Исполнение по-прежнему отдельная модель (у него своя запись ПП 719 и свои интерфейсы),
// но в каталоге видна одна запись: сверху — общее для всех исполнений, правится сразу у всех; ниже —
// таблица исполнений с тем, чем они отличаются. Строка таблицы открывает карточку исполнения.

export function FamilyDrawer({
  familyKey,
  products,
  isAdmin,
  isOpen,
  onClose,
  onOpenExecution,
}: {
  familyKey: string;
  products: Product[];
  isAdmin: boolean;
  isOpen: boolean;
  onClose: () => void;
  onOpenExecution: (productId: string) => void;
}) {
  const [overview, setOverview] = useState<FamilyOverview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<{ key: string; value: string } | null>(null);
  const [saving, setSaving] = useState(false);
  const ids = products.map((p) => p.id);
  const idsKey = ids.join(",");

  const load = useCallback(async () => {
    setError(null);
    try {
      setOverview(await api.post<FamilyOverview>("/catalog/family", { key: familyKey, product_ids: idsKey.split(",") }));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Не удалось загрузить запись");
    }
  }, [familyKey, idsKey]);

  useEffect(() => {
    setOverview(null);
    void load();
  }, [load]);

  const save = async (row: FamilyValue, value: string) => {
    setSaving(true);
    try {
      const { applied } = await api.put<{ applied: number }>("/catalog/family/characteristics", {
        product_ids: ids,
        group_name: row.group_name,
        field_name: row.field_name,
        value,
      });
      toast(`«${row.field_name}» записано у ${applied} ${plural(applied)}`);
      setEditing(null);
      await load();
    } catch (err) {
      toast(err instanceof ApiError ? err.message : "Не удалось сохранить", "error");
    } finally {
      setSaving(false);
    }
  };

  const active = products.filter((p) => p.status !== "discontinued").length;
  const compliant = overview?.executions.filter((e) => e.pp719?.ok).length ?? products.filter((p) => p.pp719).length;

  const valueRow = (row: FamilyValue, mixed = false) => {
    const key = `${row.group_name}|${row.field_name}`;
    const isEditing = editing?.key === key;
    return (
      <div key={key} className="grid grid-cols-[minmax(0,14rem)_minmax(0,1fr)_auto] items-start gap-3 border-b border-white/[0.05] py-2 last:border-0">
        <div className="text-[13px] text-zinc-400">{row.field_name}</div>
        {isEditing ? (
          <form
            className="flex gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              if (editing.value.trim()) void save(row, editing.value.trim());
            }}
          >
            <input
              autoFocus
              value={editing.value}
              onChange={(e) => setEditing({ key, value: e.target.value })}
              onKeyDown={(e) => e.key === "Escape" && setEditing(null)}
              className="min-w-0 flex-1 rounded-lg border border-white/10 bg-black/20 px-2.5 py-1 text-[13px] text-zinc-100 focus:border-indigo-500/50 focus:outline-none"
            />
            <Button size="sm" variant="primary" type="submit" busy={saving} disabled={!editing.value.trim()}>
              Всем
            </Button>
          </form>
        ) : (
          <div className="min-w-0 break-words text-[13px] text-zinc-200">
            {row.value}
            {(mixed || row.count < products.length) && (
              <span className="ml-1.5 text-[12px] text-zinc-500">
                у {row.count} из {products.length}
              </span>
            )}
          </div>
        )}
        {isAdmin && !isEditing && (
          <button
            onClick={() => setEditing({ key, value: row.value })}
            className="text-[12px] text-indigo-400 hover:text-indigo-300"
            title="Записать значение всем исполнениям записи"
          >
            {mixed ? "задать всем" : "править"}
          </button>
        )}
      </div>
    );
  };

  return (
    <Drawer isOpen={isOpen} onOpenChange={(open) => !open && onClose()} size="xl" label={familyKey}>
      <DrawerHeader
        title={familyKey}
        description={
          overview?.si_codes.length
            ? `Код СИ ${overview.si_codes.join(", ")} · ${products.length} ${pluralExec(products.length)}`
            : `${products.length} ${pluralExec(products.length)}`
        }
        onClose={onClose}
      >
        <Chip color={compliant ? "green" : "neutral"} size="sm">
          ПП 719: {compliant} из {products.length}
        </Chip>
        {active < products.length && (
          <Chip size="sm">
            в выпуске {active} из {products.length}
          </Chip>
        )}
      </DrawerHeader>
      <DrawerBody>
        {error && <div className="mb-4 rounded-lg border border-red-500/20 bg-red-500/10 px-3 py-2 text-xs text-red-400">{error}</div>}
        {!overview && !error ? (
          <Skeleton className="h-40 w-full" />
        ) : overview ? (
          <>
            <DrawerSection title={`Исполнения · ${overview.executions.length}`}>
              <TableFrame>
                <THead>
                  <tr>
                    <Th>Обозначение</Th>
                    <Th>Отличия</Th>
                    <Th>ПП 719 ({new Date().getFullYear()}: от {overview.pp719_min_score})</Th>
                  </tr>
                </THead>
                <tbody>
                  {overview.executions.map((row) => (
                    <Tr key={row.id} interactive onClick={() => onOpenExecution(row.id)}>
                      <Td className="max-w-[22rem]">
                        <div className={`break-words font-mono text-[12px] ${row.status === "discontinued" ? "text-zinc-500" : "text-zinc-200"}`}>
                          {row.designation}
                        </div>
                        {row.status === "discontinued" && <div className="text-[11px] text-zinc-500">снят с производства</div>}
                      </Td>
                      <Td className="text-[12px] text-zinc-400">
                        {row.differences.length === 0 ? (
                          "—"
                        ) : (
                          <ul className="space-y-0.5">
                            {row.differences.map(([field, value]) => (
                              <li key={field}>
                                <span className="text-zinc-500">{field}:</span> <span className="text-zinc-300">{value}</span>
                              </li>
                            ))}
                          </ul>
                        )}
                      </Td>
                      <Td className="whitespace-nowrap text-[12px]">
                        {row.pp719 ? (
                          <Chip size="sm" color={row.pp719.ok ? "green" : "amber"} title={row.pp719.valid_to ? `до ${row.pp719.valid_to}` : undefined}>
                            № {row.pp719.record_number ?? "—"}
                            {row.pp719.score != null && ` · ${row.pp719.score}`}
                          </Chip>
                        ) : (
                          <span className="text-zinc-500">нет записи</span>
                        )}
                      </Td>
                    </Tr>
                  ))}
                </tbody>
              </TableFrame>
            </DrawerSection>

            {overview.differing.length > 0 && (
              <DrawerSection title={`Различается или есть не у всех · ${overview.differing.length}`}>
                <div>{overview.differing.map((row) => valueRow(row, true))}</div>
              </DrawerSection>
            )}
            <DrawerSection title={`Общее для исполнений · ${overview.common.length}`}>
              {overview.common.length === 0 ? (
                <p className="text-[13px] text-zinc-500">Одинаковых значений у исполнений нет.</p>
              ) : (
                groupsOf(overview.common).map(([group, rows]) => (
                  <div key={group} className="mb-3 last:mb-0">
                    <div className="mb-1 text-[11px] uppercase tracking-wide text-zinc-600">{group}</div>
                    {rows.map((row) => valueRow(row))}
                  </div>
                ))
              )}
            </DrawerSection>
          </>
        ) : null}
      </DrawerBody>
    </Drawer>
  );
}

function groupsOf(rows: FamilyValue[]): [string, FamilyValue[]][] {
  const groups = new Map<string, FamilyValue[]>();
  for (const row of rows) (groups.get(row.group_name) ?? groups.set(row.group_name, []).get(row.group_name)!).push(row);
  return [...groups];
}

function pluralExec(n: number): string {
  const mod10 = n % 10;
  const mod100 = n % 100;
  if (mod10 === 1 && mod100 !== 11) return "исполнение";
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return "исполнения";
  return "исполнений";
}

function plural(n: number): string {
  return pluralExec(n);
}
