"use client";

import { useState } from "react";
import { Check, ChevronRight, LoaderCircle, Plus, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogTitle } from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Drawer, DrawerContent, DrawerDescription, DrawerTitle } from "@/components/ui/drawer";
import { Switch } from "@/components/ui/switch";
import { api, LADDER_STATUSES, type Achievement, type AchievementClaim, type Rarity } from "@/lib/api";
import { useAction, useLoad } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import { AchievementArt, AchievementIcon, RARITY_META } from "../ladder/achievements";

const ICONS = ["star", "trophy", "crown", "gem", "medal", "award"];

function RarityChip({ r }: { r: Rarity }) {
  const m = RARITY_META[r];
  return <span className="rounded-full px-2 py-0.5 text-xs font-semibold" style={{ color: m.fg, background: m.bg }}>{m.label}</span>;
}

export function AchievementsSection({ isOwner, onChanged }: { isOwner: boolean; onChanged: () => void }) {
  const { data, reload } = useLoad(() => api.admin.achievementClaims(), []);
  const { busy, run } = useAction();
  const [rejecting, setRejecting] = useState<AchievementClaim | null>(null);
  const [revoking, setRevoking] = useState<AchievementClaim | null>(null);
  const [reason, setReason] = useState("");
  const [showHistory, setShowHistory] = useState(false);
  const [showCatalog, setShowCatalog] = useState(false);
  const items = data?.items ?? [];
  const pending = items.filter((i) => i.status === "pending");
  const history = items.filter((i) => i.status !== "pending");

  const decide = async (c: AchievementClaim, approve: boolean, why: string | null) => {
    try {
      await run(`ach-${c.id}`, (k) => api.admin.achievementDecide(c.id, approve, why, k), approve ? "Достижение выдано" : "Отклонено");
      setRejecting(null); setReason(""); await reload(); onChanged();
    } catch { /* toast */ }
  };

  // 10.12: ошибочную выдачу можно отозвать — достижение уходит из карьеры человека
  const revoke = async () => {
    if (!revoking) return;
    try {
      await run(`rev-${revoking.id}`, (k) => api.admin.achievementRevoke(revoking.id, k), "Достижение отозвано");
      setRevoking(null); await reload(); onChanged();
    } catch { /* toast */ }
  };

  return (
    <div className="space-y-4">
      <div className="rounded-2xl bg-card p-4 shadow-lift">
        <h2 className="font-semibold">Достижения</h2>
        <p className="mt-1 text-sm text-muted-foreground">
          Система находит выполненное условие и предлагает выдачу. Подтверждает тренер или администратор.
          Каждое достижение выдаётся один раз и сохраняется навсегда. Каталог меняет только владелец.
        </p>
      </div>

      {pending.length === 0 && <p className="flex items-center gap-2 rounded-2xl bg-card p-4 text-sm text-muted-foreground shadow-lift"><Check className="size-4 shrink-0 text-go" /> Новых заявок нет.</p>}
      {pending.map((c) => (
        <div key={c.id} className="row-in space-y-3 rounded-2xl bg-card p-4 shadow-lift">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <p className="font-semibold break-words">{c.name}</p>
              <p className="mt-1 flex items-center gap-1.5 text-sm"><AchievementArt icon={c.icon} url={c.icon_url} className="size-4" /> {c.title}</p>
            </div>
            <RarityChip r={c.rarity} />
          </div>
          <div className="flex gap-2">
            <Button className="press h-11 flex-1 rounded-xl font-semibold" disabled={!!busy} onClick={() => decide(c, true, null)}>
              {busy === `ach-${c.id}` && <LoaderCircle className="animate-spin" />} Выдать
            </Button>
            <Button variant="secondary" className="press h-11 flex-1 rounded-xl font-semibold text-cancel hover:bg-cancel-soft hover:text-cancel"
                    disabled={!!busy} onClick={() => { setRejecting(c); setReason(""); }}>Отклонить</Button>
          </div>
        </div>
      ))}

      {history.length > 0 && (
        <div className="rounded-2xl bg-card shadow-lift">
          <button className="flex w-full items-center justify-between gap-2 p-4 text-left font-semibold" onClick={() => setShowHistory(!showHistory)}>
            История ({history.length})<ChevronRight className={cn("size-4 transition-transform", showHistory && "rotate-90")} />
          </button>
          {showHistory && (
            <ul className="divide-y divide-border/70 border-t border-border/70">
              {history.map((c) => (
                <li key={c.id} className="px-4 py-3 text-sm">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-medium">{c.name} · {c.title}</span>
                    <span className={cn("text-xs font-semibold", c.status === "confirmed" ? "text-go" : "text-cancel")}>
                      {c.status === "confirmed" ? "выдано" : "отклонено"}
                    </span>
                  </div>
                  {c.decision_reason && <p className="text-xs text-muted-foreground">{c.decision_reason}</p>}
                  {c.status === "confirmed" && (
                    <button className="press mt-1 text-xs font-semibold text-cancel" onClick={() => setRevoking(c)}>
                      Забрать достижение
                    </button>
                  )}
                  {c.status === "revoked" && <p className="text-xs font-semibold text-cancel">отозвано</p>}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {isOwner && (
        <div className="rounded-2xl bg-card shadow-lift">
          <button className="flex w-full items-center justify-between gap-2 p-4 text-left font-semibold" onClick={() => setShowCatalog(!showCatalog)}>
            Каталог достижений<ChevronRight className={cn("size-4 transition-transform", showCatalog && "rotate-90")} />
          </button>
          {showCatalog && <Catalog />}
        </div>
      )}

      <AlertDialog open={!!revoking} onOpenChange={(o) => !o && setRevoking(null)}>
        <AlertDialogContent>
          <AlertDialogTitle>Забрать достижение?</AlertDialogTitle>
          <AlertDialogDescription>
            «{revoking?.title}» у {revoking?.name} будет отозвано: исчезнет из карьеры и рейтинга.
            Выдать снова можно будет обычным путём.
          </AlertDialogDescription>
          <AlertDialogCancel>Назад</AlertDialogCancel>
          <AlertDialogAction className="bg-cancel text-white hover:bg-cancel/90" disabled={!!busy} onClick={revoke}>
            {busy === `rev-${revoking?.id}` && <LoaderCircle className="animate-spin" />} Забрать
          </AlertDialogAction>
        </AlertDialogContent>
      </AlertDialog>

      <Drawer open={!!rejecting} onOpenChange={(o) => !o && setRejecting(null)} repositionInputs={false}>
        <DrawerContent className="mx-auto max-h-[92dvh] max-w-2xl rounded-t-[24px] border-0 bg-card">
          <DrawerTitle className="sr-only">Отклонить выдачу</DrawerTitle>
          <DrawerDescription className="sr-only">Причина сохраняется</DrawerDescription>
          <div className="pb-safe space-y-4 overflow-y-auto px-5 pt-2">
            <h2 className="font-display text-xl font-semibold">Отклонить выдачу?</h2>
            <p className="text-sm text-muted-foreground">{rejecting?.name} · {rejecting?.title}</p>
            <textarea rows={3} value={reason} onChange={(e) => setReason(e.target.value.slice(0, 500))} placeholder="Причина (необязательно)"
                      className="w-full resize-none rounded-2xl border-0 bg-muted px-4 py-3 text-[15px] outline-none" />
            <div className="flex gap-2">
              <Button variant="ghost" className="h-12 rounded-2xl" onClick={() => setRejecting(null)}>Назад</Button>
              <Button variant="destructive" className="press h-12 flex-1 rounded-2xl font-semibold" disabled={!!busy}
                      onClick={() => rejecting && decide(rejecting, false, reason.trim() || null)}>Отклонить</Button>
            </div>
          </div>
        </DrawerContent>
      </Drawer>
    </div>
  );
}

const PARAM_FIELDS: Record<string, { key: string; label: string; kind: "num" | "status" | "pct" }[]> = {
  lp_earned: [{ key: "amount", label: "LP заработано", kind: "num" }],
  lp_balance: [{ key: "amount", label: "Баланс LP", kind: "num" }],
  week_volume: [{ key: "volume", label: "Объём за неделю", kind: "num" }],
  status_reached: [{ key: "status", label: "Статус", kind: "status" }],
  weeks_at_status: [{ key: "status", label: "Статус", kind: "status" }, { key: "weeks", label: "Недель подряд", kind: "num" }],
  mentoring: [{ key: "count", label: "Стажировок", kind: "num" }],
  help_count: [{ key: "count", label: "Начислений за помощь", kind: "num" }],
  quality_streak: [{ key: "weeks", label: "Недель подряд", kind: "num" }, { key: "max_pct", label: "Порог отклонений, %", kind: "pct" }],
  manual: [],
};

function Catalog() {
  const { data, reload } = useLoad(() => api.admin.achievements(), []);
  const { data: team } = useLoad(() => api.admin.team(), []);
  const { busy, run } = useAction();
  const [editing, setEditing] = useState<Achievement | null>(null);
  const [creating, setCreating] = useState(false);
  const [manualFor, setManualFor] = useState<Achievement | null>(null);
  const items = data?.items ?? [];
  const conditions = data?.conditions ?? {};

  const toggle = async (a: Achievement, on: boolean) => {
    try { await run(`en-${a.id}`, (k) => api.admin.achievementUpdate(a.id, { enabled: on ? 1 : 0 }, k), on ? "Включено" : "Отключено"); await reload(); } catch { /* */ }
  };
  const archive = async (a: Achievement) => {
    try { await run(`del-${a.id}`, (k) => api.admin.achievementDelete(a.id, k), "В архиве"); await reload(); } catch { /* */ }
  };

  return (
    <div className="space-y-3 border-t border-border/70 p-4">
      <Button className="press h-11 w-full rounded-xl font-semibold" onClick={() => setCreating(true)}><Plus /> Создать достижение</Button>
      <ul className="space-y-2">
        {items.filter((a) => !a.deleted_at).map((a) => (
          // 10.12: two lines — the name with its condition, under them the actions. In one line the actions
          // («Выдать», «Изменить», the switch, the basket) left the name some ninety pixels («Неделя бе…»)
          <li key={a.id} className="rounded-xl bg-muted/50 px-3 py-2 text-sm">
            <div className="flex items-center gap-2">
              <AchievementArt icon={a.icon} url={a.icon_url} className="size-8 shrink-0" />
              <span className="min-w-0 flex-1">
                <span className="block font-medium">{a.title}{a.secret ? " · секретное" : ""}{a.unique ? " · уникальное" : ""}</span>
                <span className="block text-xs text-muted-foreground">{conditions[a.condition_type ?? ""] ?? a.condition_type} · {RARITY_META[a.rarity].label}</span>
              </span>
            </div>
            <div className="mt-1.5 flex items-center justify-end gap-3">
              {a.condition_type === "manual" && (
                <button className="press shrink-0 whitespace-nowrap text-xs font-semibold text-primary" onClick={() => setManualFor(a)}>Выдать</button>
              )}
              <button className="press shrink-0 whitespace-nowrap text-xs font-semibold text-primary" onClick={() => setEditing(a)}>Изменить</button>
              <Switch checked={!!a.enabled} disabled={!!busy} onCheckedChange={(v) => toggle(a, v)} />
              <button className="press text-cancel" disabled={!!busy} onClick={() => archive(a)} aria-label="В архив"><Trash2 className="size-4" /></button>
            </div>
          </li>
        ))}
      </ul>
      {(creating || editing) && (
        <Editor ach={editing} conditions={conditions} onClose={() => { setCreating(false); setEditing(null); }} reload={reload} />
      )}
      {manualFor && (
        <ManualIssue ach={manualFor} onClose={() => setManualFor(null)} reload={reload}
                     people={(team?.items ?? []).filter((p) => p.status === "approved" && !p.hidden && p.account_state !== "blocked")} />
      )}
    </div>
  );
}

function Editor({ ach, conditions, onClose, reload }: { ach: Achievement | null; conditions: Record<string, string>; onClose: () => void; reload: () => Promise<unknown> }) {
  const { busy, run } = useAction();
  const [title, setTitle] = useState(ach?.title ?? "");
  const [description, setDescription] = useState(ach?.description ?? "");
  const [rarity, setRarity] = useState<Rarity>(ach?.rarity ?? "common");
  const [icon, setIcon] = useState(ach?.icon ?? "star");
  // 10.12: своя картинка достижения — квадратная PNG владельца; значок остаётся запасным
  const [iconImage, setIconImage] = useState<string | null>(ach?.icon_image ?? null);
  const [iconUrl, setIconUrl] = useState<string | null>(ach?.icon_url ?? null);
  const [uploading, setUploading] = useState(false);
  const [secret, setSecret] = useState(!!ach?.secret);
  const [unique, setUnique] = useState(!!ach?.unique);
  const [ctype, setCtype] = useState(ach?.condition_type ?? "lp_earned");
  const [params, setParams] = useState<Record<string, string>>(() => {
    const p = (ach?.condition_params ?? {}) as Record<string, unknown>;
    return Object.fromEntries(Object.entries(p).map(([k, v]) => [k, String(v)]));
  });
  const [rewardLp, setRewardLp] = useState<string>(ach?.reward?.lp ? String(ach.reward.lp) : "");
  const fields = PARAM_FIELDS[ctype] ?? [];
  const save = async () => {
    const cp: Record<string, unknown> = {};
    for (const f of fields) cp[f.key] = f.kind === "status" ? (params[f.key] || "BROKE") : Number(params[f.key] || 0);
    const body = { title: title.trim(), description: description.trim(), rarity, icon, secret, unique, condition_type: ctype,
      condition_params: cp, reward: rewardLp ? { lp: Number(rewardLp) } : {}, icon_image: iconImage ?? "" };
    try {
      if (ach) await run("edit", (k) => api.admin.achievementUpdate(ach.id, body, k), "Сохранено");
      else await run("create", (k) => api.admin.achievementCreate(body, k), "Достижение создано");
      await reload(); onClose();
    } catch { /* */ }
  };
  return (
    <Drawer open onOpenChange={(o) => !o && onClose()} repositionInputs={false}>
      <DrawerContent className="mx-auto max-h-[92dvh] max-w-2xl rounded-t-[24px] border-0 bg-card">
        <DrawerTitle className="sr-only">Достижение</DrawerTitle>
        <DrawerDescription className="sr-only">Настройка условия и награды</DrawerDescription>
        <div className="pb-safe space-y-3 overflow-y-auto px-5 pt-2">
          <h2 className="font-display text-xl font-semibold">{ach ? "Изменить достижение" : "Новое достижение"}</h2>
          <input value={title} onChange={(e) => setTitle(e.target.value.slice(0, 80))} placeholder="Название"
                 className="h-12 w-full rounded-2xl border-0 bg-muted px-4 outline-none" />
          <textarea rows={2} value={description} onChange={(e) => setDescription(e.target.value.slice(0, 500))} placeholder="Описание"
                    className="w-full resize-none rounded-2xl border-0 bg-muted px-4 py-3 outline-none" />
          <div className="flex flex-wrap gap-1.5">
            {(Object.keys(RARITY_META) as Rarity[]).map((r) => (
              <button key={r} onClick={() => setRarity(r)} className={cn("press rounded-full px-3 py-1.5 text-xs font-semibold", rarity === r ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground")}>
                {RARITY_META[r].label}
              </button>
            ))}
          </div>
          <div className="flex items-center gap-3">
            <span className="grid size-14 shrink-0 place-items-center overflow-hidden rounded-2xl bg-muted">
              {iconUrl
                // eslint-disable-next-line @next/next/no-img-element -- a signed media URL, next/image cannot take it in a static export
                ? <img src={iconUrl} alt="" className="size-full object-cover" />
                : <AchievementIcon icon={icon} className="size-6" />}
            </span>
            <label className="press flex h-11 flex-1 cursor-pointer items-center justify-center gap-2 rounded-xl bg-muted text-sm font-semibold">
              {uploading && <LoaderCircle className="size-4 animate-spin" />}
              {iconUrl ? "Заменить картинку" : "Прикрепить картинку"}
              <input type="file" accept="image/png,image/jpeg,image/webp" className="hidden" disabled={uploading}
                     onChange={async (e) => {
                       const f = e.target.files?.[0];
                       e.target.value = "";
                       if (!f) return;
                       setUploading(true);
                       try {
                         const up = await api.admin.uploadMedia(f);
                         setIconImage(up.file_id);
                         setIconUrl(URL.createObjectURL(f));
                       } catch { toast.error("Не удалось загрузить картинку"); }
                       finally { setUploading(false); }
                     }} />
            </label>
            {iconUrl && (
              <button className="press text-xs font-semibold text-cancel" onClick={() => { setIconImage(null); setIconUrl(null); }}>Убрать</button>
            )}
          </div>
          <p className="text-xs text-muted-foreground">
            Квадратная PNG 512×512 — картинка видна везде: в «Карьере», рейтинге и заявках. Без картинки — значок ниже.
          </p>
          <div className="flex flex-wrap gap-1.5">
            {ICONS.map((ic) => (
              <button key={ic} onClick={() => setIcon(ic)} className={cn("press grid size-10 place-items-center rounded-xl", icon === ic && !iconUrl ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground")}>
                <AchievementIcon icon={ic} className="size-5" />
              </button>
            ))}
          </div>
          <label className="flex items-center gap-2 text-sm"><Switch checked={secret} onCheckedChange={setSecret} /> Секретное (скрыто до получения)</label>
          <label className="flex items-center gap-2 text-sm"><Switch checked={unique} onCheckedChange={setUnique} /> Уникальное (не показывать до получения)</label>
          {(secret || unique) && (
            <p className="text-xs text-muted-foreground">
              {unique ? "Уникальное не показывается во вкладке «Достижения» вовсе, пока не получено — даже заглушки нет. "
                      : "Секретное показывается заглушкой «Секретное достижение», пока не получено. "}
              После получения открывается как обычное.
            </p>
          )}
          <select value={ctype} onChange={(e) => setCtype(e.target.value)} className="h-12 w-full rounded-2xl border-0 bg-muted px-4 outline-none">
            {Object.entries(conditions).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
          </select>
          {fields.map((f) => f.kind === "status" ? (
            <select key={f.key} value={params[f.key] ?? "BROKE"} onChange={(e) => setParams({ ...params, [f.key]: e.target.value })}
                    className="h-12 w-full rounded-2xl border-0 bg-muted px-4 outline-none">
              {LADDER_STATUSES.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
          ) : (
            <label key={f.key} className="flex items-center gap-2 text-sm text-muted-foreground">{f.label}
              <input inputMode="numeric" value={params[f.key] ?? ""} onChange={(e) => setParams({ ...params, [f.key]: e.target.value.replace(/[^\d]/g, "") })}
                     className="h-11 w-28 rounded-xl border-0 bg-muted px-3 text-center text-foreground tabular outline-none" />
            </label>
          ))}
          <label className="flex items-center gap-2 text-sm text-muted-foreground">Награда LP (необязательно)
            <input inputMode="numeric" value={rewardLp} onChange={(e) => setRewardLp(e.target.value.replace(/[^\d]/g, ""))}
                   className="h-11 w-28 rounded-xl border-0 bg-muted px-3 text-center text-foreground tabular outline-none" />
          </label>
          <Button className="press h-12 w-full rounded-2xl font-semibold" disabled={!!busy || !title.trim()} onClick={save}>
            {busy && <LoaderCircle className="animate-spin" />} Сохранить
          </Button>
          {ach && <p className="text-xs text-muted-foreground">Смена условия пересчитает прогресс невыданных; выданные сохранятся. История версий сохраняется.</p>}
        </div>
      </DrawerContent>
    </Drawer>
  );
}

function ManualIssue({ ach, people, onClose, reload }: { ach: Achievement; people: { id: number; name: string; status?: string; hidden?: boolean; account_state?: string }[]; onClose: () => void; reload: () => Promise<unknown> }) {
  const { busy, run } = useAction();
  const [uid, setUid] = useState<number | null>(null);
  const [reason, setReason] = useState("");
  const submit = async () => {
    if (!uid) return;
    try { await run("manual", (k) => api.admin.achievementManual(ach.id, uid, reason.trim(), k), "Заявка создана"); await reload(); onClose(); } catch { /* */ }
  };
  return (
    <Drawer open onOpenChange={(o) => !o && onClose()} repositionInputs={false}>
      <DrawerContent className="mx-auto max-h-[92dvh] max-w-2xl rounded-t-[24px] border-0 bg-card">
        <DrawerTitle className="sr-only">Выдать вручную</DrawerTitle>
        <DrawerDescription className="sr-only">Достижение с ручным условием</DrawerDescription>
        <div className="pb-safe space-y-3 overflow-y-auto px-5 pt-2">
          <h2 className="font-display text-xl font-semibold">Выдать «{ach.title}»</h2>
          <select value={uid ?? ""} onChange={(e) => setUid(e.target.value ? +e.target.value : null)} className="h-12 w-full rounded-2xl border-0 bg-muted px-4 outline-none">
            <option value="">Выберите сотрудника…</option>
            {people.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
          <textarea rows={2} value={reason} onChange={(e) => setReason(e.target.value.slice(0, 500))} placeholder="Основание (обязательно)"
                    className="w-full resize-none rounded-2xl border-0 bg-muted px-4 py-3 outline-none" />
          <Button className="press h-12 w-full rounded-2xl font-semibold" disabled={!!busy || !uid || !reason.trim()} onClick={submit}>
            {busy === "manual" && <LoaderCircle className="animate-spin" />} Создать заявку на выдачу
          </Button>
        </div>
      </DrawerContent>
    </Drawer>
  );
}
