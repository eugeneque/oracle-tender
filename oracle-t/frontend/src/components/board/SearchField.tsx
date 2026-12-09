import { SearchField as BoardSearchField } from "@/components/base/search-field/search-field";

/**
 * Поле поиска — `SearchField` BoardUI 1:1 (`src/boardui`, раздел 179): лупа, крестик очистки появляется с
 * первой буквой (сжатие и прозрачность, 150 мс), Esc очищает.
 */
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
    <BoardSearchField
      value={value}
      onChange={onChange}
      aria-label={label}
      placeholder={placeholder}
      autoFocus={autoFocus}
      clearLabel="Очистить поиск"
      className={className}
    />
  );
}
