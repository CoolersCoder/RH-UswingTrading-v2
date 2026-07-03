"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";

/** 轮询式数据 hook: 加载态 + 错误态 + 手动 refresh + 最后更新时间。intervalMs=0 表示不轮询。 */
export function useApi<T>(path: string, intervalMs = 0) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null);
  const alive = useRef(true);

  const refresh = useCallback(async () => {
    try {
      const d = await api.get<T>(path);
      if (alive.current) {
        setData(d);
        setError(null);
        setUpdatedAt(new Date());
      }
    } catch (e) {
      if (alive.current) setError(e instanceof Error ? e.message : String(e));
    } finally {
      if (alive.current) setLoading(false);
    }
  }, [path]);

  useEffect(() => {
    alive.current = true;
    refresh();
    if (intervalMs > 0) {
      const t = setInterval(refresh, intervalMs);
      return () => {
        alive.current = false;
        clearInterval(t);
      };
    }
    return () => {
      alive.current = false;
    };
  }, [refresh, intervalMs]);

  return { data, error, loading, refresh, updatedAt };
}
