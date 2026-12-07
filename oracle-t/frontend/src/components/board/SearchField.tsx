import { Search, X } from "lucide-react";
import { Button as AriaButton, Input, SearchField as AriaSearchField } from "react-aria-components";

import { cx } from "./cx";

/** Поле поиска BoardUI (Search Field): лупа, крестик очистки, Esc очищает. */
export function SearchField({
  value,
  onChange,
  placeholder,
  label,
  className,
  autoFocus,
}: {
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  label: string;
  className?: string;
  autoFocus?: boolean;
}) {
  return (
    <AriaSearchField
      value={value}
      onChange={onChange}
      aria-label={label}
      autoFocus={autoFocus}
      className={cx("group relative flex h-9 min-w-0 items-center", className)}
    >
      <Search size={15} className="pointer-events-none absolute left-3 text-zinc-500" aria-hidden />
      <Input
        placeholder={placeholder}
        className={cx(
          "h-full w-full min-w-0 rounded-[10px] border border-white/10 bg-white/[0.03] pl-9 pr-8 text-sm text-zinc-100 outline-none",
          "placeholder:text-zinc-500 focus:border-indigo-400/60 [&::-webkit-search-cancel-button]:hidden",
        )}
      />
      <AriaButton className="absolute right-2 flex h-5 w-5 items-center justify-center rounded-full text-zinc-500 hover:bg-white/10 hover:text-zinc-200 group-data-[empty]:hidden">
        <X size={12} />
      </AriaButton>
    </AriaSearchField>
  );
}
