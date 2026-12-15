"use client";

/**
 * 认证状态（zustand createStore + useStore）+ TanStack Query 根 Provider。
 */

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createStore, useStore } from "zustand";
import type { PropsWithChildren } from "react";
import { useEffect, useState } from "react";
import { api, getToken, setToken } from "@/lib/api";
import type { AuthResponse, User } from "@/lib/types";

interface AuthState {
  user: User | null;
  hydrated: boolean;
  setUser: (u: User | null) => void;
  logout: () => void;
}

export const useAuth = <T = AuthState,>(selector?: (s: AuthState) => T): T =>
  useStore(
    authStore,
    (selector as (s: AuthState) => T) ?? ((s: AuthState) => s as unknown as T)
  );

const authStore = createStore<AuthState>((set) => ({
  user: null,
  hydrated: false,
  setUser: (u) => set({ user: u, hydrated: true }),
  logout: () => {
    setToken(null);
    set({ user: null, hydrated: true });
  },
}));

export function Providers({ children }: PropsWithChildren) {
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } },
      })
  );

  useEffect(() => authStore.subscribe((state, previous) => {
    if (state.user?.id !== previous.user?.id) queryClient.clear();
  }), [queryClient]);

  useEffect(() => {
    // 已有 token 时恢复当前用户
    if (getToken()) {
      api<{ id: string; email: string; created_at: string }>("/api/auth/me")
        .then((u) => authStore.getState().setUser(u))
        .catch(() => authStore.getState().setUser(null));
    } else {
      authStore.getState().setUser(null);
    }
  }, []);

  return (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  );
}

export async function login(email: string, password: string): Promise<AuthResponse> {
  const r = await api<AuthResponse>("/api/auth/login", {
    method: "POST",
    body: JSON.stringify({ email, password }),
  });
  setToken(r.token);
  authStore.getState().setUser(r.user);
  return r;
}

export async function register(email: string, password: string): Promise<AuthResponse> {
  const r = await api<AuthResponse>("/api/auth/register", {
    method: "POST",
    body: JSON.stringify({ email, password }),
  });
  setToken(r.token);
  authStore.getState().setUser(r.user);
  return r;
}
