"use client";

import {useEffect, useState} from "react";
import {getToken} from "@/lib/api";

type StreamEvent = {type: "preview"; text: string} | {type: "done"};

export function useTurnPreview(url: string | null, onDone: () => void): string {
  const [preview, setPreview] = useState<{url: string; text: string} | null>(null);

  useEffect(() => {
    setPreview(null);
    if (!url) return;

    const controller = new AbortController();
    const {signal} = controller;

    async function readStream(endpoint: string) {
      const token = getToken();
      const response = await fetch(endpoint, {
        headers: token ? {Authorization: `Bearer ${token}`, Accept: "text/event-stream"} : {},
        signal,
        cache: "no-store",
      });
      if (!response.ok || !response.body) return;

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let pending = "";
      try {
        while (!signal.aborted) {
          const {value, done} = await reader.read();
          if (done || signal.aborted) break;
          pending += decoder.decode(value, {stream: true});
          let boundary = pending.indexOf("\n");
          while (boundary !== -1) {
            const line = pending.slice(0, boundary).trimEnd();
            pending = pending.slice(boundary + 1);
            boundary = pending.indexOf("\n");
            if (!line.startsWith("data: ")) continue;

            const event: StreamEvent = JSON.parse(line.slice(6));
            if (event.type === "preview") {
              setPreview({url: endpoint, text: event.text});
            } else if (event.type === "done") {
              onDone();
              return;
            }
          }
        }
      } finally {
        await reader.cancel().catch(() => undefined);
        reader.releaseLock();
      }
    }

    // The normal turn query still fetches the final result if streaming is interrupted.
    void readStream(url).catch(() => {});
    return () => controller.abort();
  }, [url, onDone]);

  return preview?.url === url ? preview?.text ?? "" : "";
}
