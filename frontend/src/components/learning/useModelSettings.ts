"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import type { LlmSettings } from "./types";

const key = ["settings-llm"] as const;
const endpoint = "/api/settings/llm";

export function useModelSettings(enabled: boolean) {
  return useQuery({
    queryKey: key,
    queryFn: () => api<LlmSettings>(endpoint),
    enabled,
    staleTime: 60_000,
    retry: 1,
  });
}

export function useSaveModelSettings() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (input: Pick<LlmSettings, "model" | "reasoning_effort">) =>
      api<LlmSettings>(endpoint, { method: "PATCH", body: JSON.stringify(input) }),
    onSuccess: async (settings) => {
      await client.cancelQueries({ queryKey: key });
      client.setQueryData(key, settings);
      await client.invalidateQueries({ queryKey: ["conversation-usage"] });
    },
  });
}
