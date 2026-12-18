"use client";

import { useMemo, useState } from "react";
import {
  Ban, Camera, Check, ExternalLink, HandCoins, LoaderCircle, Pause, Pencil, Play, Plus, Power, Search,
  Trash2, UserMinus, UserPlus, X,
} from "lucide-react";
import { toast } from "sonner";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { api, type User } from "@/lib/api";
import {
  collectionsApi, type CollectionCategory, type CollectionKind, type CollectionLink, type CollectionListItem,
  type CollectionMode, type CollectionOwnerCard, type CollectionParticipant, type CollectionPayload,
} from "@/lib/collections-api";
import { rub } from "@/lib/format";
import { useAction, useLoad } from "@/lib/hooks";
import { compressImage } from "@/lib/image";
import { linkedEntry } from "@/lib/link";
import { tapHaptic } from "@/lib/telegram";
import { cn } from "@/lib/utils";
import {
  Back, Card, CATEGORY_TITLE, ColChip, ColImage, contributionSummary, digits, Empty, FIELD, FIELD_AREA, FilterStrip,
  fromDatetimeLocal, group, KIND_TITLE, Line, Loading, MODE_TITLE, PartChip, toDatetimeLocal, TotalsGrid, toTop, when,
} from "@/components/collections/col-ui";

/** «Сборы» (ТЗ 11.12 §13): закрытый раздел владельца в группе «Деньги» рядом с «Фондом» и «Подписками».
 * Ленивый кусок панели руководителя — First Load JS не растёт. */

type StatusFilter = "open" | "closed" | "cancelled" | "all";

interface FormState {
  title: string;
  description: string;
  mode: CollectionMode;
  kind: CollectionKind;
  goal: string;
  amount: string;
  recommended: boolean;
  allow_more: boolean;
  min_amount: string;
  max_amount: string;
  limit: string;
  organizer_id: number | null;
  approval: boolean;
  anonymous: boolean;
  show_participants: boolean;
  deadline_at: string;
  free_cancel_until: string;
  late_cancel: boolean;
  late_refund: boolean;
  cancel_refund: boolean;
  category: CollectionCategory | "";
  network_id: number | null;
  audience: number[];
  links: CollectionLink[];
  cover_file_id: string | null;
  cover_kind: "photo" | "video" | null;
}

const num = (s: string): number | null => {
  const d = digits(s);
  return d ? Number(d) : null;
};

function initialForm(c?: CollectionOwnerCard): FormState {
  if (!c) {
    return {
      title: "", description: "", mode: "voluntary", kind: "target", goal: "", amount: "",
      recommended: false, allow_more: false, min_amount: "", max_amount: "", limit: "",
      organizer_id: null, approval: false, anonymous: false, show_participants: true,
      deadline_at: "", free_cancel_until: "", late_cancel: false, late_refund: false, cancel_refund: true,
      category: "", network_id: null, audience: [], links: [], cover_file_id: null, cover_kind: null,
    };
  }
  return {
    title: c.title,
    description: c.description ?? "",
    mode: c.mode,
    kind: c.kind,
    goal: c.goal != null ? String(c.goal) : "",
    amount: c.amount != null ? String(c.amount) : "",
    recommended: !!c.recommended,
    allow_more: !!c.allow_more,
    min_amount: c.min_amount != null ? String(c.min_amount) : "",
    max_amount: c.max_amount != null ? String(c.max_amount) : "",
    limit: c.limit != null ? String(c.limit) : "",
    organizer_id: c.organizer_id,
    approval: !!c.approval,
    anonymous: !!c.anonymous,
    show_participants: !!c.show_participants,
    deadline_at: toDatetimeLocal(c.deadline_at),
    free_cancel_until: toDatetimeLocal(c.free_cancel_until),
    late_cancel: !!c.late_cancel,
    late_refund: !!c.late_refund,
    cancel_refund: !!c.cancel_refund,
    category: c.category ?? "",
    network_id: c.network_id,
    audience: c.audience ?? [],
    links: c.links ?? [],
    cover_file_id: c.cover_file_id,
    cover_kind: c.cover_kind,
  };
}

function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <div className="space-y-1.5">
      <label className="block text-sm font-medium">{label}</label>
      {children}
      {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
    </div>
  );
}

