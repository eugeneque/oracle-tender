import { useEffect, useState } from "react";

import { fetchImageUrl } from "../api/client";
import type { User } from "../api/types";

export function initials(fullName: string | undefined): string {
  if (!fullName) return "?";
  const parts = fullName.trim().split(/\s+/);
  return parts
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase() ?? "")
    .join("");
}

// Одна загрузка на человека и версию аватара за сессию (15.12.2026, раздел 197): в списке закупок
// аватары одних и тех же людей стоят в каждой строке, и без общего кэша каждая строка тянула бы
// картинку заново. Object URL не отзываются — людей в системе десятки, картинки по 256 px.
const avatarCache = new Map<string, Promise<string | null>>();

export function loadAvatarUrl(userId: string, version: string): Promise<string | null> {
  const key = `${userId}:${version}`;
  let pending = avatarCache.get(key);
  if (!pending) {
    pending = fetchImageUrl(`/users/${userId}/avatar`).catch(() => null);
    avatarCache.set(key, pending);
  }
  return pending;
}

/**
 * Object URL аватара пользователя (замечание 17.09.2026). Байты закрыты токеном, поэтому
 * картинка забирается fetch-ом, а не `<img src="/api/...">`. Ключ перечитывания —
 * `avatar_updated_at`: сменил аватар — метка изменилась — картинка загрузилась заново.
 */
export function useAvatarUrl(user: Pick<User, "id" | "avatar_updated_at"> | null): string | null {
  const [url, setUrl] = useState<string | null>(null);
  const userId = user?.id ?? null;
  const version = user?.avatar_updated_at ?? null;

  useEffect(() => {
    if (!userId || !version) {
      setUrl(null);
      return;
    }
    let cancelled = false;
    void loadAvatarUrl(userId, version).then((loaded) => {
      if (!cancelled) setUrl(loaded);
    });
    return () => {
      cancelled = true;
    };
  }, [userId, version]);

  return url;
}
