/** Склейка классов без пустых значений (в BoardUI — `cx` поверх tailwind-merge; здесь классы не конфликтуют). */
export function cx(...parts: (string | false | null | undefined)[]): string {
  return parts.filter(Boolean).join(" ");
}
