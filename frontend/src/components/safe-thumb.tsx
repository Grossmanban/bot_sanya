"use client";

import { useState } from "react";
import { ImageOff } from "lucide-react";
import { cn } from "@/lib/utils";

/** 18.12 (аудит): a preview with a graceful fallback — on a 404 or a stale Telegram file_id the browser used to
 * draw its broken-image icon; here a tidy ImageOff placeholder on bg-muted takes its place. */
export function SafeThumb({ src, alt = "", className }: { src: string; alt?: string; className?: string }) {
  const [broken, setBroken] = useState(false);
  if (broken) {
    return (
      <span aria-hidden className={cn("grid shrink-0 place-items-center rounded-2xl bg-muted", className)}>
        <ImageOff className="size-5 text-muted-foreground" />
      </span>
    );
  }
  return (
    // eslint-disable-next-line @next/next/no-img-element -- a signed Telegram media URL, next/image cannot take it in a static export
    <img src={src} alt={alt} loading="lazy" onError={() => setBroken(true)} className={className} />
  );
}
