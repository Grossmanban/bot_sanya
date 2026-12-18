"use client";

import { useState } from "react";
import { LoaderCircle } from "lucide-react";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Switch } from "@/components/ui/switch";
import { fund, type FundLazyMode, type FundModuleKey, type FundReferralMode, type FundSettings } from "@/lib/fund-api";
import { rub } from "@/lib/format";
import { useAction } from "@/lib/hooks";
import { Card, Segmented } from "./fund-ui";

/** «Модули» and «Как считать» of the fund's settings: what the fund does by itself (этап 2 — automatic sources).
 * A module cannot be switched on while the system is off; before an integration starts or stops, the owner sees
 * what exactly starts or stops. Every change goes to the audit with the old and the new value. */

export type Flags = Partial<Record<FundModuleKey, boolean>>;
type ModuleInfo = { key: FundModuleKey; title: string; short: string; on: string; off: string; needs: FundModuleKey[] };

const CALC: FundModuleKey = "finance_mod_calc";
const PAYOUTS: FundModuleKey = "finance_mod_payouts";

/** In the order of the terms of reference (§4). `needs` — the modules that must be on for this one to act. */
export const MODULES: ModuleInfo[] = [
  { key: CALC, title: "Автоматический расчёт", short: "Фонд сам сверяется с выплатами и событиями бота", needs: [],
    on: "После каждой выплаты, погашения штрафа и этапа стажировки фонд будет сверяться с тем, что произошло, и раз в 5 минут проверять, не пропущено ли что-то. Начисления создаются только у включённых ниже источников.",
    off: "Автоматические начисления остановятся: фонд перестанет сверяться с выплатами и событиями. Уже созданные начисления и задачи останутся как есть." },
  { key: PAYOUTS, title: "Мастер выплат", short: "Сверка после каждой выплаты", needs: [CALC],
    on: "После каждой зафиксированной выплаты фонд будет сверяться с ней: налог на лень и закрытые выплатой штрафы, взносы сборов и оплата подписок из выплаты — у включённых источников. Расчёт заработка не меняется, выплата не зависит от пополнения фонда.",
    off: "Фонд перестанет сверяться с выплатами: налог на лень, закрытые выплатой штрафы, взносы сборов и оплата подписок из выплаты не будут попадать в фонд. Сама выплата работает как прежде — обязательства она забирает по-прежнему." },
  { key: "finance_mod_subscriptions", title: "Подписки", short: "Платные услуги с периодом и отчислением в фонд", needs: [CALC],
    on: "Подписки станут доступны: сотрудники смогут подключаться, периоды будут продлеваться и оплачиваться, с оплаченного пойдёт отчисление в фонд — по проценту каждой подписки. Оплата из выплаты действует вместе с мастером выплат.",
    off: "Изменения по подпискам перестанут приниматься: новые подключения, продление периодов и начисления остановятся. Уже оплаченный период работает до конца, его обязательство выплата забирает по-прежнему." },
  { key: "finance_mod_referrals", title: "Реферальные начисления", short: "За подтверждённые этапы стажировки", needs: [CALC],
    on: "За подтверждённые этапы стажировки приглашённых в фонд будет идти сумма источника «Реферальные начисления». Начисление дополнительное: вознаграждение пригласившему оно не уменьшает.",
    off: "Реферальные начисления в фонд остановятся. Вознаграждение пригласившему не менялось и не изменится." },
  { key: "finance_mod_fines", title: "Налог на лень и штрафы", short: "Часть налога и дополнительного штрафа компании", needs: [CALC],
    on: "Налог на лень и дополнительные штрафы компании начнут попадать в фонд: при включённом мастере выплат — из каждой выплаты, и при погашении штрафа вручную. Штраф заказчика в фонд не идёт — его указывают в штрафе полем «Из них штраф заказчика».",
    off: "Налог на лень и штрафы компании перестанут начисляться в фонд. Налог и штрафы сотрудникам считаются как прежде." },
  { key: "finance_mod_collections", title: "Командные сборы", short: "Сборы и мероприятия со взносами", needs: [CALC, PAYOUTS],
    on: "Сборы станут доступны: вы объявляете сбор, сотрудник соглашается в приложении, взнос удерживает ближайшая выплата, удержанное идёт в фонд — вместе с мастером выплат.",
    off: "Изменения по сборам перестанут приниматься: новые участия и начисления остановятся. Уже созданные обязательства выплата забирает по-прежнему." },
  { key: "finance_mod_notify", title: "Финансовые уведомления", short: "Сообщение владельцу о новых задачах", needs: [],
    on: "Вам придёт сообщение в Telegram о каждой новой задаче на пополнение, о задаче, требующей проверки, и о начислениях в очереди.",
    off: "Сообщения о новых задачах и начислениях перестанут приходить." },
  { key: "finance_mod_analytics", title: "Аналитика", short: "Поступления, расходы и остатки за период", needs: [],
    on: "Аналитика начнёт считать поступления, расходы и остатки за любой период, станет доступна выгрузка отчёта.",
    off: "Аналитика перестанет считать. Записи останутся — включите модуль, чтобы посмотреть их снова." },
];

