"use client";

import {useEffect, useRef, useState} from "react";

export function useReplyPlayback(target: string, enabled: boolean): string {
  const [visible, setVisible] = useState("");
  const shown = useRef("");
  const latest = useRef("");
  const frame = useRef<number | null>(null);

  useEffect(() => () => {
    if (frame.current !== null) cancelAnimationFrame(frame.current);
    frame.current = null;
  }, []);

  useEffect(() => {
    if (!enabled) return;
    latest.current = target;
    // The server can retract a draft on a validation retry.
    if (!target.startsWith(shown.current)) {
      shown.current = "";
      setVisible("");
    }
    if (frame.current !== null || target === shown.current) return;

    function revealNext() {
      const offset = shown.current.length;
      const next = latest.current.codePointAt(offset);
      if (next === undefined) {
        frame.current = null;
        return;
      }
      // Keep surrogate pairs together while advancing only one character per paint.
      shown.current = latest.current.slice(0, offset + (next > 0xffff ? 2 : 1));
      setVisible(shown.current);
      frame.current = shown.current === latest.current ? null : requestAnimationFrame(revealNext);
    }

    frame.current = requestAnimationFrame(revealNext);
  }, [enabled, target]);

  return enabled ? (target.startsWith(visible) ? visible : "") : target;
}
