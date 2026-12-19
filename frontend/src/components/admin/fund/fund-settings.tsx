"use client";

import { useState } from "react";
import { Archive, LoaderCircle, Pencil, Plus } from "lucide-react";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { fund, type FundCategory, type FundSource, type FundSplit } from "@/lib/fund-api";
import { rub } from "@/lib/format";

import { useAction, useLoad } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import {
  Bar, Card, CATEGORY_DOT, digits, FIELD, group, Loading, Progress, when,
} from "./fund-ui";
import { accrues, FundModules, missingModules, MODULES, moduleNames } from "./fund-modules";

/** «Настройки» of the fund: the main switch, the modules and how the automatic sources are counted, how the
 * income is split, the goals and thresholds, the sources of top-ups. Every change goes to the audit with the old
 * and the new value. */

const CATEGORIES: FundCategory[] = ["ops", "team", "reserve"];

/** The sources the owner tops the fund up with by hand. */
const LIVE_KINDS = ["manual", "custom"];
const KIND_TITLE: Record<string, string> = { manual: "вносите руками", custom: "свой источник" };

/** The automatic sources — their accruals are made by the reconciliation, the owner sets the share or the sum. */
const AUTO_KINDS = ["lazy_tax", "company_fine", "referral", "collection", "subscription"];
const AUTO_NOTE: Record<string, string> = {
  lazy_tax: "Процент от суммы налога на лень",
  company_fine: "Процент от дополнительной части штрафа",
  referral: "Сумма за подтверждённый этап стажировки",
  collection: "Процент от удержанного взноса",
  subscription: "Процент от оплаченного периода — по умолчанию для новых подписок",
};
const sourceValue = (x: FundSource) => (x.percent != null ? `${x.percent} %` : x.fixed_amount != null ? rub(x.fixed_amount) : "—");