const TITLE: Partial<Record<FundModuleKey, string>> = Object.fromEntries(MODULES.map((m) => [m.key, m.title]));
const quoted = (keys: FundModuleKey[]) => keys.map((k) => `«${TITLE[k]}»`).join(", ");

/** Is anything accrued at all with these flags: a source module together with what it needs. */
export const accrues = (f: Flags) =>
  !!((f[PAYOUTS] && f.finance_mod_fines) || f.finance_mod_fines || f.finance_mod_referrals
    || (f.finance_mod_collections && f[PAYOUTS]) || f.finance_mod_subscriptions);

/** An automatic source acts only when its modules are on: the source itself and what it needs. */
function sourceModules(kind: string): FundModuleKey[] {
  if (kind === "lazy_tax") return ["finance_mod_fines", PAYOUTS, CALC];
  if (kind === "company_fine") return ["finance_mod_fines", CALC];
  if (kind === "referral") return ["finance_mod_referrals", CALC];
  if (kind === "subscription") return ["finance_mod_subscriptions", CALC];
  if (kind === "collection") return ["finance_mod_collections", PAYOUTS, CALC];
  return [];
}

/** The modules of an automatic source that are off now (empty — the source acts). */
export const missingModules = (kind: string, s: Flags) => sourceModules(kind).filter((k) => !s[k]);
export const moduleNames = quoted;

const LAZY_MODES: readonly { id: FundLazyMode; label: string }[] = [
  { id: "withheld", label: "Сколько недополучил" }, { id: "full", label: "По полной ставке" },
];
const REFERRAL_MODES: readonly { id: FundReferralMode; label: string }[] = [
  { id: "each", label: "За каждый этап" }, { id: "after_both", label: "Одно за оба" },
];

