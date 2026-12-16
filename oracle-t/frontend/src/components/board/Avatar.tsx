import type { CSSProperties } from "react";

import { Avatar } from "@/components/base/avatar/avatar";

import type { PersonRef } from "../../api/types";
import { initials, useAvatarUrl } from "../../utils/avatar";
import { cx } from "./cx";

/**
 * Аватары BoardUI (15.12.2026, раздел 197): кто работал с закупкой — в строке списка, на вкладке
 * «Информация», в «Ответах» и в центре уведомлений.
 *
 * `PersonAvatar` — `Avatar` из `src/boardui` (дословно) с нашей картинкой: байты закрыты токеном и
 * грузятся `useAvatarUrl` (общий кэш на сессию). Без картинки — инициалы на синем диске, как в демо.
 *
 * `AvatarStack` — стопка из демо BoardUI «/components/avatar» (`component-previews-free.tsx`):
 * аватары внахлёст с кольцом цвета фона, при наведении расходятся веером от центра и приподнимаются
 * по очереди (задержка 60 мс на шаг). Отличия от оригинала: `transition-[translate,scale]` →
 * `transition-transform` (в Tailwind 3 сдвиг и масштаб — одно свойство `transform`), а смещения
 * веера считаются от числа аватаров (у них ровно четыре: ±27 и ±9 px при шаге 18 px), шаг — от размера.
 */

type Size = "xs" | "sm" | "md" | "lg";

const PX: Record<Size, number> = { xs: 20, sm: 24, md: 32, lg: 36 };
const OVERLAP: Record<Size, string> = { xs: "-ml-1.5", sm: "-ml-2", md: "-ml-2.5", lg: "-ml-3" };

export function PersonAvatar({
  person,
  size = "sm",
  className,
  title,
}: {
  person: Pick<PersonRef, "user_id" | "name" | "has_avatar" | "avatar_updated_at">;
  size?: Size;
  className?: string;
  title?: string;
}) {
  const url = useAvatarUrl(
    person.user_id && person.has_avatar
      ? { id: person.user_id, avatar_updated_at: person.avatar_updated_at ?? "1" }
      : null,
  );
  return (
    <Avatar
      size={size}
      color="blue"
      src={url ?? undefined}
      alt={person.name ?? ""}
      initials={initials(person.name ?? undefined)}
      title={title ?? person.name ?? undefined}
      className={className}
    />
  );
}

export function AvatarStack({
  people,
  total,
  size = "xs",
  className,
  describe,
  fan = "end",
}: {
  people: Pick<PersonRef, "user_id" | "name" | "has_avatar" | "avatar_updated_at">[];
  /** Сколько людей всего — лишние показываются «+N». */
  total?: number;
  size?: Size;
  className?: string;
  /** Подпись при наведении на аватар. */
  describe?: (person: Pick<PersonRef, "user_id" | "name">) => string;
  /** Край, к которому прижата стопка: веер раскрывается от него внутрь, а не за границу
   * карточки (в строке списка стопка справа — веер уходит влево). */
  fan?: "start" | "center" | "end";
}) {
  if (people.length === 0) return null;
  const extra = Math.max((total ?? people.length) - people.length, 0);
  const count = people.length + (extra > 0 ? 1 : 0);
  const step = PX[size] / 2;
  const tile = (index: number) => {
    const anchor = fan === "start" ? 0 : fan === "end" ? count - 1 : (count - 1) / 2;
    const offset = (index - anchor) * step;
    return {
      className: cx(
        "rounded-full ring-2 ring-background-primary-default transition-transform duration-[450ms] ease-[cubic-bezier(.22,1,.36,1)]",
        index > 0 && OVERLAP[size],
        "group-hover/avatars:[transform:translateX(var(--fan))_translateY(-2px)_scale(1.05)]",
      ),
      style: { "--fan": `${offset}px`, transitionDelay: `${index * 60}ms` } as CSSProperties,
    };
  };
  return (
    <div
      className={cx("group/avatars flex items-center", className)}
      aria-label={people.map((person) => person.name).filter(Boolean).join(", ")}
    >
      {people.map((person, index) => (
        <div key={person.user_id ?? index} {...tile(index)}>
          <PersonAvatar person={person} size={size} title={describe ? describe(person) : undefined} />
        </div>
      ))}
      {extra > 0 && (
        <div {...tile(people.length)}>
          <Avatar size={size} color="neutral" initials={`+${extra}`} title={`Ещё ${extra}`} />
        </div>
      )}
    </div>
  );
}
