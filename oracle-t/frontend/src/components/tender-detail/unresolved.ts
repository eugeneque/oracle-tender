import type { ComplianceEntry, ComplianceMatrix, Requirement } from "../../api/types";

// Очередь вкладки «Требования» (раздел 228). То же правило — на сервере для счётчика
// (`requirement_triage_service.unresolved_count`): меняются вместе.

export type UnresolvedReason = "undetermined" | "unrecognized";

/** Требования очереди: без решения специалиста, «не определено» раньше «не распознано». */
export function unresolvedRequirements(matrix: ComplianceMatrix): { requirement: Requirement; reason: UnresolvedReason }[] {
  const decided = new Set((matrix.triage ?? []).map((item) => item.requirement_id));
  const entries = entriesByRequirement(matrix.entries);
  const result: { requirement: Requirement; reason: UnresolvedReason }[] = [];
  for (const requirement of matrix.requirements) {
    if (requirement.kind !== "product" || decided.has(requirement.id)) continue;
    const cells = entries.get(requirement.id) ?? [];
    const noData = cells.filter((cell) => cell.status === "no_data").length;
    if (cells.length > 0 && noData === cells.length) {
      result.push({ requirement, reason: "undetermined" });
    } else if (!requirement.parameter_no && noData * 2 > cells.length) {
      // Без параметра и без ответа у большинства: модель не поняла, что сверять. Без параметра,
      // но с ответами — не в очереди: таких половина требований, и модель с ними справилась.
      result.push({ requirement, reason: "unrecognized" });
    }
  }
  return result.sort((a, b) => Number(a.reason === "unrecognized") - Number(b.reason === "unrecognized"));
}

export function entriesByRequirement(entries: ComplianceEntry[]): Map<string, ComplianceEntry[]> {
  const map = new Map<string, ComplianceEntry[]>();
  for (const entry of entries) (map.get(entry.requirement_id) ?? map.set(entry.requirement_id, []).get(entry.requirement_id)!).push(entry);
  return map;
}

