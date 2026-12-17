import react from "@vitejs/plugin-react";
import { defineConfig, type Plugin } from "vite";

// Конфиг выполняется в Node, но @types/node в зависимостях нет: локально его подтягивало
// транзитивно, а чистый `npm install` на сервере (update.sh, 14.10.2026) его не ставит —
// и `tsc -b` падал на TS2580. Нам нужен один `process.env`, тащить ради него пакет незачем.
declare const process: { env: Record<string, string | undefined>; argv: string[] };
// То же для псевдонима `@/` ниже: `URL` и `import.meta.url` описаны в lib.dom/@types/node, ни того ни другого
// у конфига нет, а в Node оба есть.
declare const URL: new (url: string, base: string) => { pathname: string };
declare global {
  interface ImportMeta {
    url: string;
  }
}

// Номер сборки (17.12.2026, раздел 215). После обновления сервера уже открытая вкладка продолжает работать на старом
// коде: страницы приложения подгружены, переходы внутри него новых файлов не просят — правки «не появляются», пока
// страницу не перезагрузят. Сборка кладёт свой номер в код (`__BUILD_ID__`) и рядом в `version.json`; вкладка сверяет
// их (`nav/updatePulse.ts`) и предлагает обновиться. В `vite dev` номера нет («dev») — и сверки тоже.
const BUILD_ID = process.argv.includes("build") ? Date.now().toString(36) : "dev";

function buildVersionFile(): Plugin {
  return {
    name: "sova-build-version",
    apply: "build",
    generateBundle() {
      this.emitFile({ type: "asset", fileName: "version.json", source: JSON.stringify({ build: BUILD_ID }) });
    },
  };
}

export default defineConfig({
  plugins: [react(), buildVersionFile()],
  define: { __BUILD_ID__: JSON.stringify(BUILD_ID) },
  resolve: {
    // Исходники BoardUI (src/boardui, раздел 179) перенесены с их собственными импортами `@/…` —
    // псевдоним держит их дословными, чтобы обновление из оригинала было простым копированием.
    alias: [{ find: /^@\//, replacement: new URL("./src/boardui/", import.meta.url).pathname }],
  },
  server: {
    port: 5173,
    // Без strictPort Vite при занятом 5173 молча уезжает на 5174, 5175 и дальше. Выглядит
    // как забота, а на деле означает, что открытая вкладка показывает вчерашний стенд, а
    // новый висит на другом адресе. Пусть лучше запуск падает: занятый порт — это всегда
    // недоубитый прошлый процесс, и `run.sh` разбирается с ним до старта.
    strictPort: true,
    proxy: {
      "/api": {
        // VITE_API_TARGET — второй стенд рядом с основным (проверка правки, пока на 8000
        // крутится рабочий API с задачами в очереди); по умолчанию — API из `run.sh`.
        target: process.env.VITE_API_TARGET ?? "http://localhost:8000",
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ""),
        // Бэкенд авторизует по Bearer-токену, cookie ему не нужны. А чужие cookie с localhost
        // легко перерастают лимит заголовков uvicorn — тот же 431, только уже от API.
        configure: (proxy) => {
          proxy.on("proxyReq", (proxyReq) => proxyReq.removeHeader("cookie"));
        },
      },
    },
  },
});
