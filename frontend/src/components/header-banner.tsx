"use client";

import { useEffect, useRef, useState } from "react";
import { cn } from "@/lib/utils";

/** 19.12 (просьба владельца): the owner's header picture is never cropped. The banner takes the width its row
 * gives it and grows in height to the picture's own proportion (width ÷ ratio), capped at 96 px so the header
 * never eats the screen: the chips row below simply moves down, nothing overlaps. A wider-than-tall logo fills
 * the row and lifts the header a little; a tall picture stands at 96 px with its own width, left-aligned.
 * The width is watched (ResizeObserver) so rotation and the desktop rail re-fit the banner; until the picture
 * reports its proportion the strip keeps the old 64 px height with object-contain — no jump, no crop. */

const MAX_H = 96;
const FALLBACK_H = 64;

export function HeaderBanner({ url, alt, className }: { url: string; alt: string; className?: string }) {
  const box = useRef<HTMLSpanElement>(null);
  const [ratio, setRatio] = useState<number | null>(null);
  const [width, setWidth] = useState(0);

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const measure = () => setWidth(el.clientWidth);
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const height = ratio && width ? Math.min(MAX_H, width / ratio) : FALLBACK_H;

  return (
    <span ref={box} className={cn("block min-w-0", className)}>
      {/* eslint-disable-next-line @next/next/no-img-element -- a signed media URL, next/image cannot take it in a static export */}
      <img
        src={url}
        alt={alt}
        onLoad={(e) => {
          const im = e.currentTarget;
          if (im.naturalWidth > 0 && im.naturalHeight > 0) setRatio(im.naturalWidth / im.naturalHeight);
        }}
        className="block rounded-lg object-contain object-left"
        style={{ height, width: "auto", maxWidth: "100%" }}
      />
    </span>
  );
}