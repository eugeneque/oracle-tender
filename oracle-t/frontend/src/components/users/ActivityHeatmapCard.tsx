import { useEffect, useState } from "react";

import { api } from "../../api/client";
import type { ActivityHeatmap } from "../../api/types";
import { Select } from "../board/Field";
import { HeatmapCard } from "../board/HeatmapCard";
import { plural } from "../../utils/format";
import { percentDelta } from "./activityFormat";

/** Когда пользуются системой: действия всех по дням недели и часам (раздел 181). */

const ROWS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];
const ROW_FULL = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"];
const COLUMNS = Array.from({ length: 24 }, (_, hour) => (hour % 3 === 0 ? String(hour) : ""));
const PERIODS = [
  { id: "7", label: "7 дней" },
  { id: "30", label: "30 дней" },
  { id: "90", label: "90 дней" },
];

export function ActivityHeatmapCard() {
  const [days, setDays] = useState("30");
  const [data, setData] = useState<ActivityHeatmap | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let alive = true;
    api
      .get<ActivityHeatmap>(`/users/activity/heatmap?days=${days}`)
      .then((result) => {
        if (alive) setData(result);
      })
      .catch(() => {
        if (alive) setFailed(true);
      });
    return () => {
      alive = false;
    };
  }, [days]);

  const cells = data?.cells ?? ROWS.map(() => Array(24).fill(0));
  return (
    <HeatmapCard
      title="Действий в системе"
      loading={data === null && !failed}
      total={data?.total ?? 0}
      delta={data ? percentDelta(data.total, data.previous_total, `к прошлым ${days} дн.`) : null}
      rows={ROWS}
      columns={COLUMNS}
      cells={cells}
      cellLabel={(row, hour) => `${ROW_FULL[row]}, ${String(hour).padStart(2, "0")}:00–${String(hour + 1).padStart(2, "0")}:00`}
      action={<Select size="sm" ariaLabel="Период" value={days} onChange={setDays} options={PERIODS} className="w-32" />}
      footer={
        data && data.active_users > 0
          ? `${data.active_users} ${plural(data.active_users, "пользователь", "пользователя", "пользователей")} · время московское`
          : "Время московское"
      }
    />
  );
}
