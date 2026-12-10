import React from "react";
import ReactDOM from "react-dom/client";
import { MotionConfig } from "motion/react";
import { BrowserRouter } from "react-router-dom";

import App from "./App";
import { BoardCopy } from "./components/board/BoardCopy";
import "./index.css";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <BrowserRouter>
      {/* Анимации смягчаются до простых смен прозрачности, если в системе включено
          «Уменьшить движение». */}
      <MotionConfig reducedMotion="user">
        <BoardCopy>
          <App />
        </BoardCopy>
      </MotionConfig>
    </BrowserRouter>
  </React.StrictMode>,
);

// После обновления на сервере у открытой вкладки старый index.html ссылается на файлы страниц прошлой
// сборки — их уже нет, и переход на страницу падал бы. Vite сообщает об этом событием: перезагружаем
// вкладку один раз (метка в sessionStorage не даёт зациклиться, если файл не грузится по другой причине).
window.addEventListener("vite:preloadError", (event) => {
  try {
    if (sessionStorage.getItem("oraclet_chunk_reload") === "1") return;
    sessionStorage.setItem("oraclet_chunk_reload", "1");
  } catch {
    return;
  }
  event.preventDefault();
  window.location.reload();
});
window.addEventListener("load", () => {
  // Страница загрузилась целиком — следующая ошибка загрузки снова может перезагрузить вкладку.
  setTimeout(() => {
    try {
      sessionStorage.removeItem("oraclet_chunk_reload");
    } catch {
      /* хранилище недоступно — не страшно */
    }
  }, 10_000);
});
