# BoardUI в Sova — что изменено при переносе

Исходники BoardUI (MIT, `LICENSE`) лежат здесь дословно, со своими импортами `@/…`
(псевдоним — `vite.config.ts`, `tsconfig.app.json`). Обновление из оригинала — копирование
файлов поверх и повтор правок ниже. Тема (`styles/theme.css`, `styles/typography.css`) не
подключается как CSS: её читает `boardui.tailwind.js` и отдаёт Tailwind 3 (раздел 179
ARCHITECTURE.md). Наши обёртки с прежним API — `src/components/board/*`.

Правки (оригинал — React 19 + Next.js + Tailwind 4, у нас React 18 + Vite + Tailwind 3):

| Файл | Правка | Почему |
|---|---|---|
| `breadcrumb/breadcrumb.tsx` | `next/link` → `Link` из `react-router-dom` | нет Next.js |
| `segmented-control/segmented-control.tsx` | `useRef<HTMLDivElement \| null>` | в React 18 `RefObject` только для чтения |
| `input/input.tsx` | `InputBase` обёрнут в `forwardRef` | в React 18 `ref` не доходит до функции как проп |
| `search-field/search-field.tsx` | `transition-[opacity,scale…]` → `transition-[opacity,transform…]` | в Tailwind 3 `scale-*` — свойство `transform` |
| `buttons/button.tsx`, `checkbox/checkbox-glyph.tsx` | `rounded-sm` → `rounded-[4px]` | `rounded-sm` в Tailwind 3 — 2 px, в 4 — 4 px |
| `date-picker/date-range-picker.tsx` | проп `presets` (по умолчанию — их пресеты); управляемый `focusedValue` — пресет и набранная дата перелистывают календарь к периоду | у срока подачи заявок периоды «вперёд»; в оригинале «Прошлый месяц» оставлял календарь на текущем |
| `foundations/template-copy/template-copy.tsx` | массив детей после перевода — через `Children.toArray` | React 18 требует ключей |

Перевод подписей — без правки файлов: `TemplateCopyProvider` в `components/board/BoardCopy.tsx`.
| `hooks/use-count-up.ts` | без правок (10.12.2026) | счётчик в заголовках карточек активности, раздел 181 |
| `components/base/skeleton/skeleton.tsx` | `inert={!isLoaded}` → `inert=""` только пока не загружено | React 18 не знает булев `inert` и не выводит атрибут; CSS полосы — в `index.css` (`.bui-skeleton`), раздел 182 |
| `components/base/avatar/avatar.tsx` | без правок (15.12.2026) | аватары участников закупки — обёртки `PersonAvatar`/`AvatarStack` в `components/board/Avatar.tsx`; стопка с наложением и веером при наведении — их, у BoardUI стопки нет; раздел 197 |
| `buttons/button.tsx` | `Button` и `ButtonLink` обёрнуты в `forwardRef` (исходные функции — `ButtonImpl`/`ButtonLinkImpl` без правок); квадрат иконки — из свежего оригинала (`size-9 p-0 shrink-0`, у всех размеров `shrink-0`) | подсказке BoardUI (`TooltipTrigger` + `Focusable`) нужен DOM-узел кнопки, а в React 18 `ref` до пропсов не доходит; в оригинале квадрат medium с рамкой выходил 38×36 (16.12.2026, раздел 207) |
| `tabs/tabs.tsx`, `badges/chip.tsx`, `badges/counter.tsx`, `badges/status-dot.tsx`, `tooltip/tooltip.tsx`, `textarea/textarea.tsx`, `divider/divider.tsx` | без правок (16.12.2026) | карточка закупки на BoardUI, раздел 207; для `z-120` подсказки слой добавлен в `boardui.tailwind.js` |
| `dropdown/dropdown.tsx` | `RefObject<T \| null>` → `RefObject<T>` в `DropdownContextValue` | в типах React 18 `ref` элемента не принимает `RefObject<T \| null>` (как `useRef<HTMLDivElement \| null>` в segmented-control) |
| `buttons/link-button.tsx` | `LinkButton` обёрнут в `forwardRef` (исходная функция — `LinkButtonImpl` без правок) | как у `Button`: подсказке BoardUI нужен DOM-узел; текстовые действия карточки закупки («Как считались измерения», «Все замечания →», «Отозвать»), раздел 207 |
