"use client";

import { Award, Check, ChevronLeft, Crown, Gem, HelpCircle, Medal, Star, Trophy } from "lucide-react";
import { api, type Achievement, type Rarity } from "@/lib/api";
import { useLoad } from "@/lib/hooks";
import { StatusChip } from "./shared";

export const RARITY_META: Record<Rarity, { label: string; fg: string; bg: string; ring: string }> = {
  common: { label: "Обычное", fg: "#6B7280", bg: "#6B728014", ring: "#9CA3AF" },
  uncommon: { label: "Необычное", fg: "#3F9D6B", bg: "#3F9D6B14", ring: "#7CE7A2" },
  rare: { label: "Редкое", fg: "#3B82C4", bg: "#3B82C414", ring: "#7FB2FF" },
  epic: { label: "Эпическое", fg: "#8B5CF6", bg: "#8B5CF614", ring: "#C4A7FF" },
  legendary: { label: "Легендарное", fg: "#D4942A", bg: "#D4942A14", ring: "#FFD37C" },
};

const ICONS: Record<string, typeof Star> = { star: Star, trophy: Trophy, crown: Crown, gem: Gem, medal: Medal, award: Award };
export function AchievementIcon({ icon, className }: { icon?: string; className?: string }) {
  const I = ICONS[icon ?? "star"] ?? Star;
  return <I className={className} strokeWidth={1.9} />;
}

/** 10.12: своя картинка достижения (квадратная PNG владельца) вместо значка; значок — запасной вариант. */
export function AchievementArt({ icon, url, className }: { icon?: string; url?: string | null; className?: string }) {
  // eslint-disable-next-line @next/next/no-img-element -- a signed media URL, next/image cannot take it in a static export
  if (url) return <img src={url} alt="" draggable={false} className={`rounded-full object-cover ${className ?? ""}`} />;
  return <AchievementIcon icon={icon} className={className} />;
}

function Card({ a }: { a: Achievement }) {
  const m = RARITY_META[a.rarity];
  if (a.unique && !a.confirmed) return null;  // 11.12: уникальное скрыто до получения (сервер уже не шлёт)
  if (a.secret && !a.confirmed) {
    return (
      <div className="flex flex-col items-center gap-2 rounded-2xl bg-card p-4 text-center shadow-lift opacity-80">
        <span className="grid size-12 place-items-center rounded-full bg-muted"><HelpCircle className="size-6 text-muted-foreground" /></span>
        <p className="text-sm font-semibold text-muted-foreground">Секретное достижение</p>
        <p className="text-xs text-muted-foreground">Откроется после получения</p>
      </div>
    );
  }
  const prog = a.progress;
  const pct = prog && prog.target > 0 ? Math.min(100, (prog.current / prog.target) * 100) : 0;
  return (
    <div className="row-in flex flex-col gap-2 rounded-2xl bg-card p-4 shadow-lift" style={{ boxShadow: `inset 0 0 0 1px ${m.ring}44` }}>
      <div className="flex items-center gap-2">
        <span className="grid size-11 shrink-0 place-items-center overflow-hidden rounded-full" style={{ background: m.bg, color: m.fg }}>
          <AchievementArt icon={a.icon} url={a.icon_url} className={a.icon_url ? "size-full" : "size-6"} />
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-semibold">{a.title}</span>
          <span className="block text-xs font-medium" style={{ color: m.fg }}>{m.label}</span>
        </span>
        {a.confirmed && <span className="grid size-6 shrink-0 place-items-center rounded-full bg-go text-white"><Check className="size-4" /></span>}
      </div>
      {a.description && <p className="text-xs text-muted-foreground">{a.description}</p>}
      {!a.confirmed && prog && (
        <div className="space-y-1">
          <div className="h-1.5 overflow-hidden rounded-full bg-muted">
            <div className="bar-draw h-full rounded-full" style={{ width: `${pct}%`, background: m.fg }} />
          </div>
          <p className="text-xs text-muted-foreground tabular">{prog.current} / {prog.target}{prog.met ? " · выполнено, ждёт подтверждения" : ""}</p>
        </div>
      )}
      {a.confirmed && a.reward?.lp ? <p className="text-xs text-go">Награда: +{a.reward.lp} LP</p> : null}
    </div>
  );
}

export function AchievementsView({ onBack }: { onBack?: () => void }) {
  const { data } = useLoad(() => api.ladderMyAchievements(), []);
  const got = (data?.catalog ?? []).filter((a) => a.confirmed).length;
  return (
    <div className="mx-auto max-w-2xl space-y-4">
      <div className="mb-5 flex items-center gap-2">
        {onBack && (
          <button onClick={onBack} className="press -ml-2 grid size-10 place-items-center rounded-full hover:bg-muted" aria-label="Назад">
            <ChevronLeft className="size-5" />
          </button>
        )}
        <h1 className="font-display text-xl font-semibold">Мои достижения</h1>
      </div>
      {data && (
        <section className="grid grid-cols-3 gap-2 rounded-3xl bg-card p-4 text-center shadow-lift">
          <div><p className="text-xs text-muted-foreground">Высший статус</p><div className="mt-1 flex justify-center"><StatusChip status={data.records.highest_status} /></div></div>
          <div><p className="text-xs text-muted-foreground">Рекорд недели</p><p className="font-semibold tabular">{data.records.week_volume} шт.</p></div>
          <div><p className="text-xs text-muted-foreground">Заработано LP</p><p className="font-semibold tabular">{data.records.lp_earned}</p></div>
        </section>
      )}
      <p className="text-sm text-muted-foreground">Получено: {got}. Достижения сохраняются навсегда, даже если статус потерян.</p>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        {(data?.catalog ?? []).map((a) => <Card key={a.id} a={a} />)}
      </div>
    </div>
  );
}
