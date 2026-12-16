import { Check, Link2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import type { Tender } from "../../api/types";
import { shareTender } from "../../utils/share";

/**
 * «Скопировать ссылку на закупку» (16.12.2026, раздел 202): коллеге в мессенджер или в письмо.
 * Получатель открывает по ссылке закупку целиком на отдельной странице — его фильтры, профили
 * отбора и вид списка на это не влияют. Без входа ссылка ведёт на вход и после него — обратно
 * к закупке (`/login?next=…`).
 */

export function ShareTenderButton({ tender, className }: { tender: Tender; className: string }) {
  const [copied, setCopied] = useState(false);
  const timer = useRef<number | null>(null);

  useEffect(
    () => () => {
      if (timer.current) window.clearTimeout(timer.current);
    },
    [],
  );

  const onClick = async () => {
    if (!(await shareTender(tender))) return;
    setCopied(true);
    if (timer.current) window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setCopied(false), 2000);
  };

  return (
    <button
      type="button"
      onClick={() => void onClick()}
      title={copied ? "Ссылка скопирована" : "Скопировать ссылку на закупку"}
      aria-label="Скопировать ссылку на закупку"
      className={className}
    >
      {copied ? <Check size={15} className="text-emerald-400" /> : <Link2 size={15} />}
    </button>
  );
}
