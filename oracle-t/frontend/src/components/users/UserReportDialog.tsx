import { useEffect, useState } from "react";
import { FileDown } from "lucide-react";

import type { User } from "../../api/types";
import { Button } from "../board/Button";
import { DateRangePicker } from "../board/DatePicker";
import type { DateRangeValue } from "../board/DatePicker";
import { Modal, ModalBody, ModalFooter, ModalHeader } from "../board/Modal";
import { Segmented } from "../board/Segmented";
import { downloadUserReport } from "./userMeta";

type Scope = "all" | "period";

/**
 * Период PDF-отчёта по пользователю (14.12.2026). Раньше отчёт брал 25 последних действий — коллега
 * решила, что выгружается «только этот месяц». Теперь по умолчанию — все действия за всё время, а
 * при нужде — за период (быстрые: этот месяц, прошлый, этот год…). Сетка за год и показатели «за
 * месяц» в отчёте — те же, что на странице пользователя.
 */
export function UserReportDialog({ user, onClose }: { user: User | null; onClose: () => void }) {
  const [scope, setScope] = useState<Scope>("all");
  const [range, setRange] = useState<DateRangeValue>({ start: "", end: "" });
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (user) {
      setScope("all");
      setRange({ start: "", end: "" });
    }
  }, [user]);

  const needsRange = scope === "period" && !range.start;
  const download = async () => {
    if (!user || needsRange) return;
    setBusy(true);
    const ok = await downloadUserReport(user, scope === "period" ? range : null);
    setBusy(false);
    if (ok) onClose();
  };

  return (
    <Modal isOpen={user !== null} onOpenChange={(open) => !open && !busy && onClose()} size="md">
      <ModalHeader
        icon={FileDown}
        title="Отчёт в PDF"
        description={user ? `${user.full_name} — активность, работа с ИИ и все действия за выбранный период` : undefined}
        onClose={busy ? undefined : onClose}
      />
      <ModalBody className="space-y-4 pb-2">
        <Segmented<Scope>
          label="Период отчёта"
          value={scope}
          onChange={setScope}
          items={[
            { id: "all", label: "За всё время" },
            { id: "period", label: "За период" },
          ]}
        />
        {scope === "period" ? (
          <DateRangePicker label="Период отчёта" placeholder="Выберите даты" value={range} onChange={setRange} />
        ) : (
          <p className="text-[13px] text-zinc-500">В отчёт войдут все сохранённые действия пользователя — журнал хранится чуть больше года.</p>
        )}
      </ModalBody>
      <ModalFooter>
        <Button variant="ghost" onClick={onClose} disabled={busy}>
          Отмена
        </Button>
        <Button variant="primary" icon={FileDown} busy={busy} disabled={needsRange} onClick={() => void download()}>
          Скачать PDF
        </Button>
      </ModalFooter>
    </Modal>
  );
}