function ToggleRow({ title, hint, checked, onChange, disabled }: {
  title: string; hint?: string; checked: boolean; onChange: (v: boolean) => void; disabled?: boolean;
}) {
  return (
    <div className="flex items-start justify-between gap-3 py-1.5">
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium">{title}</p>
        {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
      </div>
      <Switch checked={checked} onCheckedChange={onChange} disabled={disabled} />
    </div>
  );
}

// ---------------------------------------------------------------- форма создания и редактирования

function CollectionForm({ initial, onBack, onSaved }: {
  initial?: CollectionOwnerCard; onBack: () => void; onSaved: (card: CollectionOwnerCard) => void;
}) {
  const [f, setF] = useState<FormState>(() => initialForm(initial));
  const [linkTitle, setLinkTitle] = useState("");
  const [linkUrl, setLinkUrl] = useState("");
  const [uploading, setUploading] = useState(false);
  const { busy, run } = useAction();
  const networks = useLoad(() => api.admin.networks(), []);
  const team = useLoad(() => api.admin.team(), []);
  const [peopleQ, setPeopleQ] = useState("");

  const set = <K extends keyof FormState>(k: K, v: FormState[K]) => setF((p) => ({ ...p, [k]: v }));

  const setMode = (m: CollectionMode) => {
    setF((p) => ({
      ...p,
      mode: m,
      kind: m === "paid_event" && p.kind === "free" ? "fixed" : p.kind,
    }));
  };

  const uploadCover = async (file: File | undefined) => {
    if (!file) return;
    setUploading(true);
    try {
      const blob = await compressImage(file);
      const res = await api.admin.uploadMedia(blob);
      setF((p) => ({ ...p, cover_file_id: res.file_id, cover_kind: "photo" }));
      toast.success("Обложка загружена");
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Не удалось загрузить обложку");
    } finally {
      setUploading(false);
    }
  };

  const addLink = () => {
    const t = linkTitle.trim(), u = linkUrl.trim();
    if (!t || !/^https?:\/\//i.test(u)) {
      toast.error("Укажите название и ссылку с http:// или https://");
      return;
    }
    if (f.links.length >= 10) {
      toast.error("Не больше 10 ссылок");
      return;
    }
    set("links", [...f.links, { title: t, url: u }]);
    setLinkTitle("");
    setLinkUrl("");
  };

  const submit = () => {
    const title = f.title.trim();
    if (!title) {
      toast.error("Укажите название сбора");
      return;
    }
    const payload: CollectionPayload = {
      title,
      description: f.description.trim() || null,
      mode: f.mode,
      kind: f.kind,
      goal: f.kind === "target" ? num(f.goal) : null,
      amount: f.kind === "fixed" ? num(f.amount) : null,
      recommended: f.kind === "fixed" ? f.recommended : false,
      allow_more: f.kind === "fixed" && !f.recommended ? f.allow_more : false,
      min_amount: f.kind === "fixed" && !f.recommended && !f.allow_more ? null : num(f.min_amount),
      max_amount: f.kind === "fixed" && !f.recommended && !f.allow_more ? null : num(f.max_amount),
      limit: num(f.limit),
      organizer_id: f.organizer_id,
      approval: f.approval,
      anonymous: f.anonymous,
      show_participants: f.show_participants,
      deadline_at: fromDatetimeLocal(f.deadline_at),
      free_cancel_until: fromDatetimeLocal(f.free_cancel_until),
      late_cancel: f.late_cancel,
      late_refund: f.late_cancel ? f.late_refund : false,
      cancel_refund: f.cancel_refund,
      category: f.category || null,
      network_id: f.audience.length > 0 ? null : f.network_id,
      audience: f.audience.length > 0 ? f.audience : null,
      links: f.links.length > 0 ? f.links : null,
      cover_file_id: f.cover_file_id,
      cover_kind: f.cover_file_id ? f.cover_kind : null,
    };
    void run("col-save", async (key) => {
      const card = initial
        ? await collectionsApi.patch(initial.id, payload, key)
        : await collectionsApi.create(payload, key);
      onSaved(card);
    }, initial ? "Сбор обновлён" : "Сбор создан");
  };

  const filteredTeam = useMemo(() => {
    const q = peopleQ.trim().toLowerCase();
    const list = team.data?.items ?? [];
    if (!q) return list.slice(0, 12);
    return list.filter((u) => `${u.first_name} ${u.last_name ?? ""} ${u.username ?? ""}`.toLowerCase().includes(q)).slice(0, 12);
  }, [team.data, peopleQ]);

  return (
    <div className="space-y-4">
      <Back onBack={onBack} label={initial ? "К сбору" : "К списку сборов"} />

      <Card title={initial ? "Редактировать сбор" : "Новый сбор"}>
        <div className="space-y-4">
          {initial && (
            <div className="rounded-2xl bg-wait-soft p-3.5 text-sm">
              Изменение условий (режим, тип, суммы, сроки или правила отмены) создаст версию v{initial.version + 1} только
              для будущих участников — уже согласившиеся останутся на своей версии.
            </div>
          )}

          <Field label="Название">
            <input value={f.title} onChange={(e) => set("title", e.target.value)} placeholder="Например, Поездка команды или Общий сбор" className={FIELD} />
          </Field>

          <Field label="Описание">
            <textarea rows={3} value={f.description} onChange={(e) => set("description", e.target.value)} placeholder="Зачем собираем, подробности" className={FIELD_AREA} />
          </Field>

          <Field label="Режим">
            <div className="grid grid-cols-2 gap-2">
              {(["voluntary", "paid_event"] as const).map((m) => (
                <button key={m} type="button" onClick={() => { tapHaptic(); setMode(m); }}
                        className={cn("press h-11 rounded-2xl px-3 text-sm font-semibold",
                                      f.mode === m ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground")}>
                  {MODE_TITLE[m]}
                </button>
              ))}
            </div>
          </Field>

          <Field label="Тип взноса">
            <div className="grid grid-cols-3 gap-2">
              {(["target", "fixed", "free"] as const).map((k) => {
                const blocked = f.mode === "paid_event" && k === "free";
                return (
                  <button key={k} type="button" disabled={blocked} onClick={() => { tapHaptic(); set("kind", k); }}
                          className={cn("press h-11 rounded-2xl px-2 text-xs font-semibold",
                                        f.kind === k ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground",
                                        blocked && "opacity-40")}>
                    {k === "target" ? "Целевой" : k === "fixed" ? "Фикс. или свой" : "Свободный"}
                  </button>
                );
              })}
            </div>
          </Field>

          {f.kind === "target" && (
            <Field label="Цель сбора, ₽">
              <input inputMode="numeric" value={f.goal ? group(digits(f.goal)) : ""}
                     onChange={(e) => set("goal", digits(e.target.value))} placeholder="Например, 30 000" className={FIELD} />
            </Field>
          )}

          {f.kind === "fixed" && (
            <>
              <Field label={f.recommended ? "Рекомендуемый взнос, ₽" : "Сумма взноса, ₽"}>
                <input inputMode="numeric" value={f.amount ? group(digits(f.amount)) : ""}
                       onChange={(e) => set("amount", digits(e.target.value))} placeholder="Например, 1 500" className={FIELD} />
              </Field>
              <ToggleRow title="Рекомендуемый взнос" hint="Участник сможет указать другую сумму в заданных границах"
                         checked={f.recommended} onChange={(v) => set("recommended", v)} />
              {!f.recommended && (
                <ToggleRow title="Можно внести больше" hint="Участник сможет указать сумму выше базовой"
                           checked={f.allow_more} onChange={(v) => set("allow_more", v)} />
              )}
            </>
          )}

          {(f.kind !== "fixed" || f.recommended || f.allow_more) && (
            <div className="grid grid-cols-2 gap-3">
              <Field label="Минимум, ₽">
                <input inputMode="numeric" value={f.min_amount ? group(digits(f.min_amount)) : ""}
                       onChange={(e) => set("min_amount", digits(e.target.value))} placeholder="Не обяз." className={FIELD} />
              </Field>
              <Field label="Максимум, ₽">
                <input inputMode="numeric" value={f.max_amount ? group(digits(f.max_amount)) : ""}
                       onChange={(e) => set("max_amount", digits(e.target.value))} placeholder="Не обяз." className={FIELD} />
              </Field>
            </div>
          )}

          <Field label="Лимит участников">
            <input inputMode="numeric" value={f.limit ? group(digits(f.limit)) : ""}
                   onChange={(e) => set("limit", digits(e.target.value))} placeholder="Без лимита" className={FIELD} />
          </Field>

          <Field label="Срок сбора">
            <input type="datetime-local" value={f.deadline_at} onChange={(e) => set("deadline_at", e.target.value)} className={cn(FIELD, "min-w-0")} />
          </Field>

          <Field label="Бесплатная отмена до" hint="Пусто — выйти без последствий можно, пока сбор идёт">
            <input type="datetime-local" value={f.free_cancel_until} onChange={(e) => set("free_cancel_until", e.target.value)} className={cn(FIELD, "min-w-0")} />
          </Field>

          <div className="space-y-1 border-t border-border/60 pt-3">
            <ToggleRow title="Нужно одобрение заявки" hint="Самостоятельная запись создаёт заявку без обязательства"
                       checked={f.approval} onChange={(v) => set("approval", v)} />
            <ToggleRow title="Анонимный сбор" hint="Участники не видят, кто и сколько внёс"
                       checked={f.anonymous} onChange={(v) => set("anonymous", v)} />
            <ToggleRow title="Показывать список участников" hint="В карточке сотрудника (если сбор не анонимный)"
                       checked={f.show_participants} onChange={(v) => set("show_participants", v)} />
            <ToggleRow title="Можно выйти после срока бесплатной отмены"
                       checked={f.late_cancel} onChange={(v) => set("late_cancel", v)} />
            {f.late_cancel && (
              <ToggleRow title="Возвращать удержанное при позднем выходе"
                         checked={f.late_refund} onChange={(v) => set("late_refund", v)} />
            )}
            <ToggleRow title="Возвращать удержанное при отмене сбора организатором"
                       checked={f.cancel_refund} onChange={(v) => set("cancel_refund", v)} />
          </div>

          <Field label="Бюджет фонда (видит только владелец)" hint="Если выбран — взнос целиком пойдёт в этот бюджет, минуя проценты распределения">
            <div className="grid grid-cols-2 gap-2">
              {([
                ["", "По процентам"],
                ["ops", CATEGORY_TITLE.ops],
                ["team", CATEGORY_TITLE.team],
                ["reserve", CATEGORY_TITLE.reserve],
              ] as const).map(([val, label]) => (
                <button key={val || "split"} type="button" onClick={() => set("category", val)}
                        className={cn("press h-10 rounded-2xl px-3 text-xs font-semibold",
                                      f.category === val ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground")}>
                  {label}
                </button>
              ))}
            </div>
          </Field>

          <Field label="Для кого">
            <div className="flex flex-wrap gap-1.5">
              <button type="button" onClick={() => setF((p) => ({ ...p, network_id: null, audience: [] }))}
                      className={cn("press h-9 rounded-full px-3.5 text-xs font-semibold",
                                    f.network_id === null && f.audience.length === 0 ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground")}>
                Вся команда
              </button>
              {(networks.data?.items ?? []).map((n) => (
                <button key={n.id} type="button" onClick={() => setF((p) => ({ ...p, network_id: n.id, audience: [] }))}
                        className={cn("press h-9 rounded-full px-3.5 text-xs font-semibold",
                                      f.network_id === n.id ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground")}>
                  Сеть «{n.name}»
                </button>
              ))}
            </div>
            <p className="mt-2 text-xs text-muted-foreground">Или выберите конкретных людей ({f.audience.length}):</p>
            <input value={peopleQ} onChange={(e) => setPeopleQ(e.target.value)} placeholder="Поиск сотрудника…" className={cn(FIELD, "mt-1 h-10 text-sm")} />
            <div className="mt-1.5 flex flex-wrap gap-1.5">
              {filteredTeam.map((u) => {
                const picked = f.audience.includes(u.id);
                return (
                  <button key={u.id} type="button"
                          onClick={() => set("audience", picked ? f.audience.filter((x) => x !== u.id) : [...f.audience, u.id])}
                          className={cn("press h-8 rounded-full px-3 text-xs font-medium",
                                        picked ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground")}>
                    {u.first_name} {u.last_name ?? ""}
                  </button>
                );
              })}
            </div>
          </Field>

          <Field label="Обложка">
            <div className="flex items-center gap-2">
              <label className="press flex h-11 cursor-pointer items-center gap-2 rounded-2xl bg-muted px-4 text-sm font-semibold hover:bg-muted/80">
                {uploading ? <LoaderCircle className="size-4 animate-spin" /> : <Camera className="size-4" />}
                {f.cover_file_id ? "Заменить фото" : "Загрузить фото"}
                <input type="file" accept="image/*" className="hidden" onChange={(e) => void uploadCover(e.target.files?.[0])} />
              </label>
              {f.cover_file_id && (
                <Button type="button" variant="ghost" size="sm" onClick={() => setF((p) => ({ ...p, cover_file_id: null, cover_kind: null }))}>
                  <X className="size-4" /> Убрать
                </Button>
              )}
            </div>
          </Field>

          <Field label="Ссылки и материалы">
            <div className="space-y-2">
              {f.links.map((l, idx) => (
                <div key={idx} className="flex items-center justify-between gap-2 rounded-xl bg-muted/60 px-3 py-2 text-sm">
                  <span className="truncate">{l.title}</span>
                  <button type="button" onClick={() => set("links", f.links.filter((_, i) => i !== idx))} aria-label="Удалить ссылку">
                    <X className="size-4 text-muted-foreground" />
                  </button>
                </div>
              ))}
              <div className="grid grid-cols-2 gap-2">
                <input value={linkTitle} onChange={(e) => setLinkTitle(e.target.value)} placeholder="Название" className={cn(FIELD, "h-10 text-sm")} />
                <input value={linkUrl} onChange={(e) => setLinkUrl(e.target.value)} placeholder="https://…" className={cn(FIELD, "h-10 text-sm")} />
              </div>
              <Button type="button" variant="secondary" size="sm" onClick={addLink}><Plus className="size-4" /> Добавить ссылку</Button>
            </div>
          </Field>

          <Button className="press h-12 w-full rounded-2xl" disabled={!!busy} onClick={submit}>
            {busy ? <LoaderCircle className="size-4 animate-spin" /> : <Check className="size-4" />}
            {initial ? "Сохранить изменения" : "Создать сбор"}
          </Button>
        </div>
      </Card>
    </div>
  );
}

// ---------------------------------------------------------------- карточка сбора владельца

function CollectionDetail({ entry, onBack, onChanged, onEdit }: {
  entry: number; onBack: () => void; onChanged: () => Promise<void>; onEdit: (c: CollectionOwnerCard) => void;
}) {
  const [v, setV] = useState(0);
  const card = useLoad(() => collectionsApi.get(entry), [entry, v]);
  const team = useLoad(() => api.admin.team(), []);
  const { busy, run } = useAction();

  const [inviteOpen, setInviteOpen] = useState(false);
  const [inviteQ, setInviteQ] = useState("");
  const [inviteAmt, setInviteAmt] = useState("");
  const [closeOpen, setCloseOpen] = useState(false);
  const [closeComment, setCloseComment] = useState("");
  const [annulOpen, setAnnulOpen] = useState(false);
  const [annulReason, setAnnulReason] = useState("");
  const [removeTarget, setRemoveTarget] = useState<CollectionParticipant | null>(null);
  const [removeReason, setRemoveReason] = useState("");
  const [removeRefund, setRemoveRefund] = useState(true);

  const participants = card.data?.participants;
  const existingIds = useMemo(
    () => new Set((participants ?? []).filter((p) => p.status !== "declined" && p.status !== "left" && p.status !== "removed").map((p) => p.user_id)),
    [participants],
  );
  const candidates = useMemo(() => {
    const q = inviteQ.trim().toLowerCase();
    return (team.data?.items ?? [])
      .filter((u: User) => !existingIds.has(u.id))
      .filter((u: User) => !q || `${u.first_name} ${u.last_name ?? ""} ${u.username ?? ""}`.toLowerCase().includes(q))
      .slice(0, 10);
  }, [team.data, existingIds, inviteQ]);

  const c = card.data;
  if (!c) {
    return (
      <div className="space-y-4">
        <Back onBack={onBack} label="К списку сборов" />
        <Loading />
      </div>
    );
  }

  const reload = async () => {
    setV((x) => x + 1);
    await onChanged();
  };

  const editable = c.status === "open" || c.status === "paused";
  const requested = c.participants.filter((p) => p.status === "requested");
  const joined = c.participants.filter((p) => p.status === "joined");
  const invited = c.participants.filter((p) => p.status === "invited");
  const others = c.participants.filter((p) => p.status === "declined" || p.status === "left" || p.status === "removed");

  const addPhoto = async (file: File | undefined) => {
    if (!file) return;
    await run("col-photo", async (key) => {
      const blob = await compressImage(file);
      await collectionsApi.uploadMedia(c.id, blob, key);
      await reload();
    }, "Фото добавлено");
  };

  const removePhoto = (idx: number) => {
    void run("col-photo-del", async () => {
      await collectionsApi.deleteMedia(c.id, idx);
      await reload();
    }, "Фото удалено");
  };

  return (
    <div className="space-y-4">
      <Back onBack={onBack} label="К списку сборов" />

      <section className="rounded-3xl bg-hero p-5 text-hero-foreground shadow-lift-strong">
        {/* 18.12 (аудит): статус — семантическим цветом, вид — контуром, тип взноса — в подписи рядом с целью */}
        <div className="flex flex-wrap items-center gap-2">
          <ColChip status={c.status} />
          <span className="rounded-full border border-white/25 px-2.5 py-0.5 text-[11px] font-semibold text-hero-muted">{MODE_TITLE[c.mode]}</span>
          <span className="rounded-full bg-white/10 px-2 py-0.5 text-[11px] font-semibold opacity-80">v{c.version}</span>
        </div>
        <h3 className="mt-2 font-display text-2xl font-semibold">{c.title}</h3>
        <p className="mt-1 text-sm text-hero-muted">
          {c.kind === "free" ? "Свободный взнос" : `${KIND_TITLE[c.kind]} · ${contributionSummary(c)}`}
          {c.deadline_at ? ` · до ${when(c.deadline_at, true)}` : ""}
          {c.organizer_name ? ` · орг. ${c.organizer_name}` : ""}
        </p>
        <div className="mt-4 rounded-2xl bg-white/10 p-4">
          <TotalsGrid totals={c.totals} goal={c.goal} onDark />
        </div>
      </section>

      {editable && (
        <div className="grid grid-cols-2 gap-2">
          <Button variant="secondary" className="press h-11 rounded-2xl" disabled={!!busy}
                  onClick={() => { tapHaptic(); onEdit(c); }}>
            <Pencil className="size-4" /> Изменить
          </Button>
          {c.status === "open" ? (
            <Button variant="secondary" className="press h-11 rounded-2xl" disabled={!!busy}
                    onClick={() => { tapHaptic(); setInviteOpen(true); }}>
              <UserPlus className="size-4" /> Пригласить
            </Button>
          ) : (
            <Button variant="secondary" className="press h-11 rounded-2xl" disabled={!!busy}
                    onClick={() => void run("col-status", async (key) => {
                      await collectionsApi.setStatus(c.id, "resume", key);
                      await reload();
                    }, "Сбор возобновлён")}>
              <Play className="size-4" /> Возобновить
            </Button>
          )}
          {c.status === "paused" ? (
            <Button variant="secondary" className="press h-11 rounded-2xl" disabled={!!busy}
                    onClick={() => void run("col-status", async (key) => {
                      await collectionsApi.setStatus(c.id, "resume", key);
                      await reload();
                    }, "Сбор возобновлён")}>
              <Play className="size-4" /> Возобновить
            </Button>
          ) : (
            <Button variant="secondary" className="press h-11 rounded-2xl" disabled={!!busy}
                    onClick={() => void run("col-status", async (key) => {
                      await collectionsApi.setStatus(c.id, "pause", key);
                      await reload();
                    }, "Сбор на паузе")}>
              <Pause className="size-4" /> Пауза
            </Button>
          )}
          <Button variant="secondary" className="press h-11 rounded-2xl" disabled={!!busy}
                  onClick={() => { tapHaptic(); setCloseOpen(true); }}>
            <Check className="size-4" /> Закрыть
          </Button>
          <Button variant="ghost" className="press col-span-2 h-11 rounded-2xl text-cancel" disabled={!!busy}
                  onClick={() => { tapHaptic(); setAnnulOpen(true); }}>
            <Ban className="size-4" /> Отменить сбор
          </Button>
        </div>
      )}

      <Card title="Параметры и условия">
        <Line label="Бюджет фонда">{c.category ? CATEGORY_TITLE[c.category] : "По процентам распределения"}</Line>
        <Line label="Лимит участников">{c.limit != null ? `${c.limit}` : "Без лимита"}</Line>
        <Line label="Срок сбора">{c.deadline_at ? when(c.deadline_at, true) : "Без срока"}</Line>
        <Line label="Бесплатная отмена">{c.free_cancel_until ? `до ${when(c.free_cancel_until, true)}` : "Пока сбор идёт"}</Line>
        <Line label="Поздний выход">
          {c.late_cancel ? (c.late_refund ? "Разрешён, с возвратом" : "Разрешён, без возврата") : "Запрещён"}
        </Line>
        <Line label="При отмене организатором">{c.cancel_refund ? "Удержанное возвращается" : "Без возврата"}</Line>
        <Line label="Одобрение заявок">{c.approval ? "Требуется" : "Не требуется"}</Line>
        <Line label="Видимость участников">
          {c.anonymous ? "Анонимный сбор" : c.show_participants ? "Список виден участникам" : "Скрыт от участников"}
        </Line>
        {c.description_html && (
          <div className="mt-3 border-t border-border/60 pt-3 text-sm text-muted-foreground"
               dangerouslySetInnerHTML={{ __html: c.description_html }} />
        )}
      </Card>

      <Card title={`Фотографии (${c.media.length})`}
            aside={editable && c.media.length < 10 ? (
              <label className="press flex cursor-pointer items-center gap-1 text-sm font-semibold text-primary">
                <Camera className="size-4" /> Добавить
                <input type="file" accept="image/*" className="hidden" onChange={(e) => void addPhoto(e.target.files?.[0])} />
              </label>
            ) : undefined}>
        {c.media.length === 0 ? (
          <p className="text-sm text-muted-foreground">Фотографии не добавлены.</p>
        ) : (
          <div className="grid grid-cols-3 gap-2">
            {c.media.map((u, idx) => (
              <div key={u} className="relative">
                <ColImage url={u} label={`Фото ${idx + 1}`} className="aspect-square w-full" />
                {editable && (
                  <button onClick={() => removePhoto(idx)} aria-label="Удалить фото"
                          className="press absolute top-1 right-1 grid size-7 place-items-center rounded-full bg-black/65 text-white">
                    <Trash2 className="size-3.5" />
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
      </Card>

      {c.links.length > 0 && (
        <Card title="Ссылки" flush>
          <ul className="divide-y border-t border-border/60">
            {c.links.map((l, i) => (
              <li key={i}>
                <a href={l.url} target="_blank" rel="noopener noreferrer"
                   className="press flex items-center justify-between gap-3 px-5 py-3 text-sm font-medium text-primary">
                  <span className="truncate">{l.title}</span>
                  <ExternalLink className="size-4 shrink-0" />
                </a>
              </li>
            ))}
          </ul>
        </Card>
      )}

      {requested.length > 0 && (
        <Card title={`Ждут одобрения (${requested.length})`} flush>
          <ul className="divide-y border-t border-border/60">
            {requested.map((p) => (
              <li key={p.id} className="space-y-2 px-5 py-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold">{p.name}</span>
                  <span className="font-semibold tabular">{rub(p.promised)}</span>
                </div>
                <div className="flex gap-2">
                  <Button size="sm" className="press h-9 flex-1 rounded-xl" disabled={!!busy}
                          onClick={() => void run("col-approve", async (key) => { await collectionsApi.approve(c.id, p.id, key); await reload(); }, "Заявка одобрена")}>
                    <Check className="size-4" /> Одобрить
                  </Button>
                  <Button size="sm" variant="secondary" className="press h-9 flex-1 rounded-xl text-cancel" disabled={!!busy}
                          onClick={() => void run("col-decline", async (key) => { await collectionsApi.decline(c.id, p.id, null, key); await reload(); }, "Заявка отклонена")}>
                    <X className="size-4" /> Отклонить
                  </Button>
                </div>
              </li>
            ))}
          </ul>
        </Card>
      )}

      <Card title={`Участвуют (${joined.length})`} flush>
        {joined.length === 0 ? (
          <p className="px-5 pb-5 text-sm text-muted-foreground">Пока никто не подтвердил участие.</p>
        ) : (
          <ul className="divide-y border-t border-border/60">
            {joined.map((p) => (
              <li key={p.id} className="space-y-1.5 px-5 py-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold">{p.name}</span>
                  {editable && (
                    <button onClick={() => { setRemoveTarget(p); setRemoveReason(""); setRemoveRefund(true); }}
                            className="press inline-flex items-center gap-1 rounded-lg px-2 py-1 text-xs font-semibold text-cancel hover:bg-cancel/10">
                      <UserMinus className="size-3.5" /> Исключить
                    </button>
                  )}
                </div>
                <p className="text-xs text-muted-foreground tabular">
                  Обещано {rub(p.promised)} · внесено <span className="font-semibold text-go">{rub(p.paid)}</span>
                  {p.left > 0 ? <> · остаток <span className="font-semibold text-wait">{rub(p.left)}</span></> : ""}
                  {p.refunded > 0 ? <> · возврат {rub(p.refunded)}</> : ""}
                </p>
              </li>
            ))}
          </ul>
        )}
      </Card>

      {invited.length > 0 && (
        <Card title={`Приглашены (${invited.length})`} flush>
          <ul className="divide-y border-t border-border/60">
            {invited.map((p) => (
              <li key={p.id} className="flex items-center justify-between gap-2 px-5 py-3 text-sm">
                <div className="min-w-0">
                  <p className="truncate font-medium">{p.name}</p>
                  <p className="text-xs text-muted-foreground">{p.amount != null ? `Предложено ${rub(p.amount)}` : "Без суммы"}</p>
                </div>
                {editable && (
                  <Button size="sm" variant="ghost" className="text-cancel" disabled={!!busy}
                          onClick={() => void run("col-uninvite", async (key) => { await collectionsApi.decline(c.id, p.id, null, key); await reload(); }, "Приглашение снято")}>
                    Снять
                  </Button>
                )}
              </li>
            ))}
          </ul>
        </Card>
      )}

      {others.length > 0 && (
        <Card title={`Выбыли и отказались (${others.length})`} flush>
          <ul className="divide-y border-t border-border/60">
            {others.map((p) => (
              <li key={p.id} className="flex items-center justify-between gap-2 px-5 py-2.5 text-sm">
                <div className="min-w-0">
                  <p className="truncate font-medium">{p.name}</p>
                  {p.reason && <p className="truncate text-xs text-muted-foreground">{p.reason}</p>}
                </div>
                <PartChip status={p.status} />
              </li>
            ))}
          </ul>
        </Card>
      )}

      {c.history.length > 0 && (
        <Card title="История сбора" flush>
          <ul className="divide-y border-t border-border/60">
            {[...c.history].reverse().map((h) => (
              <li key={h.id} className="px-5 py-2.5 text-sm">
                <p>{h.text}</p>
                <p className="text-xs text-muted-foreground">{when(h.created_at, true)}</p>
              </li>
            ))}
          </ul>
        </Card>
      )}

      <AlertDialog open={inviteOpen} onOpenChange={setInviteOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Пригласить участника</AlertDialogTitle>
            <AlertDialogDescription>
              Приглашение не создаёт обязательства — человек сам подтвердит согласие в приложении.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <div className="space-y-3">
            <input value={inviteQ} onChange={(e) => setInviteQ(e.target.value)} placeholder="Поиск сотрудника…" className={FIELD} />
            <div className="flex flex-wrap gap-1.5">
              {candidates.map((u) => (
                <button key={u.id} type="button" disabled={!!busy}
                        onClick={() => {
                          const amt = c.kind === "fixed" && !c.recommended ? c.amount : num(inviteAmt);
                          void run("col-invite", async (key) => {
                            await collectionsApi.invite(c.id, u.id, amt, key);
                            setInviteOpen(false);
                            setInviteQ("");
                            setInviteAmt("");
                            await reload();
                          }, "Приглашение отправлено");
                        }}
                        className="press h-9 rounded-full bg-muted px-3 text-xs font-semibold hover:bg-primary hover:text-primary-foreground">
                  {u.first_name} {u.last_name ?? ""}
                </button>
              ))}
            </div>
            {c.kind !== "fixed" || c.recommended ? (
              <div className="space-y-1">
                <label className="text-xs text-muted-foreground">Предлагаемая сумма, ₽ (необязательно)</label>
                <input inputMode="numeric" value={inviteAmt ? group(digits(inviteAmt)) : ""}
                       onChange={(e) => setInviteAmt(digits(e.target.value))} placeholder="Например, 1 000" className={FIELD} />
              </div>
            ) : null}
          </div>
          <AlertDialogFooter>
            <AlertDialogCancel>Закрыть</AlertDialogCancel>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog open={closeOpen} onOpenChange={setCloseOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Закрыть сбор досрочно?</AlertDialogTitle>
            <AlertDialogDescription>
              Новые участия будут закрыты, нерешённые заявки отклонены. Участникам с остатком удержится остаток из ближайшей выплаты.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <input value={closeComment} onChange={(e) => setCloseComment(e.target.value)} placeholder="Комментарий (необязательно)" className={FIELD} />
          <AlertDialogFooter>
            <AlertDialogCancel disabled={!!busy}>Отмена</AlertDialogCancel>
            <AlertDialogAction disabled={!!busy} onClick={(e) => {
              e.preventDefault();
              void run("col-close", async (key) => {
                await collectionsApi.close(c.id, closeComment.trim() || null, key);
                setCloseOpen(false);
                await reload();
              }, "Сбор закрыт");
            }}>
              Закрыть сбор
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog open={annulOpen} onOpenChange={setAnnulOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Отменить сбор?</AlertDialogTitle>
            <AlertDialogDescription>
              Все обязательства будут сняты. {c.cancel_refund
                ? "Уже удержанные суммы вернутся участникам бонусом в ближайшей выплате."
                : "По условиям сбора удержанные суммы не возвращаются."}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <input value={annulReason} onChange={(e) => setAnnulReason(e.target.value)} placeholder="Причина отмены (обязательно)" className={FIELD} />
          <AlertDialogFooter>
            <AlertDialogCancel disabled={!!busy}>Назад</AlertDialogCancel>
            <AlertDialogAction disabled={!!busy || !annulReason.trim()} onClick={(e) => {
              e.preventDefault();
              void run("col-annul", async (key) => {
                await collectionsApi.annul(c.id, annulReason.trim(), key);
                setAnnulOpen(false);
                await reload();
              }, "Сбор отменён");
            }}>
              Отменить сбор
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog open={!!removeTarget} onOpenChange={(o) => !o && setRemoveTarget(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Исключить {removeTarget?.name}?</AlertDialogTitle>
            <AlertDialogDescription>Обязательство участника будет снято.</AlertDialogDescription>
          </AlertDialogHeader>
          <div className="space-y-3">
            <input value={removeReason} onChange={(e) => setRemoveReason(e.target.value)} placeholder="Причина (обязательно)" className={FIELD} />
            <div className="flex items-center justify-between gap-3">
              <span className="text-sm">Вернуть удержанное ({rub(removeTarget?.paid ?? 0)})</span>
              <Switch checked={removeRefund} onCheckedChange={setRemoveRefund} />
            </div>
          </div>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={!!busy}>Отмена</AlertDialogCancel>
            <AlertDialogAction disabled={!!busy || !removeReason.trim()} onClick={(e) => {
              e.preventDefault();
              if (!removeTarget) return;
              void run("col-remove", async (key) => {
                await collectionsApi.remove(c.id, removeTarget.id, removeReason.trim(), removeRefund, key);
                setRemoveTarget(null);
                await reload();
              }, "Участник исключён");
            }}>
              Исключить
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

// ---------------------------------------------------------------- главный экран раздела

export function CollectionsSection({ onOpenFund }: { onOpenFund?: () => void }) {
  const [v, setV] = useState(0);
  const [status, setStatus] = useState<StatusFilter>("open");
  const [q, setQ] = useState("");
  const [debouncedQ, setDebouncedQ] = useState("");
  const [openId, setOpenId] = useState<number | null>(() => linkedEntry("collections"));
  const [editing, setEditing] = useState<CollectionOwnerCard | "new" | null>(null);
  const [creating, setCreating] = useState(false);

  const list = useLoad(
    () => collectionsApi.list({ status: status === "all" ? undefined : status, q: debouncedQ || undefined }),
    [v, status, debouncedQ],
  );

  const onSearch = (val: string) => {
    setQ(val);
    setDebouncedQ(val.trim());
  };

  if (creating) {
    return (
      <CollectionForm
        onBack={() => setCreating(false)}
        onSaved={(card) => {
          setCreating(false);
          setOpenId(card.id);
          setV((x) => x + 1);
          toTop();
        }}
      />
    );
  }

  if (editing && editing !== "new") {
    return (
      <CollectionForm
        initial={editing}
        onBack={() => setEditing(null)}
        onSaved={(card) => {
          setEditing(null);
          setOpenId(card.id);
          setV((x) => x + 1);
          toTop();
        }}
      />
    );
  }

  if (openId != null) {
    return (
      <CollectionDetail
        entry={openId}
        onBack={() => { setOpenId(null); setV((x) => x + 1); toTop(); }}
        onChanged={async () => { setV((x) => x + 1); }}
        onEdit={(c) => setEditing(c)}
      />
    );
  }

  const items = list.data?.items ?? [];
  const enabled = list.data?.enabled ?? true;

  const openNew = () => {
    tapHaptic();
    if (!enabled) {
      toast.error("Включите финансовую систему и модуль «Сборы» в настройках фонда");
      return;
    }
    setCreating(true);
    toTop();
  };

  return (
    <div className="space-y-4">
      <section className="rounded-3xl bg-hero p-5 text-hero-foreground shadow-lift-strong">
        {/* 18.12 (аудит): on a phone the button goes under the description — beside the wrapped title
            «Создать» touched the last letter */}
        <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
          <div className="min-w-0">
            <h2 className="font-display text-2xl font-semibold">Командные сборы</h2>
            <p className="mt-1 text-sm text-hero-muted">
              Добровольные сборы и платные мероприятия. Согласие в приложении создаёт вычет и удерживается из выплаты без минуса.
            </p>
          </div>
          <Button className="press h-11 shrink-0 self-start rounded-2xl bg-white px-4 font-semibold text-hero hover:bg-white/90"
                  onClick={openNew}>
            <Plus className="size-4" /> Создать
          </Button>
        </div>
      </section>

      {list.data && !enabled && (
        <section className="flex items-start gap-3 rounded-3xl bg-wait-soft p-4">
          <Power className="mt-0.5 size-5 shrink-0 text-wait" />
          <div className="min-w-0 flex-1">
            <p className="font-semibold text-wait">Сборы выключены</p>
            <p className="mt-0.5 text-sm text-muted-foreground">
              Новые сборы создавать нельзя, пока в настройках фонда не включены финансовая система и модуль «Командные сборы».
            </p>
            {onOpenFund && (
              <button onClick={onOpenFund} className="press mt-2 text-sm font-semibold text-wait underline underline-offset-4">
                Открыть настройки фонда
              </button>
            )}
          </div>
        </section>
      )}

      <div className="relative">
        <Search className="pointer-events-none absolute top-1/2 left-4 size-4 -translate-y-1/2 text-muted-foreground" />
        <input value={q} onChange={(e) => onSearch(e.target.value)} placeholder="Поиск по названию сбора…"
               className={cn(FIELD, "bg-card pl-10 shadow-lift")} />
      </div>

      <FilterStrip<StatusFilter>
        value={status}
        onChange={(s) => { tapHaptic(); setStatus(s); }}
        options={[
          { id: "open", label: "Идут и пауза" },
          { id: "closed", label: "Закрытые" },
          { id: "cancelled", label: "Отменённые" },
          { id: "all", label: "Все" },
        ]}
      />

      {!list.data ? <Loading /> : items.length === 0 ? (
        <Empty>
          {debouncedQ
            ? "По этому запросу сборов не найдено."
            : status === "open"
              ? "Активных сборов пока нет. Нажмите «Создать», чтобы открыть первый сбор."
              : "Сборов в этой категории нет."}
        </Empty>
      ) : (
        <Card title={`Сборы (${items.length})`} flush>
          <ul className="divide-y border-t border-border/60">
            {items.map((c: CollectionListItem) => (
              <li key={c.id}>
                <button onClick={() => { tapHaptic(); setOpenId(c.id); toTop(); }}
                        className="press w-full px-5 py-3.5 text-left hover:bg-muted/40">
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <ColChip status={c.status} />
                        <span className="text-xs text-muted-foreground">{MODE_TITLE[c.mode]}</span>
                        <span className="text-xs text-muted-foreground">· v{c.version}</span>
                      </div>
                      <p className="font-semibold leading-snug">{c.title}</p>
                      <p className="text-xs text-muted-foreground tabular">
                        {c.goal ? `Цель ${rub(c.goal)} · ` : ""}
                        подтверждено {rub(c.totals.confirmed)} · получено {rub(c.totals.received)}
                        {c.totals.expected > 0 ? ` · ожидается ${rub(c.totals.expected)}` : ""}
                      </p>
                    </div>
                    <HandCoins className="mt-1 size-4 shrink-0 text-muted-foreground" />
                  </div>
                </button>
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  );
}
