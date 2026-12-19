"use client";

import { useState } from "react";
import { ChevronRight, LoaderCircle, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { api, type LpTemplate, type LpTx, type User } from "@/lib/api";
import { useAction, useLoad } from "@/lib/hooks";
import { tapHaptic } from "@/lib/telegram";
import { cn } from "@/lib/utils";
import { balanceOf, LpBalanceView, LpForm, StatusChip } from "../ladder/shared";

const PERIODS = [["week", "Неделя"], ["month", "Месяц"], ["all", "Всё время"]] as const;
const KIND_LABEL: Record<LpTx["kind"], string> = { award: "Начисление", deduct: "Списание", annul: "Аннулирование", manual: "Ручное" };

/** 01.12 LADDER «Карьера → LP»: the manual ledger, operations, annulment and the owner's templates
 * (docs/tz-ladder.md §6–7, §10). LP are not money — the financial ledger is separate. */
export function LpSection({ me, isOwner, onChanged }: { me: User; isOwner: boolean; onChanged: () => void }) {
  const { data: team } = useLoad(() => api.admin.team(), []);
  const people = (team?.items ?? []).filter((u) => u.status === "approved" && u.account_state !== "blocked");
  const [uid, setUid] = useState<number | null>(null);
  const [q, setQ] = useState("");
  const [period, setPeriod] = useState<"week" | "month" | "all">("all");
  const [showTemplates, setShowTemplates] = useState(false);
  const user = people.find((u) => u.id === uid) ?? null;
  const { data: journal, reload } = useLoad(() => uid ? api.admin.lpJournal(uid, period) : Promise.resolve(null), [uid, period]);
  // 18.12 (аудит): the templates load here so the button can carry their count without opening the block
  const tpl = useLoad(() => isOwner ? api.admin.lpTemplates() : Promise.resolve(null), [isOwner]);
  const { busy, run } = useAction();
  // 18.12 (аудит): a searchable picker instead of the native select — the same way as «Команда» and «Рассылка»
  const needle = q.trim().toLowerCase();
  const found = needle
    ? people.filter((u) => u.name.toLowerCase().includes(needle) || (u.username ?? "").toLowerCase().includes(needle))
    : people;

  const canAnnul = (tx: LpTx) => tx.status === "active" && tx.kind !== "annul" &&
    tx.category !== "Защищённый минимум статуса" &&
    (isOwner || me.role === "admin" || me.role === "trainer" || tx.created_by === me.telegram_id);
  const annul = async (tx: LpTx) => {
    try { await run(`annul-${tx.id}`, (k) => api.admin.lpAnnul(tx.id, null, k), "Операция аннулирована"); await reload(); onChanged(); } catch { /* */ }
  };

  return (
    <div className="space-y-4">
      <div className="rounded-2xl bg-card p-4 shadow-lift">
        <h2 className="font-semibold">LP — карьерные баллы</h2>
        <p className="mt-1 text-sm text-muted-foreground">
          Начисление и списание — только вручную. Защищённые LP несгораемы, списываются лишь бонусные.
          LP не деньги и не обмениваются на материальное.
        </p>
        {!user && (
          <div className="mt-3 space-y-2">
            <input value={q} onChange={(e) => setQ(e.target.value.slice(0, 40))} placeholder="Найти сотрудника…"
                   aria-label="Найти сотрудника" className="h-11 w-full rounded-2xl border-0 bg-muted px-4 text-sm outline-none focus:ring-2 focus:ring-ring/25" />
            <ul className="max-h-72 space-y-0.5 overflow-y-auto">
              {found.slice(0, 40).map((u) => (
                <li key={u.id}>
                  <button type="button" onClick={() => { tapHaptic(); setUid(u.id); setQ(""); }}
                          className="press flex min-h-11 w-full items-center justify-between gap-2 rounded-xl px-3 py-2 text-left text-sm font-semibold hover:bg-muted">
                    <span className="truncate">{u.name}</span>
                    <StatusChip status={u.ladder_status ?? "BROKE"} />
                  </button>
                </li>
              ))}
              {found.length === 0 && <li className="px-3 py-2 text-sm text-muted-foreground">Сотрудника с таким именем нет.</li>}
            </ul>
          </div>
        )}
      </div>

      {user && (
        <>
          <div className="row-in space-y-3 rounded-2xl bg-card p-4 shadow-lift">
            <div className="flex items-center justify-between gap-3">
              <p className="font-semibold">{user.name}</p>
              <span className="flex shrink-0 items-center gap-2">
                <StatusChip status={user.ladder_status ?? "BROKE"} />
                <button type="button" onClick={() => { tapHaptic(); setUid(null); }}
                        className="press inline-flex min-h-9 items-center rounded-lg px-2 text-xs font-semibold text-muted-foreground hover:text-foreground">
                  Сменить
                </button>
              </span>
            </div>
            <LpBalanceView lp={balanceOf(user.ladder_status, user.lp_total)} />
            <LpForm userId={user.id} onDone={async () => { await reload(); onChanged(); }} />
          </div>

          <div className="rounded-2xl bg-card p-4 shadow-lift">
            <div className="mb-3 grid grid-cols-3 gap-1 rounded-2xl bg-muted p-1">
              {PERIODS.map(([p, label]) => (
                <button key={p} onClick={() => setPeriod(p)} className={cn("press h-9 rounded-xl text-sm font-semibold", period === p ? "bg-card shadow-lift" : "text-muted-foreground")}>
                  {label}
                </button>
              ))}
            </div>
            {journal && (
              <div className="mb-3 grid grid-cols-3 gap-2 rounded-xl bg-muted/60 p-3 text-center text-sm">
                <div><p className="text-xs text-muted-foreground">Начислено</p><p className="font-semibold tabular text-go">+{journal.stats.awarded}</p></div>
                <div><p className="text-xs text-muted-foreground">Списано</p><p className="font-semibold tabular text-cancel">−{journal.stats.deducted}</p></div>
                <div><p className="text-xs text-muted-foreground">Итог</p><p className="font-semibold tabular">{journal.stats.net}</p></div>
              </div>
            )}
            <ul className="divide-y divide-border/70">
              {(journal?.items ?? []).map((tx) => (
                <li key={tx.id} className={cn("space-y-1 py-3 text-sm", tx.status === "annulled" && "opacity-50")}>
                  <div className="flex items-center justify-between gap-2">
                    <span className={cn("font-semibold tabular", tx.delta > 0 ? "text-go" : "text-cancel")}>
                      {tx.delta > 0 ? "+" : "−"}{Math.abs(tx.delta)} LP
                    </span>
                    <span className="text-xs text-muted-foreground">{KIND_LABEL[tx.kind]}{tx.status === "annulled" ? " · аннулирована" : ""}</span>
                  </div>
                  <p className="text-muted-foreground">{tx.category}{tx.reason ? ` · ${tx.reason}` : ""}</p>
                  <p className="text-xs text-muted-foreground">
                    {tx.created_at.slice(0, 16).replace("T", " ")}{tx.author_name ? ` · ${tx.author_name}` : ""} · баланс {tx.balance_after}
                  </p>
                  {canAnnul(tx) && (
                    <button className="press -mx-2 inline-flex min-h-9 items-center rounded-lg px-2 text-xs font-semibold text-cancel" disabled={!!busy} onClick={() => annul(tx)}>
                      {busy === `annul-${tx.id}` ? "Аннулирование…" : "Аннулировать"}
                    </button>
                  )}
                </li>
              ))}
              {journal && journal.items.length === 0 && <li className="py-3 text-sm text-muted-foreground">Операций за период нет.</li>}
            </ul>
          </div>
        </>
      )}

      {isOwner && (
        <div className="rounded-2xl bg-card shadow-lift">
          <button className="flex min-h-11 w-full items-center justify-between gap-2 p-4 text-left font-semibold" onClick={() => setShowTemplates(!showTemplates)}>
            <span>Шаблоны категорий{tpl.data ? ` · ${tpl.data.items.length}` : ""}</span>
            <ChevronRight className={cn("size-4 transition-transform", showTemplates && "rotate-90")} />
          </button>
          {showTemplates && <Templates data={tpl.data} reload={tpl.reload} />}
        </div>
      )}
    </div>
  );
}

function Templates({ data, reload }: { data: { items: LpTemplate[] } | null; reload: () => Promise<void> }) {
  const { busy, run } = useAction();
  const [kind, setKind] = useState<"award" | "deduct">("award");
  const [title, setTitle] = useState("");
  const [min, setMin] = useState(10);
  const [max, setMax] = useState(30);
  const [free, setFree] = useState(false);
  const items = data?.items ?? [];
  const create = async () => {
    try {
      await run("tpl-create", (k) => api.admin.lpTemplateCreate({ kind, title: title.trim(), min, max, free_form: free ? 1 : 0 }, k), "Категория создана");
      setTitle(""); await reload();
    } catch { /* */ }
  };
  const toggle = async (t: LpTemplate, on: boolean) => {
    try { await run(`tpl-${t.id}`, (k) => api.admin.lpTemplateUpdate(t.id, { enabled: on ? 1 : 0 }, k), on ? "Включена" : "Отключена"); await reload(); } catch { /* */ }
  };
  const remove = async (t: LpTemplate) => {
    try { await run(`del-${t.id}`, (k) => api.admin.lpTemplateDelete(t.id, k), "Категория удалена"); await reload(); } catch { /* */ }
  };
  return (
    <div className="space-y-3 border-t border-border/70 p-4">
      <ul className="space-y-2">
        {items.map((t) => (
          <li key={t.id} className="flex items-center gap-2 rounded-xl bg-muted/50 px-3 py-2 text-sm">
            <span className="min-w-0 flex-1">
              <span className="block font-medium">{t.title}</span>
              <span className="block text-xs text-muted-foreground">{t.kind === "award" ? "Начисление" : "Списание"} · {t.free_form ? "любое целое" : `${t.min}–${t.max}, кратно 10`}</span>
            </span>
            <Switch checked={!!t.enabled} disabled={!!busy} onCheckedChange={(v) => toggle(t, v)} />
            <button className="press text-cancel" disabled={!!busy} onClick={() => remove(t)} aria-label="Удалить"><Trash2 className="size-4" /></button>
          </li>
        ))}
      </ul>
      <div className="space-y-2 rounded-xl bg-muted/50 p-3">
        <p className="text-xs font-semibold text-muted-foreground">Новая категория</p>
        <div className="grid grid-cols-2 gap-1 rounded-2xl bg-muted p-1">
          {(["award", "deduct"] as const).map((k) => (
            <button key={k} onClick={() => setKind(k)} className={cn("press h-9 rounded-xl text-sm font-semibold", kind === k ? "bg-card shadow-lift" : "text-muted-foreground")}>
              {k === "award" ? "Начисление" : "Списание"}
            </button>
          ))}
        </div>
        <input value={title} onChange={(e) => setTitle(e.target.value.slice(0, 80))} placeholder="Название"
               className="h-11 w-full rounded-xl border-0 bg-muted px-3 text-sm outline-none" />
        <label className="flex items-center gap-2 text-sm"><Switch checked={free} onCheckedChange={setFree} /> «Прочее» — любое целое, свободная причина</label>
        {!free && (
          <div className="flex gap-2">
            <input type="number" min={1} value={min} onChange={(e) => setMin(Math.max(1, +e.target.value || 1))} className="h-11 w-full rounded-xl border-0 bg-muted px-3 text-sm outline-none" />
            <input type="number" min={1} value={max} onChange={(e) => setMax(Math.max(1, +e.target.value || 1))} className="h-11 w-full rounded-xl border-0 bg-muted px-3 text-sm outline-none" />
          </div>
        )}
        <Button className="press h-11 w-full rounded-xl font-semibold" disabled={!!busy || !title.trim()} onClick={create}>
          {busy === "tpl-create" && <LoaderCircle className="animate-spin" />} Создать
        </Button>
      </div>
    </div>
  );
}