/** Ops / team / reserve: three numbers that always make a hundred. */
function SplitCard({ current, history, enabled, onChanged }: {
  current: FundSplit; history: FundSplit[]; enabled: boolean; onChanged: () => Promise<void>;
}) {
  const [ops, setOps] = useState(String(current.ops_pct));
  const [team, setTeam] = useState(String(current.team_pct));
  const [reserve, setReserve] = useState(String(current.reserve_pct));
  const [note, setNote] = useState("");
  const { busy, run } = useAction();
  const values = { ops: Number(ops), team: Number(team), reserve: Number(reserve) };
  const total = values.ops + values.team + values.reserve;
  const same = values.ops === current.ops_pct && values.team === current.team_pct && values.reserve === current.reserve_pct;
  const valid = total === 100 && !same && CATEGORIES.every((c) => values[c] >= 0 && values[c] <= 100);
  const fields = [["ops", "Операционные", setOps], ["team", "Команда", setTeam], ["reserve", "Резерв", setReserve]] as const;
  return (
    <Card title="Распределение поступлений" aside={<span className="text-xs text-muted-foreground">на будущие взносы</span>}>
      <div className="mb-3 grid grid-cols-3 gap-2">
        {fields.map(([c, label, set]) => (
          <label key={c} className="block space-y-1">
            <span className="flex items-center gap-1.5 text-xs font-semibold">
              <span className={cn("size-2 rounded-full", CATEGORY_DOT[c])} />{label}
            </span>
            <span className="relative block">
              <input inputMode="numeric" value={{ ops, team, reserve }[c]}
                     onChange={(e) => set(digits(e.target.value).slice(0, 3))}
                     className={cn(FIELD, "h-11 rounded-xl pr-8 text-center tabular")} />
              <span className="pointer-events-none absolute inset-y-0 right-3 flex items-center text-sm text-muted-foreground">%</span>
            </span>
          </label>
        ))}
      </div>
      <Bar parts={CATEGORIES.map((c) => ({ value: Math.max(0, values[c]), className: CATEGORY_DOT[c] }))} />
      <p className={cn("mt-2 text-sm font-semibold tabular", total === 100 ? "text-go" : "text-cancel")}>
        {total === 100 ? "В сумме ровно 100 %" : `В сумме ${total} % — ${total < 100 ? `не хватает ${100 - total}` : `лишних ${total - 100}`}`}
      </p>
      <p className="mt-1 text-xs text-muted-foreground">Внесённые раньше суммы не пересчитываются: каждая лежит по тем процентам, что действовали в момент взноса.</p>
      {enabled && (
        <>
          <input className={cn(FIELD, "mt-3 h-11 rounded-xl")} placeholder="Заметка (по желанию)" value={note} onChange={(e) => setNote(e.target.value.slice(0, 200))} />
          <Button className="press mt-2 h-11 w-full rounded-xl" disabled={!!busy || !valid}
                  onClick={async () => {
                    try {
                      if (await run("split", (k) => fund.setSplit(values.ops, values.team, values.reserve, note.trim() || null, k), "Распределение изменено")) {
                        setNote("");
                        await onChanged();
                      }
                    } catch { /* toast shown */ }
                  }}>
            {busy === "split" && <LoaderCircle className="animate-spin" />} Сохранить распределение
          </Button>
        </>
      )}
      {history.length > 1 && (
        <ul className="mt-4 divide-y divide-border/60 border-t border-border/60">
          {history.slice(1, 6).map((h) => (
            <li key={h.id} className="py-2 text-xs text-muted-foreground">
              {when(h.created_at, true)} — {h.ops_pct} / {h.team_pct} / {h.reserve_pct}{h.note ? ` · ${h.note}` : ""}
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

/** The share (a percent source) or the sum (referrals) of an automatic source; the old value stays in the history. */
function SourceDialog({ source, onClose, onChanged }: { source: FundSource | null; onClose: () => void; onChanged: () => Promise<void> }) {
  const [value, setValue] = useState("");
  const { busy, run } = useAction();
  // the dialog's texts are built while it is closed too (React makes the elements before mounting them)
  const current = source ? sourceValue(source) : "";
  const percent = source?.kind !== "referral";
  const n = Number(value);
  const ok = percent ? n >= 0 && n <= 100 : n >= 1;
  const shut = () => { setValue(""); onClose(); };
  return (
    <AlertDialog open={!!source} onOpenChange={(o) => { if (!o && !busy) shut(); }}>
      <AlertDialogContent className="rounded-3xl">
        <AlertDialogHeader>
          <AlertDialogTitle className="font-display">{source?.title}</AlertDialogTitle>
          <AlertDialogDescription className="text-left">
            {percent
              ? `Сейчас ${current} — доля суммы, которая идёт в фонд. Действует на новые начисления, уже созданные не пересчитываются.`
              : `Сейчас ${current} за подтверждённый этап стажировки. Действует на новые начисления.`}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <label className="block space-y-1.5">
          <span className="text-sm font-semibold">{percent ? "Процент в фонд" : "Сумма за этап"}</span>
          <span className="relative block">
            <input inputMode="numeric" autoFocus value={percent ? value : group(value)}
                   onChange={(e) => setValue(digits(e.target.value).slice(0, percent ? 3 : 9))}
                   className={cn(FIELD, "text-right tabular", !percent && "pr-10")} />
            {percent
              ? <span className="pointer-events-none absolute inset-y-0 right-4 flex items-center text-muted-foreground">%</span>
              : <span className="pointer-events-none absolute inset-y-0 right-4 flex items-center text-muted-foreground">₽</span>}
          </span>
          {percent && <span className="block text-xs text-muted-foreground">Целое число от 0 до 100. 0 — источник ничего не начисляет.</span>}
        </label>
        <AlertDialogFooter>
          <AlertDialogCancel className="rounded-xl" onClick={shut}>Отмена</AlertDialogCancel>
          <AlertDialogAction className="rounded-xl" disabled={!!busy || !source || !ok || value === ""}
                              onClick={async (e) => {
                                e.preventDefault();
                                try {
                                  const changes = percent ? { percent: n } : { fixed_amount: n };
                                  if (await run("source", (k) => fund.patchSource(source!.id, changes, k), "Источник изменён")) {
                                    shut();
                                    await onChanged();
                                  }
                                } catch { /* toast shown */ }
                              }}>
            {busy === "source" && <LoaderCircle className="animate-spin" />} Сохранить
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

export function FundSettings({ summary, onChanged }: { summary: { reserve_progress: number };
                                                    onChanged: () => Promise<void> }) {
  const [v, setV] = useState(0);
  const [ask, setAsk] = useState<"on" | "off" | null>(null);
  const [target, setTarget] = useState<string | null>(null);
  const [big, setBig] = useState<string | null>(null);
  const [newSource, setNewSource] = useState("");
  const [rename, setRename] = useState<FundSource | null>(null);
  const [edit, setEdit] = useState<FundSource | null>(null);
  const [title, setTitle] = useState("");
  const settings = useLoad(() => fund.settings(), [v]);
  const sources = useLoad(() => fund.sources(), [v]);
  const split = useLoad(() => fund.split(), [v]);
  const { busy, run } = useAction();
  const refresh = async () => { setV((x) => x + 1); await onChanged(); };
  if (!settings.data || !sources.data || !split.data) return <Loading />;
  const s = settings.data;
  const items = sources.data.items.filter((x) => !x.archived);
  const live = items.filter((x) => LIVE_KINDS.includes(x.kind));
  const auto = items.filter((x) => AUTO_KINDS.includes(x.kind));
  const onModules = MODULES.filter((m) => s[m.key]);
  const lazyPercent = auto.find((x) => x.kind === "lazy_tax")?.percent ?? null;
  const targetValue = target ?? String(s.finance_reserve_target || "");
  const bigValue = big ?? String(s.finance_big_expense || "");
  return (
    <div className="space-y-4">
      <section className="rounded-3xl bg-hero p-5 text-hero-foreground shadow-lift-strong md:p-6">
        <div className="flex items-center justify-between gap-3">
          <h2 className="font-display text-base font-semibold">Финансовая система</h2>
          <Switch checked={s.finance_enabled} onCheckedChange={(on) => setAsk(on ? "on" : "off")} aria-label="Финансовая система" />
        </div>
        <p className="mt-2 text-sm text-hero-muted">
          {s.finance_enabled
            ? "Включена: взносы и расходы принимаются, журнал и аудит ведутся."
            : "Выключена: новые операции не принимаются, начисления не создаются, уведомления не уходят. История остаётся на месте — её можно посмотреть."}
        </p>
        <p className="mt-3 text-xs text-hero-muted">
          Раздел видит только владелец. Никакая роль и никакой личный доступ к нему не приводят.
        </p>
      </section>

      <FundModules s={s} lazyPercent={lazyPercent} onChanged={refresh} />

      <SplitCard current={split.data.current} history={split.data.history} enabled={s.finance_enabled} onChanged={refresh} />

      <Card title="Цель резерва и порог крупных расходов">
        <p className="mb-3 text-sm text-muted-foreground">Цель — ориентир на главной странице, проценты она не меняет. Расход не меньше порога отмечается в списке «крупным».</p>
        <label className="block space-y-1.5">
          <span className="text-sm font-semibold">Целевой размер резерва</span>
          <span className="relative block">
            <input inputMode="numeric" value={group(targetValue)} onChange={(e) => setTarget(digits(e.target.value))} className={cn(FIELD, "pr-10 text-right tabular")} />
            <span className="pointer-events-none absolute inset-y-0 right-4 flex items-center text-muted-foreground">₽</span>
          </span>
          {s.finance_reserve_target > 0 && (
            <>
              <Progress value={summary.reserve_progress} max={100} className="mt-1" />
              <span className="block text-xs text-muted-foreground">
                Резерв заполнен на {summary.reserve_progress} % от цели. Достижение цели само по себе проценты не меняет.
              </span>
            </>
          )}
        </label>
        <label className="mt-3 block space-y-1.5">
          <span className="text-sm font-semibold">Порог крупных расходов</span>
          <span className="relative block">
            <input inputMode="numeric" value={group(bigValue)} onChange={(e) => setBig(digits(e.target.value))} className={cn(FIELD, "pr-10 text-right tabular")} />
            <span className="pointer-events-none absolute inset-y-0 right-4 flex items-center text-muted-foreground">₽</span>
          </span>
          <span className="block text-xs text-muted-foreground">0 — порога нет, крупные не отмечаются</span>
        </label>
        <Button className="press mt-3 h-11 w-full rounded-xl"
                disabled={!!busy || (Number(targetValue) === s.finance_reserve_target && Number(bigValue) === s.finance_big_expense)}
                onClick={async () => {
                  try {
                    if (await run("goals", (k) => fund.setSettings({ finance_reserve_target: Number(targetValue || 0), finance_big_expense: Number(bigValue || 0) }, k),
                                   "Сохранено")) {
                      setTarget(null); setBig(null);
                      await refresh();
                    }
                  } catch { /* toast shown */ }
                }}>
          {busy === "goals" && <LoaderCircle className="animate-spin" />} Сохранить
        </Button>
      </Card>

      <Card title="Источники пополнения">
        <p className="mb-2 text-sm text-muted-foreground">Свои источники — ярлыки для ручных взносов: так в журнале видно, откуда пришли деньги.</p>
        <ul className="divide-y">
          {live.map((x) => (
            <li key={x.id} className="flex items-center gap-2 py-2.5">
              <span className="min-w-0 flex-1">
                <span className="block break-words text-sm font-medium">{x.title}</span>
                <span className="block text-xs text-muted-foreground">{KIND_TITLE[x.kind]}</span>
              </span>
              <button aria-label="Переименовать" className="press grid size-9 place-items-center rounded-xl text-muted-foreground hover:bg-muted/60"
                      onClick={() => { setRename(x); setTitle(x.title); }} disabled={!s.finance_enabled}>
                <Pencil className="size-4" />
              </button>
              {!x.builtin && (
                <button aria-label="В архив" className="press grid size-9 place-items-center rounded-xl text-muted-foreground hover:bg-cancel-soft hover:text-cancel"
                        disabled={!s.finance_enabled || !!busy}
                        onClick={async () => {
                          try { if (await run("source-archive", (k) => fund.archiveSource(x.id, k), "Источник убран в архив")) await refresh(); } catch { /* toast */ }
                        }}>
                  <Archive className="size-4" />
                </button>
              )}
            </li>
          ))}
        </ul>
        {s.finance_enabled && (
          <div className="mt-2 flex gap-2">
            <input className={cn(FIELD, "h-11 flex-1 rounded-xl")} placeholder="Новый источник" value={newSource} onChange={(e) => setNewSource(e.target.value.slice(0, 120))} />
            <Button className="press h-11 rounded-xl" disabled={!!busy || !newSource.trim()}
                    onClick={async () => {
                      try {
                        if (await run("source-add", (k) => fund.addSource(newSource.trim(), k), "Источник добавлен")) { setNewSource(""); await refresh(); }
                      } catch { /* toast shown */ }
                    }}>
              <Plus /> Добавить
            </Button>
          </div>
        )}
        <div className="mt-4 border-t border-border/60 pt-4">
          <h4 className="text-sm font-semibold">Автоматические</h4>
          <p className="mb-1 text-xs text-muted-foreground">
            Начисления создаёт сам фонд — по тому, что уже произошло в боте. Действуют, когда включены их модули.
          </p>
          <ul className="divide-y">
            {auto.map((x) => {
              const missing = missingModules(x.kind, s);
              return (
                <li key={x.id} className="py-1">
                  <button onClick={() => setEdit(x)} disabled={!s.finance_enabled || !!busy}
                          className="press -mx-2 flex w-[calc(100%+1rem)] items-center gap-3 rounded-xl px-2 py-2.5 text-left disabled:opacity-100">
                    <span className="min-w-0 flex-1">
                      <span className="block text-sm font-medium">{x.title}</span>
                      <span className="block text-xs text-muted-foreground">{AUTO_NOTE[x.kind]}</span>
                      {missing.length > 0 && (
                        <span className="mt-0.5 block text-xs font-semibold text-wait">Не действует без: {moduleNames(missing)}</span>
                      )}
                    </span>
                    <span className="shrink-0 text-sm font-semibold tabular">{sourceValue(x)}</span>
                    <Pencil className={cn("size-4 shrink-0", s.finance_enabled ? "text-muted-foreground" : "text-muted-foreground/40")} />
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      </Card>

      <AlertDialog open={ask === "on"} onOpenChange={(o) => { if (!o && !busy) setAsk(null); }}>
        <AlertDialogContent className="max-h-[90dvh] overflow-y-auto rounded-3xl">
          <AlertDialogHeader>
            <AlertDialogTitle className="font-display">Включить финансовую систему?</AlertDialogTitle>
            <AlertDialogDescription className="text-left">
              Раздел начнёт принимать взносы и расходы, вести журнал и аудит.
              {onModules.length === 0
                ? " Автоматические начисления пока не работают — только то, что вы вносите руками."
                : ` Включено модулей: ${onModules.length} — ${onModules.map((m) => `«${m.title}»`).join(", ")}. Они начнут работать сразу.`}
              {s.finance_mod_calc && accrues(s) && " Фонд сверится со всем, что уже произошло, и начислит за ждущее по действующим процентам и режимам."}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="rounded-xl">Отмена</AlertDialogCancel>
            <AlertDialogAction className="rounded-xl" disabled={!!busy}
                                onClick={async (e) => { e.preventDefault(); try { if (await run("enable", (k) => fund.setSettings({ finance_enabled: true }, k), "Финансовая система включена")) { setAsk(null); await refresh(); } } catch { /* toast */ } }}>
              {busy === "enable" && <LoaderCircle className="animate-spin" />} Включить
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      <AlertDialog open={ask === "off"} onOpenChange={(o) => { if (!o && !busy) setAsk(null); }}>
        <AlertDialogContent className="max-h-[90dvh] overflow-y-auto rounded-3xl">
          <AlertDialogHeader>
            <AlertDialogTitle className="font-display">Выключить финансовую систему?</AlertDialogTitle>
            <AlertDialogDescription className="text-left">
              Новые взносы, расходы и изменения перестанут приниматься, начисления и уведомления не будут создаваться. Всё, что записано, останется: журнал, задачи, расходы и аудит можно смотреть.
              Переключатели модулей не меняются — при следующем включении всё продолжится.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="rounded-xl">Оставить включённой</AlertDialogCancel>
            <AlertDialogAction variant="destructive" className="rounded-xl" disabled={!!busy}
                                onClick={async (e) => { e.preventDefault(); try { if (await run("disable", (k) => fund.setSettings({ finance_enabled: false }, k), "Финансовая система выключена")) { setAsk(null); await refresh(); } } catch { /* toast */ } }}>
              {busy === "disable" && <LoaderCircle className="animate-spin" />} Выключить
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      <AlertDialog open={!!rename} onOpenChange={(o) => { if (!o && !busy) { setRename(null); setTitle(""); } }}>
        <AlertDialogContent className="rounded-3xl">
          <AlertDialogHeader><AlertDialogTitle className="font-display">Переименовать источник</AlertDialogTitle></AlertDialogHeader>
          <input className={FIELD} value={title} onChange={(e) => setTitle(e.target.value.slice(0, 120))} />
          <AlertDialogFooter>
            <AlertDialogCancel className="rounded-xl">Отмена</AlertDialogCancel>
            <AlertDialogAction className="rounded-xl" disabled={!!busy || !rename || !title.trim()}
                                onClick={async (e) => {
                                  e.preventDefault();
                                  try {
                                    if (await run("source-rename", (k) => fund.patchSource(rename!.id, { title: title.trim() }, k), "Название сохранено")) {
                                      setRename(null); setTitle("");
                                      await refresh();
                                    }
                                  } catch { /* toast shown */ }
                                }}>
              Сохранить
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      <SourceDialog source={edit} onClose={() => setEdit(null)} onChanged={refresh} />
    </div>
  );
}