export function FundModules({ s, lazyPercent, onChanged }: {
  s: FundSettings; lazyPercent: number | null; onChanged: () => Promise<void>;
}) {
  const [ask, setAsk] = useState<{ key: FundModuleKey; on: boolean } | null>(null);
  const { busy, run } = useAction();
  const info = ask ? MODULES.find((m) => m.key === ask.key) ?? null : null;
  // the reconciliation catches up on everything that has already happened — said only where there is what to accrue
  const after = ask ? { ...s, [ask.key]: ask.on } : s;
  const catchUp = !!ask && ask.on && ask.key !== "finance_mod_notify" && ask.key !== "finance_mod_analytics"
    && !!after[CALC] && accrues(after);

  async function saveMode(changes: Partial<FundSettings>, success: string) {
    try {
      if (await run("mode", (k) => fund.setSettings(changes, k), success)) await onChanged();
    } catch { /* toast shown */ }
  }
  const setLazy = (v: FundLazyMode) => {
    if (v !== s.finance_lazy_mode) void saveMode({ finance_lazy_mode: v }, "Режим налога на лень сохранён");
  };
  const setReferral = (v: FundReferralMode) => {
    if (v !== s.finance_referral_mode) void saveMode({ finance_referral_mode: v }, "Режим реферальных начислений сохранён");
  };
  return (
    <>
      <Card title="Модули" aside={s.finance_enabled ? undefined : <span className="text-xs text-wait">система выключена</span>}>
        <p className="mb-1 text-sm text-muted-foreground">Каждый модуль — самостоятельная часть системы. Перед включением и выключением показываем, что именно запустится или остановится.</p>
        {!s.finance_enabled && (
          <p className="mb-1 text-xs text-muted-foreground">Пока система выключена, модули не действуют и не включаются. Переключатели показывают, что заработает вместе с системой.</p>
        )}
        <ul className="divide-y">
          {MODULES.map((m) => {
            const missing = m.needs.filter((k) => !s[k]);
            return (
              <li key={m.key} className="flex items-center gap-3 py-3">
                <span className="min-w-0 flex-1">
                  <span className="block text-sm font-medium">{m.title}</span>
                  <span className="block text-xs text-muted-foreground">{m.short}</span>
                  {s[m.key] && missing.length > 0 && (
                    <span className="mt-1 block text-xs font-semibold text-wait">Не действует без: {quoted(missing)}</span>
                  )}
                </span>
                <Switch checked={s[m.key]} disabled={!!busy || (!s.finance_enabled && !s[m.key])} aria-label={m.title}
                        onCheckedChange={(on) => setAsk({ key: m.key, on })} />
              </li>
            );
          })}
        </ul>
      </Card>

      <Card title="Как считать" aside={<span className="text-xs text-muted-foreground">на новые расчёты</span>}>
        <p className="mb-3 text-sm text-muted-foreground">Режим действует на новые начисления. Уже созданные не пересчитываются.</p>
        <p className="text-sm font-semibold">Налог на лень — от какой суммы</p>
        <Segmented value={s.finance_lazy_mode} className="mt-1.5" onChange={setLazy} options={LAZY_MODES} />
        <p className="mt-1.5 text-xs text-muted-foreground">
          {s.finance_lazy_mode === "withheld"
            ? `Сколько человек реально недополучил: 10 шт. при ставках 500 и 300 ₽ — 2 000 ₽${lazyPercent != null ? `, в фонд ${lazyPercent} % — ${rub((2000 * lazyPercent) / 100)}` : ""}.`
            : `Штуки по полной ставке: 10 шт. по 500 ₽ — 5 000 ₽${lazyPercent != null ? `, в фонд ${lazyPercent} % — ${rub((5000 * lazyPercent) / 100)}` : ""}.`}
        </p>
        <p className="mt-4 text-sm font-semibold">Реферальные начисления</p>
        <Segmented value={s.finance_referral_mode} className="mt-1.5" onChange={setReferral} options={REFERRAL_MODES} />
        <p className="mt-1.5 text-xs text-muted-foreground">
          {s.finance_referral_mode === "each"
            ? "Начисление за каждый подтверждённый этап стажировки приглашённого."
            : "Одно начисление, когда подтверждён второй этап. Уже созданное за первый этап остаётся."}
        </p>
      </Card>

      <AlertDialog open={!!ask} onOpenChange={(o) => { if (!o && !busy) setAsk(null); }}>
        <AlertDialogContent className="max-h-[90dvh] overflow-y-auto rounded-3xl">
          <AlertDialogHeader>
            <AlertDialogTitle className="font-display">{ask?.on ? "Включить" : "Выключить"} модуль «{info?.title}»?</AlertDialogTitle>
            <AlertDialogDescription className="text-left">
              {ask?.on ? info?.on : info?.off}
              {catchUp && " Сразу будет догон: фонд сверится со всем, что уже произошло, и начислит за ждущее по действующим процентам и режимам."}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="rounded-xl">Отмена</AlertDialogCancel>
            <AlertDialogAction variant={ask?.on ? "default" : "destructive"} className="rounded-xl" disabled={!!busy}
                                onClick={async (e) => {
                                  e.preventDefault();
                                  try {
                                    if (await run("module", (k) => fund.setSettings({ [ask!.key]: ask!.on }, k),
                                                   `Модуль «${info?.title}» ${ask!.on ? "включён" : "выключен"}`)) {
                                      setAsk(null);
                                      await onChanged();
                                    }
                                  } catch { /* toast shown */ }
                                }}>
              {busy === "module" && <LoaderCircle className="animate-spin" />} {ask?.on ? "Включить" : "Выключить"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}
