import type { Tender } from "../api/types";
import { toast } from "../components/board/Feedback";

/**
 * Ссылки на закупку (16.12.2026, раздел 202 ARCHITECTURE.md).
 *
 * Ссылка ведёт на отдельную страницу закупки `/tenders/<id>`: она грузит закупку по id
 * (`GET /tenders/{id}`) и не смотрит ни на фильтры, ни на профили, ни на вид списка — у получателя
 * они свои, и присланная закупка не должна от них зависеть. Номер закупки в адрес не берём: у лотов
 * одной процедуры и у записей одной закупки с разных площадок он общий, а id — у каждой свой.
 */

export function tenderPath(tenderId: string): string {
  return `/tenders/${tenderId}`;
}

export function tenderShareUrl(tenderId: string): string {
  return `${window.location.origin}${tenderPath(tenderId)}`;
}

/** Адрес, на который вернуть после входа (`/login?next=…`): только свой путь, не чужой сайт. */
export function safeNextPath(next: string | null): string | null {
  if (!next || !next.startsWith("/") || next.startsWith("//") || next.startsWith("/\\")) return null;
  if (next.startsWith("/login")) return null;
  return next;
}

/**
 * Текст в буфер обмена. `navigator.clipboard` есть только на https и localhost, а сервер МИРТЕК
 * открывают и по http внутри сети — там запасной путь через выделение невидимого поля.
 * Возвращает, удалось ли скопировать: при неудаче вызывающий показывает ссылку, чтобы её
 * скопировали руками.
 */
export async function copyText(text: string): Promise<boolean> {
  if (window.isSecureContext && navigator.clipboard) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // нет разрешения — пробуем запасной путь
    }
  }
  const field = document.createElement("textarea");
  field.value = text;
  field.setAttribute("readonly", "");
  field.style.position = "fixed";
  field.style.top = "0";
  field.style.left = "0";
  field.style.opacity = "0";
  document.body.appendChild(field);
  // Окно поверх (Drawer/Modal react-aria) держит фокус в себе — поле выделяем, не уводя фокус надолго.
  const active = document.activeElement as HTMLElement | null;
  field.select();
  let copied = false;
  try {
    copied = document.execCommand("copy");
  } catch {
    copied = false;
  }
  document.body.removeChild(field);
  active?.focus?.();
  return copied;
}

export type ShareMode = "link" | "titled";

/** «С названием» — чтобы в чате было видно, что за закупка, не открывая ссылку. */
export function shareText(tender: Pick<Tender, "id" | "title" | "display_number" | "external_id">, mode: ShareMode): string {
  const url = tenderShareUrl(tender.id);
  if (mode === "link") return url;
  return `№ ${tender.display_number ?? tender.external_id} — ${tender.title}\n${url}`;
}

/** Скопировать ссылку на закупку и сказать, что вышло: при неудаче — показать ссылку целиком. */
export async function shareTender(tender: Tender, mode: ShareMode = "link"): Promise<boolean> {
  const copied = await copyText(shareText(tender, mode));
  if (copied) {
    toast(
      mode === "link"
        ? "Ссылка на закупку скопирована — получатель увидит её целиком, его фильтры не помешают"
        : "Номер, название и ссылка на закупку скопированы",
    );
  } else {
    toast(`Браузер не дал скопировать. Ссылка на закупку: ${tenderShareUrl(tender.id)}`, "error");
  }
  return copied;
}
