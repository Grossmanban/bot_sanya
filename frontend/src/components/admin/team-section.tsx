"use client";

import { useState } from "react";
import { Ban, Check, ChevronRight, Coins, EyeOff, LoaderCircle, Megaphone, Pause, Play, RefreshCw, Wallet, X } from "lucide-react";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Drawer, DrawerClose, DrawerContent, DrawerDescription, DrawerTitle } from "@/components/ui/drawer";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { SegmentTabs, type SegmentTab } from "@/components/ui/segment-tabs";
import { api, newKey, ROLE_TITLES, type CallLine, type CallResult, type Capability, type GrantCatalogItem,
         type ProfileStatus, type Role, type User } from "@/lib/api";
import { useProductsEnabled } from "@/lib/caps";
import { dayMonth, offFor, plural } from "@/lib/format";
import { moscowToday, useAction, useLoad } from "@/lib/hooks";
import { haptic, openProfile } from "@/lib/telegram";
import { TONE_CHIP } from "@/lib/tone";
import { useWide } from "@/lib/use-media";
import { cn } from "@/lib/utils";
import { Avatar } from "../avatar";
import { ReasonChips } from "../reason-chips";
import { PhonePill } from "../phone-pill";
import { ContactRows, rowsBody, rowsProblem, toRows, type ContactRow } from "../profile/contact-rows";
import { PersonForm, StatusPill } from "../profile/person-form";
import { ReasonForm } from "../training/shared";
import { TxForm } from "../finance/money";
import { LazyConvertDialog } from "../finance/finance-section";
import { balanceOf, LpBalanceView, LpForm } from "../ladder/shared";
import { SelectField } from "./settings-ui";
import { WorkChecksPane } from "./workchecks-pane";

export function TeamSection({ me, caps, network }: { me: User; caps: Capability[]; network?: string | null }) {
  const { data, reload } = useLoad(() => api.admin.team(), []);
  const [selected, setSelected] = useState<User | null>(null);
  // 25.12 (ТЗ «Пешеходы» №6): чип-фильтр «Без username» — подсветить тех, у кого ссылки по ID
  const [noUserOnly, setNoUserOnly] = useState(false);
  const { busy, run } = useAction();

  if (!data) return <Skeleton className="h-80 rounded-3xl" />;

  const live = (u: User) => u.status === "approved" && u.account_state !== "blocked" && !u.hidden;
  // ТЗ 28.10 §14: a candidate with a questionnaire is decided in «Онбординг» — not counted or shown here twice
  const pending = data.items.filter((u) => u.status === "pending" && !u.candidate);
  const candidates = data.items.filter((u) => u.status === "pending" && u.candidate).length;
  const noUsernameCount = data.items.filter((u) => live(u) && !u.username).length;
  const byUsername = (users: User[]) => (noUserOnly ? users.filter((u) => !u.username) : users);
  const leads = byUsername(data.items.filter((u) => live(u) && u.role !== "employee"));
  const staff = byUsername(data.items.filter((u) => live(u) && u.role === "employee"));
  const blocked = byUsername(data.items.filter((u) => u.status === "approved" && u.account_state === "blocked" && !u.hidden));
  // 01.12: hidden members (blocked or not) — out of every list and count, under «Скрытые» below until returned
  const hidden = data.items.filter((u) => u.status === "approved" && u.hidden);
  const closed = byUsername(data.items.filter((u) => u.status === "rejected"));
  const canDecide = caps.includes("registrations");

  async function decide(user: User, allow: boolean) {
    try {
      await run(`${allow ? "ok" : "no"}-${user.id}`, (k) => api.admin.setAccess(user.id, allow, k), allow ? "Заявка принята" : "Заявка отклонена");
      await reload();
    } catch {
      /* toast shown */
    }
  }

  /** 01.12: a member leaves the team lists («Скрыт из команды») or comes back from «Скрытые» («Вернуть»). */
  async function setHidden(user: User, on: boolean) {
    try {
      await run(`${on ? "hide" : "unhide"}-${user.id}`, (k) => api.admin.hideUser(user.id, on, k),
        on ? "Скрыт из команды" : "Вернул в список");
      await reload();
    } catch {
      /* toast shown */
    }
  }

  return (
    <div className="space-y-4">
      {(me.role === "trainer" || me.role === "instructor") && (
        <section className="rounded-3xl bg-hero p-5 text-hero-foreground shadow-lift-strong md:p-6">
          <p className="text-sm text-hero-muted">Ваша сеть</p>
          <h2 className="font-display text-xl font-semibold">{network ?? "не назначена"}</h2>
          <p className="mt-1 text-sm text-hero-muted">
            {!network ? "Попросите владельца добавить вас в сеть — тогда здесь появится команда."
              : me.role === "instructor" ? "Вы видите и ведёте только закреплённых за вами сотрудников."
                : "Вы видите и ведёте только людей своей сети, включая людей инструкторов."}
          </p>
        </section>
      )}

      {(caps.includes("profiles") || caps.includes("money") || caps.includes("contacts")) && <ProfileRequests onDone={reload} />}
      {caps.includes("remind_profiles") && <Reminder />}

      {canDecide && candidates > 0 && (
        <p className="px-1 text-sm text-muted-foreground">
          Кандидатов с анкетой: {candidates} — их заявки решаются в «Онбординге».
        </p>
      )}
      {canDecide && pending.length > 0 && (
        <section className="overflow-hidden rounded-3xl bg-card shadow-lift">
          <h2 className="px-5 pt-5 pb-2 font-semibold md:px-6">
            Заявки <span className="text-muted-foreground">{pending.length}</span>
          </h2>
          <ul className="divide-y">
            {pending.map((u) => (
              <li key={u.id} className="row-in flex flex-wrap items-center gap-3 px-5 py-3.5 md:px-6">
                <Avatar user={u} className="size-10 rounded-xl bg-wait text-sm text-white" />
                <div className="min-w-0 flex-1">
                  <p className="truncate font-medium">{u.name}</p>
                  <p className="text-sm text-muted-foreground">
                    {u.username ? `@${u.username}` : `ID ${u.telegram_id}`}
                    {u.created_at ? `, ${dayMonth(u.created_at.slice(0, 10))}` : ""}
                  </p>
                </div>
                <div className="flex basis-full gap-2 pl-[3.25rem] sm:basis-auto sm:pl-0">
                  <Button size="sm" className="press h-10 flex-1 rounded-xl px-4 sm:flex-none" disabled={!!busy} onClick={() => decide(u, true)}>
                    {busy === `ok-${u.id}` ? <LoaderCircle className="animate-spin" /> : <Check />} Принять
                  </Button>
                  <Button size="sm" variant="secondary" className="press h-10 rounded-xl px-3" disabled={!!busy}
                          aria-label="Отклонить" onClick={() => decide(u, false)}>
                    {busy === `no-${u.id}` ? <LoaderCircle className="animate-spin" /> : <X />}
                  </Button>
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}

      {/* 25.12 (ТЗ «Пешеходы» №6): сотрудники без username — заметно, но спокойно; чип показывает, сколько их */}
      {noUsernameCount > 0 && (
        <div className="flex flex-wrap items-center gap-2 px-1">
          <button type="button" onClick={() => setNoUserOnly((v) => !v)} aria-pressed={noUserOnly}
                  className={cn("press rounded-full px-3.5 py-2 text-sm font-semibold",
                                noUserOnly ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground")}>
            Без username · {noUsernameCount}
          </button>
          {!noUserOnly && (
            <span className="text-sm text-muted-foreground">
              {noUsernameCount} {noUsernameCount === 1 ? "человек" : noUsernameCount < 5 ? "человека" : "человек"} без username — ссылка только по ID
            </span>
          )}
        </div>
      )}

      {leads.length > 0 && <Group title="Руководство" users={leads} me={me} onPick={setSelected} />}
      <Group title="Сотрудники" users={staff} me={me} onPick={setSelected}
             empty={canDecide ? "Пока никого. Пригласите человека по реферальной ссылке («Профиль → Мои рефералы»)." : "В вашей сети пока никого."} />
      {blocked.length > 0 && <Group title="Заблокированы" users={blocked} me={me} onPick={setSelected} muted />}
      {hidden.length > 0 && (
        <details className="rounded-3xl bg-card shadow-lift">
          <summary className="flex cursor-pointer items-center gap-2 px-5 py-4 font-semibold text-muted-foreground md:px-6">
            Скрытые
            <span className="rounded-full bg-muted px-2 text-xs tabular">{hidden.length}</span>
          </summary>
          <ul className="divide-y border-t">
            {hidden.map((u) => (
              <li key={u.id} className="row-in flex flex-wrap items-center gap-3 px-5 py-3.5 md:px-6">
                <button type="button" className="flex min-w-0 flex-1 items-center gap-3 text-left"
                        onClick={() => setSelected(u)}>
                  <Avatar user={u} className="size-10 rounded-xl bg-muted text-sm text-muted-foreground" />
                  <span className="min-w-0">
                    <span className="block truncate font-medium text-muted-foreground">{u.name}</span>
                    <span className="block text-sm text-muted-foreground">скрыт из списков команды</span>
                  </span>
                </button>
                <Button size="sm" variant="secondary" className="press h-10 rounded-xl" disabled={!!busy}
                        onClick={() => setHidden(u, false)}>
                  {busy === `unhide-${u.id}` ? <LoaderCircle className="animate-spin" /> : <EyeOff />} Вернуть
                </Button>
              </li>
            ))}
          </ul>
        </details>
      )}
      {closed.length > 0 && <Group title="Заявка отклонена" users={closed} me={me} onPick={setSelected} muted />}

      <MemberSheet
        user={selected}
        me={me}
        caps={caps}
        onClose={() => setSelected(null)}
        onChanged={async () => {
          setSelected(null);
          await reload();
        }}
        onUpdated={(u) => {
          setSelected((cur) => (cur ? { ...cur, ...u } : cur));
          void reload();
        }}
      />
    </div>
  );
}

/** 09.12 (BUG-10): one line about what is not ready — «профиль и реквизиты не заполнены», «профиль на проверке».
 * Before, two pills with prefixes wrapped on a phone and squeezed the name to «Владе…». 10.12: the contacts
 * for calls are mandatory too, so they are in the same line. */
function notReady(u: User): string | null {
  const p = u.profile_state;
  if (!p || u.status !== "approved") return null;
  // the questionnaire fields are an employee's business; for the staff only the numbers for calls are checked
  const all: [string, string | undefined][] = u.role === "employee"
    ? [["профиль", p.profile.status], ["реквизиты", p.payment.status], ["контакты", p.contacts?.status]]
    : [["контакты", p.contacts?.status]];
  const list = (words: string[]) => (words.length > 1 ? `${words.slice(0, -1).join(", ")} и ${words[words.length - 1]}` : words[0]);
  const empty = all.filter(([, s]) => s === "incomplete").map(([w]) => w);
  const plural_ = empty.length > 1 || empty[0] === "реквизиты" || empty[0] === "контакты";
  const waiting = all.filter(([, s]) => s === "pending").map(([w]) => `${w} на проверке`);
  return [empty.length ? `${list(empty)} не заполнен${plural_ ? "ы" : ""}` : "", ...waiting].filter(Boolean).join(" · ") || null;
}

function Group({
  title,
  users,
  me,
  onPick,
  empty,
  muted,
}: {
  title: string;
  users: User[];
  me: User;
  onPick: (u: User) => void;
  empty?: string;
  muted?: boolean;
}) {
  return (
    <section className="overflow-hidden rounded-3xl bg-card shadow-lift">
      <h2 className="px-5 pt-5 pb-2 font-semibold md:px-6">
        {title} <span className="text-muted-foreground">{users.length}</span>
      </h2>
      {users.length === 0 ? (
        <p className="px-5 pb-5 text-sm text-muted-foreground md:px-6">{empty}</p>
      ) : (
        <ul className="divide-y">
          {users.map((u) => (
            <li key={u.id}>
              <button onClick={() => onPick(u)} className="press flex w-full items-center gap-3 px-5 py-3 text-left hover:bg-muted/60 md:px-6">
                <Avatar user={u} className={cn("size-10 rounded-xl text-sm", muted && "bg-muted text-muted-foreground")} />
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-medium">
                    {u.name}
                    {u.id === me.id && <span className="font-normal text-muted-foreground"> (вы)</span>}
                  </span>
                  <span className="block truncate text-sm text-muted-foreground">
                    {u.role !== "employee" ? ROLE_TITLES[u.role] : u.username
                      ? `@${u.username}`
                      // 25.12 (ТЗ «Пешеходы» №6): спокойная метка вместо голого ID
                      : <span>Без username · <span className="tabular">ID {u.telegram_id}</span></span>}
                    {u.network && <span> · {u.network}</span>}
                  </span>
                  {/* 09.12 (BUG-10): the work status and the data status stand under the name — on a phone the column
                      on the right and the two pills squeezed the name to «Владе…» */}
                  {u.status === "approved" && u.account_state === "active" && (
                    <span className={cn("mt-0.5 flex items-center gap-1.5 text-xs", u.work_status === "working" ? "text-go" : "text-muted-foreground")}>
                      <span className={cn("size-1.5 shrink-0 rounded-full", u.work_status === "working" ? "bg-go" : "bg-idle")} />
                      {u.work_status === "working" ? "работает" : `не работает${offFor(u.status_days) ? ` · ${offFor(u.status_days)}` : ""}`}
                    </span>
                  )}
                  {notReady(u) && (
                    <span className="mt-0.5 flex items-center gap-1.5 text-xs text-wait">
                      <span className="size-1.5 shrink-0 rounded-full bg-wait" />
                      {notReady(u)}
                    </span>
                  )}
                </span>
                {u.account_state === "paused" && (
                  <span className="flex shrink-0 items-center gap-1 rounded-full bg-wait-soft px-2 py-0.5 text-xs font-semibold text-wait">
                    <Pause className="size-3" /> пауза
                  </span>
                )}
                <ChevronRight className="size-4 shrink-0 text-muted-foreground" />
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

const ROLE_OPTIONS: Exclude<Role, "owner">[] = ["employee", "instructor", "trainer", "admin"];

/** 25.12 (ТЗ «Меньше кнопок», §4): the tabs of the member card. 25.12 (ТЗ «Пешеходы» №10): + «Замеры». */
type MemberTab = "status" | "money" | "rights" | "data" | "workchecks";

export function MemberSheet({
  user,
  me,
  caps,
  onClose,
  onChanged,
  onUpdated,
}: {
  user: User | null;
  me: User;
  caps: Capability[];
  onClose: () => void;
  onChanged: () => void;
  /** the card stays open, the person's data changed (e.g. the weekly norm) */
  onUpdated: (u: User) => void;
}) {
  const wide = useWide();
  const productsOn = useProductsEnabled();  // 18.11: the products are off — no product access block, no request
  const { busy, run } = useAction();
  const [pausing, setPausing] = useState(false);
  const [money, setMoney] = useState(false);
  const [lp, setLp] = useState(false);
  const [blocking, setBlocking] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [reason, setReason] = useState("");
  // 25.12: the tab a person left open and the opened «Опасные действия» — kept by the user's id, so another card starts closed
  const [picked, setPicked] = useState<{ id: number; tab: MemberTab } | null>(null);
  const [dangerFor, setDangerFor] = useState<number | null>(null);
  // 25.12 (№16): номера уехали (например, «Неверный» снял основной) — блок «Данные» перечитывает контакты
  const [contactsTick, setContactsTick] = useState(0);

  const isSelf = user?.id === me.id;
  const approved = user?.status === "approved";
  const state = user?.account_state ?? "active";
  const touchable = !!user && approved && !isSelf && !user.is_owner;
  const canRole = touchable && caps.includes("roles") && state !== "blocked";
  const canPause = touchable && caps.includes("pause") && state !== "blocked";
  const canBlock = touchable && caps.includes("block");
  // 01.12: hiding is not blocking — any approved member, an owner only by an owner; access stays
  const canHide = !!user && approved && !isSelf && caps.includes("block") && (!user.is_owner || me.is_owner);
  const canDelete = !!user && !isSelf && !user.is_owner && caps.includes("delete_accounts");
  const canDecide = caps.includes("registrations");

  // 25.12 (ТЗ «Меньше кнопок», §4): what the four tabs hold. The conditions are the old ones, only gathered here;
  // a tab with nothing to show is not drawn.
  const ws = caps.includes("work_status");
  /** «Работаю» and «Отмечает график» — whoever stands above the person */
  const canWork = !!user && approved && !isSelf && state !== "blocked" && ws;
  /** the lists the person takes part in: distribution, rating, analytics, payouts */
  const rows = !!user && approved && state !== "blocked" && !user.hidden && ws;
  const canTx = !!user && approved && !isSelf && state !== "blocked" && (caps.includes("bonus") || caps.includes("fine_direct"));
  const canLp = !!user && approved && state !== "blocked" && (caps.includes("lp") || me.grants?.includes("lp_manage"));
  const canLpManage = !!user && me.is_owner && approved && !isSelf && !user.is_owner && state !== "blocked";
  const canGrants = !!user && approved && caps.includes("grants") && !isSelf && !user.is_owner && user.account_state !== "blocked";
  // 25.12 (ТЗ «Пешеходы» №6): инструменты username — держателям «Профилей» в карточке
  const canProfiles = !!user && approved && caps.includes("profiles");
  // 25.12 (ТЗ «Пешеходы» №16): «Позвонить» — тем же кругом, что «Обзвон» (право «График смен», сервер скоупит)
  const canCall = !!user && approved && !isSelf && caps.includes("schedule");
  /** block, delete, hide — behind the disclosure at the bottom of «Статус» */
  const canDanger = !!user && ((canBlock && state !== "blocked") || canDelete || canHide);
  /** «Деньги»: the requisites of any approved person, the rest — by a right */
  const hasMoney = !!user && (approved || canTx || canLp);
  const hasRights = !!user && (canRole || canLpManage || canGrants
    || (approved && (caps.includes("manuals") || caps.includes("registrations") || (productsOn && caps.includes("products")))));
  const tabs: SegmentTab<MemberTab>[] = [
    ...(user ? [{ id: "status" as const, label: "Статус" }] : []),
    ...(hasMoney ? [{ id: "money" as const, label: "Деньги" }] : []),
    // 25.12 (ТЗ «Пешеходы» №10): «Замеры» — тому, кто может их вести (тренер/инструктор — свои люди)
    ...(approved && !isSelf && !user?.is_owner && caps.includes("work_checks") ? [{ id: "workchecks" as const, label: "Замеры" }] : []),
    ...(hasRights ? [{ id: "rights" as const, label: "Права" }] : []),
    ...(approved ? [{ id: "data" as const, label: "Данные" }] : []),
  ];
  const tab: MemberTab = picked && picked.id === user?.id && tabs.some((t) => t.id === picked.tab) ? picked.tab : "status";
  const danger = !!user && dangerFor === user.id;

  async function act(name: string, fn: (key: string) => Promise<unknown>, success: string) {
    try {
      await run(name, fn, success);
      setPausing(false);
      setBlocking(false);
      setDeleting(false);
      setReason("");
      onChanged();
    } catch {
      /* toast shown */
    }
  }

  /** 01.12: «Не требовать график» — the marking system leaves the person alone; the card stays open. */
  async function setExempt(on: boolean) {
    if (!user) return;
    try {
      const res = await run("exempt", (k) => api.admin.setScheduleExempt(user.id, on, k),
        on ? "Освобождён от графика" : "График снова требуется");
      if (res) {
        if (on && res.cleared > 0) toast.success(`Прощено неотмеченных дней: ${res.cleared}`);
        onUpdated(res.user);
      }
    } catch {
      /* toast shown */
    }
  }

  /** 09.12: «Не показывать в распределении» — человек вне списка распределения у всех, включая себя. */
  async function setAssignExempt(on: boolean) {
    if (!user) return;
    try {
      const res = await run("assign-exempt", (k) => api.admin.setAssignExempt(user.id, on, k),
        on ? "Убран из распределения" : "Возвращён в распределение");
      if (res) onUpdated(res.user);
    } catch {
      /* toast shown */
    }
  }

  /** 09.12: «Не учитывать в рейтинге» — человек вне рейтинга LADDER; статус и LP остаются. */
  async function setRatingExempt(on: boolean) {
    if (!user) return;
    try {
      const res = await run("rating-exempt", (k) => api.admin.setRatingExempt(user.id, on, k),
        on ? "Убран из рейтинга" : "Возвращён в рейтинг");
      if (res) onUpdated(res.user);
    } catch {
      /* toast shown */
    }
  }

  /** 10.12: «Не включать в аналитику» — человек вне списка людей, командных итогов и экспорта аналитики. */
  async function setAnalyticsExempt(on: boolean) {
    if (!user) return;
    try {
      const res = await run("analytics-exempt", (k) => api.admin.setAnalyticsExempt(user.id, on, k),
        on ? "Убран из аналитики" : "Возвращён в аналитику");
      if (res) onUpdated(res.user);
    } catch {
      /* toast shown */
    }
  }

  /** 12.12: «Не учитывать в выплатах» — человек вообще не появляется в мастере выплат; долги и история остаются. */
  async function setPayoutExempt(on: boolean) {
    if (!user) return;
    try {
      const res = await run("payout-exempt", (k) => api.admin.setPayoutExempt(user.id, on, k),
        on ? "Убран из выплат" : "Возвращён в выплаты");
      if (res) onUpdated(res.user);
    } catch {
      /* toast shown */
    }
  }

  /** 11.12: «Показывать объём прошлых дней» — в «Графике» виден факт прошлых дней против лимита; запись не меняется. */
  async function setLimitsHistory(on: boolean) {
    if (!user) return;
    try {
      const res = await run("limits-history", (k) => api.admin.setLimitsHistory(user.id, on, k),
        on ? "Объём прошлых дней виден" : "Объём прошлых дней скрыт");
      if (res) onUpdated(res.user);
    } catch {
      /* toast shown */
    }
  }

  /** 25.12 (ТЗ «Пешеходы» №6): «Обновить юзернейм» — Telegram переспрашивается на сервере; карточка показывает
   * свежее значение. У кого чат с ботом не заведён — понятная ошибка (открыть профиль по ID). */
  async function refreshUsername() {
    if (!user) return;
    try {
      const res = await run("refresh-username", (k) => api.admin.refreshUsername(user.id, k), "Юзернейм обновлён");
      if (res) onUpdated(res.user);
    } catch {
      /* toast shown */
    }
  }

  /** 25.12 (ТЗ «Пешеходы» №6): «Напомнить про username» — кнопка видна, только когда username нет. */
  async function remindUsername() {
    if (!user) return;
    try {
      await run("remind-username", (k) => api.admin.remindUsername(user.id, k), "Напоминание отправлено");
    } catch {
      /* toast shown */
    }
  }

  /** 18.11: the superiors switch «Работаю» here; the card stays open and updates the person's row. */
  async function setWork(working: boolean) {
    if (!user) return;
    try {
      const res = await run("work-status", (k) => api.admin.setUserWorkStatus(user.id, working ? "working" : "not_working", k),
        working ? "Статус: работает" : "Статус: не работает");
      if (res) onUpdated(res.user);
    } catch {
      /* toast shown */
    }
  }

  const statusText = !user
    ? ""
    : user.status === "pending"
      ? "Ждёт решения"
      : user.status === "rejected"
        ? "Заявка отклонена"
        : ROLE_TITLES[user.role];

  return (
    <>
      <Drawer
        open={!!user}
        onOpenChange={(o) => {
          if (!o) {
            setPausing(false);
            setMoney(false);
            setDeleting(false);
            setReason("");
            setDangerFor(null);
            onClose();
          }
        }}
        direction={wide ? "right" : "bottom"}
        repositionInputs={false}
      >
        <DrawerContent
          className={cn(
            "border-0 bg-card",
            wide ? "w-[26rem] max-w-[26rem] sm:max-w-[26rem]" : "mx-auto max-h-[92dvh] max-w-2xl rounded-t-[1.75rem]",
          )}
        >
          {user && (
            <div className={cn("overflow-y-auto px-5", wide ? "h-full py-8" : "pb-safe pt-2")}>
              <div className="flex items-start gap-4">
                <Avatar user={user} className={cn("size-16 rounded-2xl text-xl", state === "blocked" && "bg-muted text-muted-foreground")} />
                <div className="min-w-0 flex-1">
                  <DrawerTitle className="font-display text-xl font-semibold">{user.name}</DrawerTitle>
                  <DrawerDescription>
                    {user.username ? `@${user.username}, ` : "Без username · "}ID {user.telegram_id}
                  </DrawerDescription>
                  <button className="mt-1 inline-flex min-h-6 items-center text-sm font-semibold text-primary underline-offset-2 hover:underline"
                          onClick={() => openProfile(user.username, user.telegram_id, `${user.name}`)}>
                    Открыть профиль в Telegram
                  </button>
                  {/* 25.12 (ТЗ «Пешеходы» №6): «Обновить юзернейм» — переспросить Telegram; «Напомнить» — только
                      когда username нет. Обновление пишется в журнал (старое → новое). */}
                  {canProfiles && (
                    <div className="mt-1.5 flex flex-wrap gap-x-4 gap-y-1 text-sm">
                      <button className="inline-flex min-h-6 items-center gap-1.5 font-semibold text-primary underline-offset-2 hover:underline"
                              disabled={!!busy} onClick={() => void refreshUsername()}>
                        {busy === "refresh-username" && <LoaderCircle className="size-3.5 animate-spin" />}
                        {busy !== "refresh-username" && <RefreshCw className="size-3.5" />} Обновить юзернейм
                      </button>
                      {!user.username && (
                        <button className="inline-flex min-h-6 items-center font-semibold text-primary underline-offset-2 hover:underline"
                                disabled={!!busy} onClick={() => void remindUsername()}>
                          {busy === "remind-username" && <LoaderCircle className="size-3.5 animate-spin" />} Напомнить про username
                        </button>
                      )}
                    </div>
                  )}
                </div>
                {wide && (
                  <DrawerClose className="grid size-9 place-items-center rounded-full bg-muted" aria-label="Закрыть">
                    <X className="size-4" />
                  </DrawerClose>
                )}
              </div>

              {/* 25.12 (ТЗ «Пешеходы» №16): «Позвонить» по подтверждённому основному номеру — попытка и результат
                  идут в ту же историю обзвона (call_log); номер уезжает — «Данные» перечитываются */}
              {canCall && (
                <HeaderCall userId={user.id} name={user.name} onContactsChanged={() => setContactsTick((t) => t + 1)} />
              )}

              {state !== "active" && (
                <div className={cn("mt-5 flex items-start gap-3 rounded-2xl p-4",
                  state === "paused" ? "bg-wait-soft text-wait" : "bg-cancel-soft text-cancel")}>
                  {state === "paused" ? <Pause className="mt-0.5 size-4 shrink-0" /> : <Ban className="mt-0.5 size-4 shrink-0" />}
                  <div className="text-sm">
                    <p className="font-semibold">
                      {state === "paused" ? "На паузе" : user.hidden ? "Заблокирован · скрыт из команды" : "Заблокирован"}
                    </p>
                    {user.state_reason && <p className="mt-0.5 text-foreground/80">{user.state_reason}</p>}
                  </div>
                </div>
              )}

              <dl className="mt-6 grid grid-cols-2 gap-4 text-[15px]">
                <div>
                  <dt className="text-xs text-muted-foreground">Роль</dt>
                  <dd className="mt-0.5 font-semibold">{statusText}</dd>
                </div>
                {user.network && (
                  <div>
                    <dt className="text-xs text-muted-foreground">Сеть</dt>
                    <dd className="mt-0.5 font-semibold">{user.network}</dd>
                  </div>
                )}
                {user.created_at && (
                  <div>
                    <dt className="text-xs text-muted-foreground">В системе с</dt>
                    <dd className="mt-0.5 font-semibold">{dayMonth(user.created_at.slice(0, 10))}</dd>
                  </div>
                )}
              </dl>

              {/* 25.12 (ТЗ «Меньше кнопок», §4): one sheet, four tabs — «Статус», «Деньги», «Права», «Данные»; a tab with
                  nothing to show is not drawn. At the opening only the status is on the screen: «Работаю», the
                  exceptions one line each, the norm and the pause. The panes are hidden, not unmounted, so an open
                  form and the loaded data survive a switch. The block, the delete and the hiding stand behind
                  «Опасные действия» — with the same confirmations as before. */}
              <SegmentTabs className="mt-5" tabs={tabs} active={tab}
                           onPick={(t) => setPicked({ id: user.id, tab: t })} />

              <div className={tab === "status" ? undefined : "hidden"}>
                {/* 18.11: «Работаю» switches only whoever stands above the person — the employee themself can't */}
                {canWork && (
                  <label className="mt-4 flex cursor-pointer items-center gap-3 rounded-2xl bg-muted/50 px-4 py-3">
                    <span className="min-w-0 flex-1">
                      <span className="block text-[15px] font-semibold">Статус работы</span>
                      <span className="block text-xs text-muted-foreground">
                        {user.work_status === "working"
                          ? "Работает — напоминания о сменах включены"
                          : user.account_state === "paused"
                            ? "На паузе — «Работаю» включится после снятия паузы"
                            : "Не работает — напоминания выключены, запись в график закрыта"}
                      </span>
                    </span>
                    {busy === "work-status" && <LoaderCircle className="size-4 animate-spin text-muted-foreground" />}
                    <Switch checked={user.work_status === "working"} disabled={!!busy || user.account_state === "paused"}
                            onCheckedChange={(v) => setWork(v)} />
                  </label>
                )}

                {/* The exceptions (решение владельца 5): one meaning, one wording — «участвует»; the explanation
                    opens by «i». Only the switch is turned over: the data and the server are as before. */}
                {canWork && (
                  <div className="mt-4">
                    <ExceptionRow title="Отмечает график" on={!user.schedule_exempt} busy={!!busy} spinning={busy === "exempt"}
                                  onFlip={(v) => setExempt(!v)}
                                  text="Отметки в «Графике», напоминания о сменах, штрафы за неотмеченные дни и норму выходов. Выключено — в «Дне» не подсвечивается, напоминаний и штрафов за график нет." />
                  </div>
                )}
                {rows && (
                  <div className="mt-4 space-y-2.5">
                    <ExceptionRow title="Участвует в распределении" on={!user.assign_exempt} busy={!!busy} spinning={busy === "assign-exempt"}
                                  onFlip={(v) => setAssignExempt(!v)}
                                  text="Виден в «Распределении» — у всех, включая себя. Выключено — пропадает из списков распределения; смены в «Дне» и история остаются." />
                    <ExceptionRow title="Участвует в рейтинге" on={!user.rating_exempt} busy={!!busy} spinning={busy === "rating-exempt"}
                                  onFlip={(v) => setRatingExempt(!v)}
                                  text="Попадает в рейтинг LADDER («Мотивация → LADDER»). Статус, LP и история остаются. Скрытые из команды исключены из рейтинга автоматически." />
                    <ExceptionRow title="Участвует в аналитике" on={!user.analytics_exempt} busy={!!busy} spinning={busy === "analytics-exempt"}
                                  onFlip={(v) => setAnalyticsExempt(!v)}
                                  text="Попадает в аналитику целиком: список людей, командные итоги и экспорт. Скрытые и заблокированные исключены автоматически." />
                    <ExceptionRow title="Показывать объём прошлых дней" on={!!user.limits_history} busy={!!busy} spinning={busy === "limits-history"}
                                  onFlip={setLimitsHistory}
                                  text="В «Графике» у человека видно, сколько сделано за каждый прошедший день («430 из 400»), а не только «лимит заполнен». Запись и лимиты не меняются." />
                  </div>
                )}

                {/* ТЗ 12.4: a personal norm of work days a week */}
                {approved && !isSelf && !user.is_owner && ["employee", "trainer", "instructor"].includes(user.role) && caps.includes("review") && (
                  <NormPicker user={user} onUpdated={onUpdated} />
                )}

                {/* 25.12 (ТЗ «Пешеходы» №14): the «Дисциплина» block — the repeats by category; only numbers,
                    the fine stays the human's decision (the header and the contacts are not touched here) */}
                {approved && !isSelf && caps.includes("review") && <DisciplineBlock userId={user.id} />}

                <div className="mt-6 space-y-2.5">
                  {user.status === "pending" && user.candidate && (
                    <p className="text-center text-sm text-muted-foreground">Кандидат с анкетой — решение в «Онбординге».</p>
                  )}
                  {user.status === "pending" && canDecide && !user.candidate && (
                    <>
                      <Button className="press h-14 w-full rounded-2xl text-base font-semibold" disabled={!!busy}
                              onClick={() => act("allow", (k) => api.admin.setAccess(user.id, true, k), "Заявка принята")}>
                        {busy === "allow" && <LoaderCircle className="animate-spin" />} Открыть доступ
                      </Button>
                      <Button variant="secondary" className="press h-12 w-full rounded-2xl text-[15px] font-semibold" disabled={!!busy}
                              onClick={() => act("deny", (k) => api.admin.setAccess(user.id, false, k), "Заявка отклонена")}>
                        Отклонить
                      </Button>
                    </>
                  )}
                  {user.status === "rejected" && canDecide && (
                    <Button className="press h-14 w-full rounded-2xl text-base font-semibold" disabled={!!busy}
                            onClick={() => act("reopen", (k) => api.admin.setAccess(user.id, true, k), "Доступ открыт")}>
                      {busy === "reopen" && <LoaderCircle className="animate-spin" />} Вернуть доступ
                    </Button>
                  )}

                  {canPause && state === "paused" && (
                    <Button className="press h-14 w-full rounded-2xl text-base font-semibold" disabled={!!busy}
                            onClick={() => act("resume", (k) => api.admin.setState(user.id, "active", null, k), "Пауза снята")}>
                      {busy === "resume" ? <LoaderCircle className="animate-spin" /> : <Play />} Снять паузу
                    </Button>
                  )}
                  {canPause && state === "active" && !pausing && (
                    <Button variant="secondary" className="press h-12 w-full rounded-2xl text-[15px] font-semibold" disabled={!!busy}
                            onClick={() => setPausing(true)}>
                      <Pause /> Поставить на паузу
                    </Button>
                  )}
                  {pausing && (
                    <div className="row-in space-y-2.5 rounded-2xl bg-wait-soft p-4">
                      <p className="text-sm font-semibold text-wait">Пауза: новые смены недоступны, статус — «Не работаю»</p>
                      <ReasonChips kind="pause" value={reason} onPick={setReason} />
                      <textarea rows={2} autoFocus value={reason} onChange={(e) => setReason(e.target.value.slice(0, 300))}
                                placeholder="Причина, например «больничный до 25.10»"
                                className="w-full resize-none rounded-xl border-0 bg-card px-3 py-2.5 text-[15px] outline-none focus:ring-2 focus:ring-ring/25" />
                      <div className="flex gap-2">
                        <Button className="press h-11 flex-1 rounded-xl font-semibold" disabled={!!busy || !reason.trim()}
                                onClick={() => act("pause", (k) => api.admin.setState(user.id, "paused", reason.trim(), k), "На паузе")}>
                          {busy === "pause" && <LoaderCircle className="animate-spin" />} Поставить на паузу
                        </Button>
                        <Button variant="ghost" className="h-11 rounded-xl" onClick={() => { setPausing(false); setReason(""); }}>
                          Отмена
                        </Button>
                      </div>
                    </div>
                  )}

                  {/* a blocked person is let back by a plain button — it is the way out, not a danger */}
                  {canBlock && state === "blocked" && (
                    <Button className="press h-14 w-full rounded-2xl text-base font-semibold" disabled={!!busy}
                            onClick={() => act("unblock", (k) => api.admin.setState(user.id, "active", null, k), "Разблокирован")}>
                      {busy === "unblock" && <LoaderCircle className="animate-spin" />} Разблокировать
                    </Button>
                  )}

                  {/* 25.12: block, delete and hide — only here, behind the disclosure; the confirmations are the same */}
                  {canDanger && (
                    <div className="rounded-2xl bg-cancel-soft/60 p-2">
                      <button type="button" aria-expanded={danger} onClick={() => setDangerFor(danger ? null : user.id)}
                              className="press flex h-11 w-full items-center justify-center gap-2 rounded-xl text-[15px] font-semibold text-muted-foreground">
                        <Ban className="size-4" /> Опасные действия
                        <ChevronRight className={cn("size-4 transition-transform", danger && "rotate-90")} />
                      </button>
                      {danger && (
                        <div className="row-in space-y-1 pt-1">
                          {canBlock && state !== "blocked" && (
                            <Button variant="ghost" className="h-12 w-full rounded-2xl text-[15px] font-semibold text-cancel hover:bg-cancel-soft hover:text-cancel"
                                    disabled={!!busy} onClick={() => { setPausing(false); setReason(""); setBlocking(true); }}>
                              <Ban /> Заблокировать
                            </Button>
                          )}
                          {canDelete && (
                            <Button variant="ghost" className="h-12 w-full rounded-2xl text-[15px] font-semibold text-cancel hover:bg-cancel-soft hover:text-cancel"
                                    disabled={!!busy} onClick={() => setDeleting(true)}>
                              <X /> Удалить аккаунт навсегда
                            </Button>
                          )}
                          {/* 01.12: hiding is not blocking — the person leaves the team lists; the access stays */}
                          {canHide && (
                            <label className="flex cursor-pointer items-center gap-3 rounded-2xl px-4 py-3">
                              <span className="min-w-0 flex-1">
                                <span className="block text-[15px] font-semibold">Скрыт из команды</span>
                                <span className="block text-xs text-muted-foreground">
                                  Не считается в команде, не получает рассылки и напоминания, не показывается в мастере выплат.
                                  Доступ к боту и приложению сохраняется.
                                </span>
                              </span>
                              {(busy === "hide" || busy === "unhide") && <LoaderCircle className="size-4 animate-spin text-muted-foreground" />}
                              <Switch checked={!!user.hidden} disabled={!!busy}
                                      onCheckedChange={(v) => act(v ? "hide" : "unhide", (k) => api.admin.hideUser(user.id, v, k),
                                        v ? "Скрыт из команды" : "Вернул в список")} />
                            </label>
                          )}
                        </div>
                      )}
                    </div>
                  )}

                  {approved && touchable && !caps.includes("roles") && user.role === "employee" && (
                    <p className="pt-1 text-center text-sm text-muted-foreground">Роли и блокировки — у владельца.</p>
                  )}
                  {isSelf && <p className="pt-1 text-center text-sm text-muted-foreground">Это вы.</p>}
                </div>
              </div>

              {hasMoney && (
                <div className={tab === "money" ? undefined : "hidden"}>
                  {canTx && (
                    <div className="mt-4">
                      <Button variant="secondary" className="press h-12 w-full rounded-2xl text-[15px] font-semibold" onClick={() => setMoney((v) => !v)}>
                        <Wallet /> {money ? "Скрыть" : "Штраф, бонус, вычет"}
                      </Button>
                      {money && (
                        <div className="row-in mt-3 rounded-2xl bg-muted/50 p-4">
                          <TxForm userId={user.id} onDone={() => setMoney(false)} />
                        </div>
                      )}
                    </div>
                  )}

                  {/* 01.12 LADDER: manual LP operations (right lp or the lp_manage grant) */}
                  {canLp && (
                    <div className="mt-4">
                      <Button variant="secondary" className="press h-12 w-full rounded-2xl text-[15px] font-semibold" onClick={() => setLp((v) => !v)}>
                        <Coins /> {lp ? "Скрыть" : "LP — начислить / списать"}
                      </Button>
                      {lp && (
                        <div className="row-in mt-3 space-y-3 rounded-2xl bg-muted/50 p-4">
                          <LpBalanceView lp={balanceOf(user.ladder_status, user.lp_total)} />
                          <LpForm userId={user.id} onDone={() => { setLp(false); onChanged(); }} />
                        </div>
                      )}
                    </div>
                  )}

                  {/* anyone who works shifts may get a personal rate — owners too, including themselves */}
                  {approved && caps.includes("money") && (
                    <PersonalRates key={user.id} user={user} onUpdated={onUpdated} />
                  )}
                  {rows && (
                    <div className="mt-4">
                      <ExceptionRow title="Участвует в выплатах" on={!user.payout_exempt} busy={!!busy} spinning={busy === "payout-exempt"}
                                    onFlip={(v) => setPayoutExempt(!v)}
                                    text="Появляется в мастере выплат — в списке и в «Заполнить по фото». Долги и история выплат остаются. Себе можно поставить самому." />
                    </div>
                  )}
                  {approved && <Requisites userId={user.id} />}
                </div>
              )}

              {/* 25.12 (ТЗ «Пешеходы» №10): «Замеры» — промежуточные результаты по скриншотам; шапку карточки
                  и контакты эта вкладка не трогает */}
              {tab === "workchecks" && user && (
                <div>
                  <WorkChecksPane user={user} />
                </div>
              )}

              {hasRights && (
                <div className={tab === "rights" ? undefined : "hidden"}>
                  {canRole && (
                    <div className="mt-4">
                      <p className="mb-2 text-xs text-muted-foreground">Роль</p>
                      <div className="grid grid-cols-2 gap-1 rounded-2xl bg-muted p-1 sm:grid-cols-4">
                        {ROLE_OPTIONS.map((r) => (
                          <button
                            key={r}
                            disabled={!!busy}
                            onClick={() => r !== user.role && act(`role-${r}`, (k) => api.admin.setRole(user.id, r, k), `Роль: ${ROLE_TITLES[r]}`)}
                            className={cn(
                              "press flex h-11 items-center justify-center gap-1.5 rounded-xl text-sm font-semibold transition-colors",
                              user.role === r ? "bg-card text-foreground shadow-lift" : "text-muted-foreground",
                            )}
                          >
                            {busy === `role-${r}` && <LoaderCircle className="size-4 animate-spin" />}
                            {ROLE_TITLES[r]}
                          </button>
                        ))}
                      </div>
                      <p className="mt-2 text-xs leading-relaxed text-muted-foreground">
                        {user.role === "trainer"
                          ? "Тренер видит только свою сеть: смены, отчёты, паузы. Штрафы — через администратора."
                          : user.role === "instructor"
                            ? "Инструктор видит только закреплённых за ним сотрудников (назначаются в «Команда → Сети»): смены, отчёты, паузы. Штрафы — через администратора."
                            : user.role === "admin"
                              ? "Администратор работает со всеми: смены, отчёты, штрафы, рассылки. Без денег и блокировок."
                              : "Сотрудник видит свой график, отчёты и штрафы."}
                      </p>
                    </div>
                  )}
                  {/* 30.11: personal permissions — any admin function except roles/grants */}
                  {canGrants && <Grants key={`g-${user.id}`} user={user} onUpdated={onUpdated} />}
                  {/* the owner alone hands out the right to work with other people's LP */}
                  {canLpManage && (
                    <label className="mt-4 flex cursor-pointer items-center gap-3 rounded-2xl bg-muted/50 px-4 py-3">
                      <span className="min-w-0 flex-1">
                        <span className="block text-[15px] font-semibold">Управление LP</span>
                        <span className="block text-xs text-muted-foreground">
                          Начислять и списывать LP любому сотруднику. Чужие профили и история LP не открываются;
                          аннулирование — только своих операций. Выдаёт только владелец.
                        </span>
                      </span>
                      {busy === "lp-manage" && <LoaderCircle className="size-4 animate-spin text-muted-foreground" />}
                      <Switch checked={!!user.grants?.includes("lp_manage")} disabled={!!busy}
                              onCheckedChange={(v) => act("lp-manage", (k) => api.admin.setGrants(user.id, { lp_manage: v }, k),
                                v ? "Право «Управление LP» выдано" : "Право снято")} />
                    </label>
                  )}
                  {productsOn && approved && caps.includes("products") && <ProductAccess key={`p-${user.id}`} user={user} />}
                  {approved && caps.includes("manuals") && <ManualAccess key={`m-${user.id}`} userId={user.id} />}
                  {approved && caps.includes("registrations") && <TrainingAccess key={`t-${user.id}`} user={user} onChanged={() => onUpdated(user)} />}
                </div>
              )}

              {/* «Данные»: the person's questionnaire, the numbers for calls and their journals */}
              {approved && (
                <div className={tab === "data" ? undefined : "hidden"}>
                  <PersonData key={`d-${user.id}`} userId={user.id} />
                  <ContactsBlock key={`c-${user.id}-${contactsTick}`} userId={user.id} name={user.name} />
                </div>
              )}
            </div>
          )}
        </DrawerContent>
      </Drawer>

      <AlertDialog open={blocking} onOpenChange={(o) => { setBlocking(o); if (!o) setReason(""); }}>
        <AlertDialogContent className="rounded-3xl">
          <AlertDialogHeader>
            <AlertDialogTitle className="font-display">Заблокировать {user?.name}?</AlertDialogTitle>
            <AlertDialogDescription>
              Бот и приложение закроются, рабочие сообщения и напоминания приходить не будут, права будут сняты.
              История и деньги сохранятся, разблокировать можно в любой момент.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <ReasonChips kind="block" value={reason} onPick={setReason} />
          <textarea rows={2} value={reason} onChange={(e) => setReason(e.target.value.slice(0, 300))} placeholder="Причина (обязательно, видна в архиве)"
                    className="w-full resize-none rounded-xl border-0 bg-muted px-3 py-2.5 text-[15px] outline-none focus:ring-2 focus:ring-ring/25" />
          <AlertDialogFooter>
            <AlertDialogCancel className="rounded-xl">Отмена</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              className="rounded-xl"
              disabled={!reason.trim()}
              onClick={() => user && act("block", (k) => api.admin.setState(user.id, "blocked", reason.trim() || null, k), "Заблокирован")}
            >
              Заблокировать
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog open={deleting} onOpenChange={setDeleting}>
        <AlertDialogContent className="rounded-3xl">
          <AlertDialogHeader>
            <AlertDialogTitle className="font-display">Удалить аккаунт {user?.name}?</AlertDialogTitle>
            <AlertDialogDescription>
              Аккаунт и все данные человека (смены, отчёты, штрафы, выплаты, анкеты) будут удалены безвозвратно.
              Итоги прошлых выплат изменятся. Зарегистрироваться заново он сможет только по новой ссылке.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="rounded-xl">Отмена</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              className="rounded-xl"
              onClick={() => user && act("delete", (k) => api.admin.deleteUser(user.id, k), "Аккаунт удалён")}
            >
              {busy === "delete" ? <LoaderCircle className="animate-spin" /> : null} Удалить навсегда
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}

/** SBP requisites in the member card: full for owners, masked for everyone else (ТЗ 10.2). */
function Requisites({ userId }: { userId: number }) {
  const { data } = useLoad(() => api.admin.userPaymentProfile(userId), [userId]);
  if (!data) return null;
  const p = data.profile;
  return (
    <div className="mt-5 rounded-2xl bg-muted/60 px-4 py-3 text-sm">
      <p className="text-xs text-muted-foreground">Реквизиты СБП</p>
      {p ? (
        <p className="mt-0.5 font-semibold">
          {p.bank}, <span className="tabular">{p.phone}</span>
          {p.recipient && <span className="block font-normal text-muted-foreground">{p.recipient}</span>}
        </p>
      ) : (
        <p className="mt-0.5 font-semibold text-wait">не заполнены</p>
      )}
    </div>
  );
}

/** 25.12 (ТЗ «Пешеходы» №14): the «Дисциплина» block of the person's card — the repeats of each category over the
 * settings' window; counters only, a fine is always the human's own decision. */
function DisciplineBlock({ userId }: { userId: number }) {
  const { data } = useLoad(() => api.admin.violationsSummary(userId), [userId]);
  if (!data) return null;
  const s = data.summary;
  const rows: [string, number][] = [
    [data.titles.weekly ?? "норма выходов", s.weekly],
    [data.titles.unmarked ?? "не отметил график", s.unmarked],
    [data.titles.report ?? "неявка / не сдан отчёт", s.report],
    [data.titles.underwork ?? "не выполнил объём", s.underwork],
  ];
  return (
    <div className="mt-4 rounded-2xl bg-muted/50 px-4 py-3">
      <span className="block text-[15px] font-semibold">Дисциплина</span>
      <span className="block text-xs text-muted-foreground">
        Нарушения за {data.window_days} {plural(data.window_days, "день", "дня", "дней")} — подсказка при выборе штрафа,
        сумма не меняется сама
      </span>
      <ul className="mt-2 space-y-1 text-sm">
        {rows.map(([title, n]) => (
          <li key={title} className="flex items-center justify-between gap-3">
            <span className="min-w-0 truncate text-muted-foreground">{title}</span>
            <span className={cn("shrink-0 font-semibold tabular", n >= 3 && "text-wait")}>{n}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** ТЗ 12.4: a personal norm of work days a week — over the common one, or none at all. */
function NormPicker({ user, onUpdated }: { user: User; onUpdated: (u: User) => void }) {
  const { busy, run } = useAction();
  const value = user.min_weekly_shifts == null ? "common" : String(user.min_weekly_shifts);
  return (
    <label className="mt-4 flex items-center gap-3 rounded-2xl bg-muted/50 px-4 py-3">
      <span className="min-w-0 flex-1">
        <span className="block text-[15px] font-semibold">Норма выходов в неделю</span>
        <span className="block text-xs text-muted-foreground">Меньше — заявка в «Дисциплину» по понедельникам</span>
      </span>
      {busy && <LoaderCircle className="size-4 animate-spin text-muted-foreground" />}
      {/* 25.12: the common select of the settings (one chevron, one focus ring) instead of the bare system one */}
      <SelectField
        ariaLabel="Норма выходов в неделю"
        value={value}
        className="w-32 shrink-0"
        onChange={async (v) => {
          const norm = v === "common" ? null : Number(v);
          try {
            const res = await run("norm", (k) => api.admin.setNorm(user.id, norm, k),
              norm == null ? "Действует общая норма" : norm === 0 ? "Норма выходов отключена" : `Личная норма: ${norm} в неделю`);
            if (res) onUpdated(res.user);
          } catch {
            /* toast shown */
          }
        }}
      >
        <option value="common">Общая</option>
        <option value="0">Без нормы</option>
        {[1, 2, 3, 4, 5, 6, 7].map((n) => (
          <option key={n} value={n}>{n} {n === 1 ? "день" : n < 5 ? "дня" : "дней"}</option>
        ))}
      </SelectField>
    </label>
  );
}

/** 25.12 (ТЗ «Меньше кнопок», §4): an exception of the member card — one line, the explanation opens by «i».
 * Before, every such toggle carried two or three lines under it, and the card grew into a long ribbon. */
function ExceptionRow({ title, text, on, busy, spinning, onFlip }: {
  title: string; text: string; on: boolean; busy: boolean; spinning: boolean; onFlip: (on: boolean) => void;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div className="rounded-2xl bg-muted/50 px-4 py-3">
      <div className="flex items-center gap-3">
        <span className="min-w-0 flex-1 text-[15px] font-semibold">{title}</span>
        <button type="button" aria-label={open ? "Скрыть пояснение" : "Что это"} aria-expanded={open}
                onClick={() => setOpen((v) => !v)}
                className={cn("grid size-7 shrink-0 place-items-center rounded-full text-xs font-bold transition-colors",
                              open ? "bg-foreground/15 text-foreground" : "bg-card text-muted-foreground")}>
          i
        </button>
        {spinning && <LoaderCircle className="size-4 animate-spin text-muted-foreground" />}
        <Switch checked={on} disabled={busy} aria-label={title} onCheckedChange={onFlip} />
      </div>
      {open && <p className="mt-2 text-xs leading-relaxed text-muted-foreground">{text}</p>}
    </div>
  );
}

/** Owner only (customer round B): a personal rate over the network's/common one and «не применять налог на лень». */
const PERSON_LABEL: Record<string, string> = { last_name: "Фамилия", first_name: "Имя", middle_name: "Отчество", age: "Возраст",
  metro: "Метро", min_days: "Мин. дней", work_days: "Удобные дни", phone: "Телефон", bank: "Банк", bank_name: "Название банка",
  recipient: "Получатель" };
const WD = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"];
const shown = (k: string, v: unknown) => v == null || v === "" ? "—" : k === "work_days" && Array.isArray(v) ? v.map((i) => WD[i as number]).join(", ") : String(v);

/** ТЗ 28.10 §7: «Изменения профилей» — what the employee proposes against what is current; approve or reject with a reason. */
function ProfileRequests({ onDone }: { onDone: () => void }) {
  const { data, setData } = useLoad(() => api.admin.profileRequests(), []);
  const [rejecting, setRejecting] = useState<number | null>(null);
  const { busy, run } = useAction();
  if (!data || data.items.length === 0) return null;
  const decide = async (id: number, approve: boolean, reason: string | null) => {
    try {
      const res = await run(`d${id}`, (k) => api.admin.decideProfile(id, approve, reason, k), approve ? "Одобрено" : "Отклонено");
      if (res) {
        setData(res);
        setRejecting(null);
        onDone();
      }
    } catch {
      /* toast shown */
    }
  };
  return (
    <section className="space-y-3 rounded-3xl bg-wait-soft p-4 md:p-5">
      <h2 className="font-semibold text-wait">Изменения профилей: {data.items.length}</h2>
      <ul className="space-y-2">
        {data.items.map((r) => (
          <li key={r.id} className="space-y-2 rounded-2xl bg-card p-3">
            <p className="font-semibold">
              <button className="underline-offset-2 hover:underline" onClick={() => openProfile(r.username, r.telegram_id, r.name)}>{r.name}</button>
              <span className="font-normal text-muted-foreground"> · {r.kind === "profile" ? "профиль" : r.kind === "contacts" ? "контакты для связи" : "реквизиты"} · {r.created_at.slice(8, 10)}.{r.created_at.slice(5, 7)}</span>
            </p>
            {r.kind === "contacts" ? (
              // 10.12: the reviewer calls the number, makes sure it is that person — and confirms
              <div className="space-y-2">
                <p className="text-sm text-muted-foreground">Позвоните по номеру, убедитесь, что это нужный человек, и подтвердите.</p>
                <div className="flex flex-wrap gap-2">
                  {(r.data as { contacts: { phone: string; pretty?: string; label?: string | null }[] }).contacts.map((c, i) => (
                    <PhonePill key={i} pretty={c.pretty ?? c.phone} tel={`tel:${c.phone}`} label={i === 0 ? "основной" : c.label ?? undefined} name={r.name} solid={i === 0} />
                  ))}
                </div>
                {r.old && (r.old as { contacts: unknown[] }).contacts.length > 0 && (
                  <p className="text-xs text-muted-foreground">
                    Сейчас: {(r.old as { contacts: { pretty?: string; phone: string }[] }).contacts.map((c) => c.pretty ?? c.phone).join(", ")}
                  </p>
                )}
              </div>
            ) : (
            <dl className="grid gap-1 text-sm">
              {Object.entries(r.data).map(([k, v]) => {
                const old = r.old?.[k];
                const changed = JSON.stringify(old) !== JSON.stringify(v);
                return (
                  <div key={k} className="flex gap-2">
                    <dt className="w-28 shrink-0 text-muted-foreground">{PERSON_LABEL[k] ?? k}</dt>
                    <dd className={cn("min-w-0 break-words", changed && "font-semibold")}>
                      {changed && r.old ? <><span className="text-muted-foreground line-through">{shown(k, old)}</span> → </> : null}{shown(k, v)}
                    </dd>
                  </div>
                );
              })}
            </dl>
            )}
            <div className="flex gap-2">
              <Button size="sm" className="h-9 rounded-xl" disabled={!!busy} onClick={() => decide(r.id, true, null)}>Одобрить</Button>
              <Button size="sm" variant="secondary" className="h-9 rounded-xl" onClick={() => setRejecting(rejecting === r.id ? null : r.id)}>Отклонить</Button>
            </div>
            {rejecting === r.id && (
              <ReasonForm kind="reject_request" busy={!!busy} confirm="Отклонить — сотрудник увидит причину"
                          onSave={(reason) => decide(r.id, false, reason)} />
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

/** «📢 Напомнить о заполнении»: shows how many get it and asks before sending (ТЗ 28.10 §7). */
function Reminder() {
  const [preview, setPreview] = useState<{ count: number; names: string[]; text: string } | null>(null);
  const { busy, run } = useAction();
  return (
    <>
      <Button variant="secondary" className="press h-11 w-full rounded-2xl font-semibold" disabled={!!busy}
              onClick={async () => setPreview(await api.admin.reminderPreview())}>
        {busy ? <LoaderCircle className="animate-spin" /> : <Megaphone className="size-4" />} Напомнить о заполнении
      </Button>
      <AlertDialog open={!!preview} onOpenChange={(o) => !o && setPreview(null)}>
        <AlertDialogContent className="rounded-3xl">
          <AlertDialogHeader>
            <AlertDialogTitle className="font-display">
              {preview?.count ? `Отправить ${preview.count} ${preview.count % 10 === 1 && preview.count % 100 !== 11 ? "сотруднику" : "сотрудникам"}?` : "Некому напоминать"}
            </AlertDialogTitle>
            <AlertDialogDescription className="break-words">
              {preview?.count ? `Только тем, у кого профиль, реквизиты или контакты для связи не заполнены или отклонены: ${preview.names.join(", ")}${preview.count > preview.names.length ? "…" : ""}.`
                : "У всех заполнены профиль, реквизиты и контакты для связи."}
            </AlertDialogDescription>
          </AlertDialogHeader>
          {!!preview?.count && <p className="max-h-40 overflow-y-auto rounded-xl bg-muted p-3 text-sm whitespace-pre-wrap">{preview.text}</p>}
          <AlertDialogFooter>
            <AlertDialogCancel className="rounded-xl">Отмена</AlertDialogCancel>
            {!!preview?.count && (
              <AlertDialogAction className="rounded-xl" onClick={async () => {
                try {
                  const res = await run("remind", (k) => api.admin.sendReminder(k));
                  if (res) toast.success(`Отправлено: ${res.sent} из ${res.count}`);
                } catch {
                  /* toast shown */
                }
              }}>Отправить</AlertDialogAction>
            )}
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}

/** The employee's data in their card: state, the change log; owners and admins may edit at once (§7). */
function PersonData({ userId }: { userId: number }) {
  const { data, setData } = useLoad(() => api.admin.userProfile(userId), [userId]);
  const [editing, setEditing] = useState(false);
  const [log, setLog] = useState(false);
  const { busy, run } = useAction();
  if (!data) return null;
  const p = data.profile;
  return (
    <div className="mt-4 space-y-2 rounded-2xl bg-muted/50 px-4 py-3">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[15px] font-semibold">Данные сотрудника</span>
        <StatusPill status={data.state.status} />
      </div>
      <p className="text-sm break-words">
        {[p.last_name, p.first_name, p.middle_name ? `${p.middle_name[0]}.` : ""].filter(Boolean).join(" ")}{p.age ? ` · ${p.age} лет` : ""}{p.metro ? ` · м. ${p.metro}` : ""}
        {p.min_days ? ` · от ${p.min_days} дн. (${p.work_days.map((i) => WD[i]).join(", ")})` : ""}
      </p>
      {data.missing.length > 0 && <p className="text-xs text-muted-foreground">Не заполнено: {data.missing.join(", ").toLowerCase()}</p>}
      {data.can_edit && !editing && (
        <button className="text-xs font-semibold text-primary" onClick={() => setEditing(true)}>Изменить сразу</button>
      )}
      {editing && (
        <PersonForm initial={data.draft} busy={!!busy} submitLabel="Сохранить без согласования"
                    onSubmit={async (d) => {
                      try {
                        const res = await run("edit", (k) => api.admin.editUserProfile(userId, d, k), "Данные сохранены");
                        if (res) { setData(res); setEditing(false); }
                      } catch {
                        /* toast shown */
                      }
                    }} />
      )}
      {(data.history?.length ?? 0) > 0 && (
        <button className="block text-xs font-semibold text-primary" onClick={() => setLog((x) => !x)}>{log ? "Скрыть журнал" : "Журнал изменений"}</button>
      )}
      {log && (
        <ul className="space-y-1.5 text-xs text-muted-foreground">
          {data.history!.map((h, i) => (
            <li key={i}>
              {h.at.slice(8, 10)}.{h.at.slice(5, 7)} {h.at.slice(11, 16)} · {h.by} · {h.how}
              {h.new && Object.keys(h.new).filter((k) => JSON.stringify(h.old?.[k as keyof typeof h.old]) !== JSON.stringify(h.new![k as keyof typeof h.new]))
                .map((k) => <span key={k} className="block">{PERSON_LABEL[k]}: {shown(k, h.old?.[k as keyof typeof h.old])} → {shown(k, h.new![k as keyof typeof h.new])}</span>)}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

const CONTACT_STATE: Record<ProfileStatus, { label: string; tone: string }> = {
  complete: { label: "подтверждены", tone: TONE_CHIP.ok },
  incomplete: { label: "нет номера", tone: TONE_CHIP.wait },
  pending: { label: "на проверке", tone: TONE_CHIP.wait },
  rejected: { label: "отклонены", tone: TONE_CHIP.bad },
};

/** 10.12: the numbers the person is called by — right in the card. Whoever holds the right may write them at
 * once (learned by phone, a slip of a finger corrected); the journal keeps who and when.
 * 25.12 (ТЗ «Пешеходы» №16): «Запросить замену номера» — статус, отмена и история запросов здесь же. */
function ContactsBlock({ userId, name }: { userId: number; name?: string }) {
  const { data, setData } = useLoad(() => api.admin.userContacts(userId), [userId]);
  const { data: reqs, reload: reloadReqs } = useLoad(() => api.admin.contactRequests(userId), [userId]);
  const [editing, setEditing] = useState(false);
  const [rows, setRows] = useState<ContactRow[]>([]);
  const [log, setLog] = useState(false);
  const [asking, setAsking] = useState(false);
  const [reason, setReason] = useState("");
  const { busy, run } = useAction();
  if (!data) return null;
  const s = CONTACT_STATE[data.state.status];
  const problem = rowsProblem(rows);
  const items = reqs?.items ?? [];
  const active = items.find((i) => i.status === "sent" || i.status === "waiting");
  const days = (iso: string | null) =>
    iso ? Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 86_400_000)) : null;

  async function request() {
    try {
      await run("contact-request", (k) => api.admin.contactRequest(userId, reason.trim() || null, k),
        "Запрос отправлен — сотрудник получит уведомление");
      setAsking(false);
      setReason("");
      await reloadReqs();
    } catch {
      /* toast shown */
    }
  }

  async function cancel(id: number) {
    try {
      await run(`contact-cancel-${id}`, (k) => api.admin.cancelContactRequest(id, k), "Запрос отменён");
      await reloadReqs();
    } catch {
      /* toast shown */
    }
  }

  return (
    <div className="mt-4 space-y-2 rounded-2xl bg-muted/50 px-4 py-3">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[15px] font-semibold">Контакты для связи</span>
        <span className={cn("rounded-full px-2 py-0.5 text-xs font-semibold", s.tone)}>{s.label}</span>
      </div>
      {editing ? (
        <div className="row-in space-y-3">
          <ContactRows rows={rows} onChange={setRows} disabled={!!busy} />
          {problem && <p className="text-xs text-muted-foreground">{problem}</p>}
          <div className="flex gap-2">
            <Button variant="ghost" className="press h-11 flex-1 rounded-2xl font-semibold" disabled={!!busy} onClick={() => setEditing(false)}>Отмена</Button>
            <Button size="sm" className="press h-11 flex-1 rounded-2xl font-semibold" disabled={!!busy || !!problem}
                    onClick={async () => {
                      try {
                        const res = await run("contacts", (k) => api.admin.saveUserContacts(userId, rowsBody(rows), k), "Номера сохранены");
                        if (res) {
                          setData(res);
                          setEditing(false);
                        }
                      } catch {
                        /* toast shown */
                      }
                    }}>
              {busy === "contacts" && <LoaderCircle className="animate-spin" />} Сохранить
            </Button>
          </div>
        </div>
      ) : data.contacts.length > 0 ? (
        <div className="flex flex-wrap gap-2">
          {data.contacts.map((c) => (
            <PhonePill key={c.id} pretty={c.pretty} tel={c.tel} label={c.primary ? "основной" : c.label} name={name} solid={c.primary} />
          ))}
        </div>
      ) : (
        <p className="text-sm text-muted-foreground">
          Номера не указаны — дозвониться нельзя{data.state.status === "pending" ? ", заявка ждёт подтверждения" : ""}.
        </p>
      )}
      {!editing && data.can_edit && (
        <button className="text-xs font-semibold text-primary" onClick={() => { setRows(toRows(data.contacts)); setEditing(true); }}>
          {data.contacts.length ? "Изменить номера" : "Добавить номер"}
        </button>
      )}

      {/* 25.12 (№16): запрос замены номера — статус «Ждёт номер · 3 дня», кнопки и история; единый источник
          номера остаётся user_contacts: заявка закрывается сама, когда номера подтверждены */}
      {data.can_edit && (
        <div className="space-y-2 border-t border-border/70 pt-2">
          {active ? (
            <p className="flex flex-wrap items-center gap-1 text-sm text-wait">
              Запрос замены номера: <b>{active.status_label}</b>
              {days(active.created_at) != null ? <> · {days(active.created_at)} {days(active.created_at) === 1 ? "день" : "дн."}</> : null}
            </p>
          ) : items.length > 0 && items[0].status === "done" ? (
            <p className="text-sm text-muted-foreground">Запрос замены номера: Выполнен</p>
          ) : (
            <p className="text-sm text-muted-foreground">Запрос замены номера: не было</p>
          )}
          <div className="flex flex-wrap gap-2">
            {!active && (
              <Button size="sm" variant="secondary" className="press h-10 rounded-xl px-3 text-sm font-semibold" disabled={!!busy}
                      onClick={() => { setAsking((v) => !v); setReason(""); }}>
                Запросить замену
              </Button>
            )}
            {active && (
              <Button size="sm" variant="ghost" className="press h-10 rounded-xl px-3 text-sm font-semibold text-cancel hover:bg-cancel-soft hover:text-cancel"
                      disabled={!!busy} onClick={() => void cancel(active.id)}>
                {busy === `contact-cancel-${active.id}` && <LoaderCircle className="size-3.5 animate-spin" />} Отменить
              </Button>
            )}
          </div>
          {asking && !active && (
            <div className="row-in space-y-2 rounded-xl bg-card px-3 py-2.5">
              <ReasonChips kind="contact_replacement" value={reason} onPick={setReason}
                           fallback={["Не дозвониться", "Номер не отвечает", "Номер неверный"]} />
              <textarea rows={2} value={reason} onChange={(e) => setReason(e.target.value.slice(0, 200))}
                        placeholder="Причина (необязательно) — увидит сотрудник"
                        className="w-full resize-none rounded-xl border-0 bg-muted px-3 py-2 text-[15px] outline-none focus:ring-2 focus:ring-ring/25" />
              <Button size="sm" className="press h-10 w-full rounded-xl font-semibold" disabled={!!busy} onClick={() => void request()}>
                {busy === "contact-request" && <LoaderCircle className="size-3.5 animate-spin" />} Отправить запрос
              </Button>
            </div>
          )}
          {items.length > 0 && (
            <details className="text-xs text-muted-foreground">
              <summary className="cursor-pointer select-none font-semibold text-primary">История запросов ({items.length})</summary>
              <ul className="mt-1.5 space-y-1">
                {items.map((r) => (
                  <li key={r.id}>
                    {dayMonth(r.created_at.slice(0, 10))} · {r.requested_by ?? "руководитель"} · {r.status_label}
                    {r.reason ? ` · ${r.reason}` : ""}
                    {r.decided_at ? ` · выполнен ${dayMonth(r.decided_at.slice(0, 10))}` : ""}
                    {r.cancelled_at ? ` · отменён ${dayMonth(r.cancelled_at.slice(0, 10))}` : ""}
                  </li>
                ))}
              </ul>
            </details>
          )}
        </div>
      )}

      {!editing && (data.history?.length ?? 0) > 0 && (
        <>
          <button className="block text-xs font-semibold text-primary" onClick={() => setLog((x) => !x)}>{log ? "Скрыть журнал" : "Журнал номеров"}</button>
          {log && (
            <ul className="space-y-1.5 text-xs text-muted-foreground">
              {data.history!.map((h, i) => (
                <li key={i}>
                  {h.at.slice(8, 10)}.{h.at.slice(5, 7)} {h.at.slice(11, 16)} · {h.by} · {h.how}
                  {h.new?.contacts?.length ? <span className="block">{h.new.contacts.join(", ")}</span> : null}
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </div>
  );
}

const CALL_RESULTS: { r: CallResult; label: string }[] = [
  { r: "yes", label: "Выйдет" },
  { r: "no", label: "Не выйдет" },
  { r: "later", label: "Перезвонить" },
  { r: "no_answer", label: "Не берёт" },
];

/** 25.12 (ТЗ «Пешеходы» №16): «Позвонить» в шапке карточки — по подтверждённому основному номеру, тем же
 * механизмом, что в «Обзвоне»: попытка пишется в call_log сразу, страница звонка та же (/api/call?tel=&name=),
 * вернувшись, результат отмечают здесь — он уходит в callResult. */
function HeaderCall({ userId, name, onContactsChanged }: { userId: number; name?: string; onContactsChanged: () => void }) {
  const { data, reload } = useLoad(() => api.admin.userContacts(userId), [userId]);
  const { busy, run } = useAction();
  const [call, setCall] = useState<CallLine | null>(null);
  const main = data?.contacts.find((c) => c.primary) ?? data?.contacts[0];
  if (!main) return null;
  const mainId = main.id;

  const start = () => {
    api.admin.callStart(userId, moscowToday(), mainId, newKey())
      .then((res) => setCall(res.call))
      .catch(() => undefined); // the number is dialled anyway; the result can be marked without the attempt
  };

  async function mark(result: CallResult) {
    haptic("success");
    try {
      const res = await run(`call-${result}`, (k) => api.admin.callResult(userId, moscowToday(), result, mainId, null, k));
      if (res) {
        setCall(res.call ?? call);
        if (res.removed) {
          toast.success(`Номер ${res.removed.pretty} снят — сотрудник получит просьбу указать верный`);
          void reload();
          onContactsChanged();
        }
      }
    } catch {
      /* toast shown */
    }
  }

  return (
    <div className="mt-3 flex flex-wrap items-center gap-2">
      <PhonePill pretty={main.pretty} tel={main.tel} label="основной" name={name} solid onCall={start} copy={false} />
      {call && (
        <div className="flex flex-wrap gap-1.5">
          <span className="self-center text-xs text-muted-foreground">Как дозвонились?</span>
          {CALL_RESULTS.map((x) => (
            <Button key={x.r} size="sm" variant="secondary" className="press h-9 rounded-xl px-3 text-sm font-semibold"
                    disabled={!!busy} onClick={() => void mark(x.r)}>
              {busy === `call-${x.r}` && <LoaderCircle className="size-3.5 animate-spin" />} {x.label}
            </Button>
          ))}
          <Button size="sm" variant="ghost"
                  className="press h-9 rounded-xl px-3 text-sm font-semibold text-cancel hover:bg-cancel-soft hover:text-cancel"
                  disabled={!!busy} onClick={() => void mark("wrong")}>
            {busy === "call-wrong" && <LoaderCircle className="size-3.5 animate-spin" />} Неверный
          </Button>
        </div>
      )}
    </div>
  );
}

/** ТЗ 28.10 §12: which manuals this person reads in «Обучение»; one by one or all back at once. */
function ManualAccess({ userId }: { userId: number }) {
  const { data, setData } = useLoad(() => api.admin.userManuals(userId), [userId]);
  const { busy, run } = useAction();
  if (!data || data.items.length === 0) return null;
  const set = async (manualId: number | null, allow: boolean, ok: string) => {
    try {
      const res = await run(`m${manualId}`, (k) => api.admin.setUserManual(userId, manualId, allow, k), ok);
      if (res) setData(res);
    } catch {
      /* toast shown */
    }
  };
  const any = data.items.some((m) => m.assigned);
  return (
    <div className="mt-4 space-y-2 rounded-2xl bg-muted/50 px-4 py-3">
      <span className="block text-[15px] font-semibold">Методички</span>
      {data.items.map((m) => (
        <label key={m.id} className="flex cursor-pointer items-center gap-3">
          <span className="min-w-0 flex-1 text-[15px] break-words">{m.title}</span>
          <Switch checked={m.assigned} disabled={!!busy} onCheckedChange={(v) => set(m.id, v, v ? "Методичка выдана" : "Доступ к методичке закрыт")} />
        </label>
      ))}
      {any && (
        <button className="text-xs font-semibold text-cancel" disabled={!!busy} onClick={() => set(null, false, "Все методички закрыты")}>
          Закрыть все
        </button>
      )}
    </div>
  );
}

/** ТЗ 28.10 §3: «Обучение» — opened automatically for a candidate's trainer; an admin may give or take it,
 * but not while candidates are still assigned (the server says so). */
function TrainingAccess({ user, onChanged }: { user: User; onChanged: () => void }) {
  const [state, setState] = useState(user.training ?? { granted: false, assigned: 0 });
  const { busy, run } = useAction();
  const on = state.granted || state.assigned > 0;
  return (
    <label className="mt-4 flex cursor-pointer items-center gap-3 rounded-2xl bg-muted/50 px-4 py-3">
      <span className="min-w-0 flex-1">
        <span className="block text-[15px] font-semibold">Раздел «Обучение»</span>
        <span className="block text-xs text-muted-foreground">
          {state.assigned ? `Кандидатов: ${state.assigned} — отключить можно после передачи другому тренеру` : on ? "Доступ открыт" : "Нет доступа"}
        </span>
      </span>
      <Switch checked={on} disabled={!!busy} onCheckedChange={async (v) => {
        try {
          const res = await run("training", (k) => api.admin.trainingAccess(user.id, v, k), v ? "«Обучение» открыто" : "«Обучение» закрыто");
          if (res) {
            setState(res.training);
            onChanged();
          }
        } catch {
          /* toast shown */
        }
      }} />
    </label>
  );
}

/** 30.11: personal permissions — any admin function except roles/grants, granted from the catalog and acting
 * on the whole team like an admin's. Dangerous ones (money, block, global actual) ask for a confirmation. */
function Grants({ user, onUpdated }: { user: User; onUpdated: (u: User) => void }) {
  const { data: catalog } = useLoad(() => api.admin.grantsCatalog(), []);
  const [state, setState] = useState<Capability[]>(user.grants ?? []);
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [confirm, setConfirm] = useState<GrantCatalogItem | null>(null);
  const { busy, run } = useAction();
  const flip = async (item: GrantCatalogItem, v: boolean) => {
    try {
      const res = await run(`grant-${item.capability}`, (k) => api.admin.setGrants(user.id, { [item.capability]: v }, k),
        v ? "Разрешение выдано" : "Разрешение снято");
      if (res) {
        setState(res.grants);
        onUpdated(res.user);
      }
    } catch {
      /* toast shown */
    }
  };
  if (!catalog) return <Skeleton className="mt-4 h-24 rounded-2xl" />;
  // 18.12 (ТЗ онбординга §16): a right implied by an already granted wider one (e.g. «Кандидаты — просмотр» through
  // «Назначение обучения» or «Онбординг») shows as on and names the wider toggle; turning the wider one off frees it
  const byTitle = (cap: Capability) => catalog.items.find((i) => i.capability === cap)?.title ?? cap;
  const impliedBy = (cap: Capability) =>
    catalog.items.filter((i) => i.capability !== cap && state.includes(i.capability) && i.implies.includes(cap));
  return (
    <div className="mt-4 rounded-2xl bg-muted/50 px-4 py-3">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[15px] font-semibold">Личные разрешения</span>
        {state.length > 0 && <span className="shrink-0 text-xs text-muted-foreground">Выдано: {state.length}</span>}
      </div>
      <p className="mt-0.5 text-xs text-muted-foreground">Действуют поверх роли — на всю команду, как у администратора.</p>
      <div className="mt-2 space-y-2">
        {catalog.groups.map((group) => {
          const items = catalog.items.filter((i) => i.group === group);
          const granted = items.filter((i) => state.includes(i.capability) || impliedBy(i.capability).length > 0).length;
          const isOpen = open[group] ?? granted > 0;
          return (
            <div key={group} className="rounded-xl bg-background/60">
              <button type="button" className="flex w-full items-center justify-between gap-2 px-3 py-2.5 text-left"
                      onClick={() => setOpen({ ...open, [group]: !isOpen })}>
                <span className="text-sm font-medium">{group}</span>
                <span className="flex items-center gap-2 text-xs text-muted-foreground">
                  {granted > 0 && <span className="rounded-full bg-primary/10 px-2 py-0.5 font-medium text-primary">{granted}</span>}
                  <ChevronRight className={cn("h-4 w-4 transition-transform", isOpen && "rotate-90")} />
                </span>
              </button>
              {isOpen && (
                <div className="space-y-2.5 px-3 pb-3">
                  {items.map((item) => {
                    const via = impliedBy(item.capability);
                    const on = state.includes(item.capability) || via.length > 0;
                    return (
                      <label key={item.capability} className={cn("flex items-center gap-3", via.length === 0 && "cursor-pointer")}>
                        <span className="min-w-0 flex-1">
                          <span className="block text-[15px]">
                            {item.title}
                            {item.danger && <span className="ml-1.5 text-xs text-destructive">опасное</span>}
                          </span>
                          <span className="block text-xs text-muted-foreground">{item.hint}</span>
                          {via.length > 0 && (
                            <span className="block text-xs font-medium text-primary/80">
                              Включено через «{via.map((x) => byTitle(x.capability)).join("», «")}»
                            </span>
                          )}
                        </span>
                        <Switch checked={on} disabled={!!busy || via.length > 0}
                                onCheckedChange={(v) => (v && item.danger ? setConfirm(item) : flip(item, v))} />
                      </label>
                    );
                  })}
                </div>
              )}
            </div>
          );
        })}
      </div>
      <AlertDialog open={!!confirm} onOpenChange={(o) => { if (!o) setConfirm(null); }}>
        <AlertDialogContent className="rounded-3xl">
          <AlertDialogHeader>
            <AlertDialogTitle className="font-display">Выдать «{confirm?.title}»?</AlertDialogTitle>
            <AlertDialogDescription>
              {user.name} получит это право на всю команду, как у владельца. Действия попадут в журнал и архив —
              отменить их задним числом нельзя. Само право можно снять в любой момент.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="rounded-xl">Отмена</AlertDialogCancel>
            <AlertDialogAction className="rounded-xl" onClick={() => { if (confirm) flip(confirm, true); setConfirm(null); }}>
              Выдать
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

/** ТЗ 27.10 §28: access to «Работа» products — give, take back, the log of changes. 18.11: hidden while the products
 * are switched off. */
function ProductAccess({ user }: { user: User }) {
  const productsOn = useProductsEnabled();
  const { data, setData } = useLoad(() => api.admin.userProducts(user.id), [user.id]);
  const { busy, run } = useAction();
  const [log, setLog] = useState(false);
  if (!productsOn || !data) return null;
  return (
    <div className="mt-4 space-y-3 rounded-2xl bg-muted/50 px-4 py-3">
      <span className="block text-[15px] font-semibold">Работа: продукты</span>
      {data.items.map((p) => (
        <label key={p.product} className="flex cursor-pointer items-center gap-3">
          <span className="min-w-0 flex-1">
            <span className="block text-[15px]">{p.title}</span>
            <span className="block text-xs text-muted-foreground">{p.active ? "Доступ открыт" : "Нет доступа"}</span>
          </span>
          <Switch checked={p.active} disabled={!!busy} onCheckedChange={async (v) => {
            try {
              const res = await run("product", (k) => api.admin.setUserProduct(user.id, p.product, v, k),
                v ? `Доступ к «${p.title}» выдан` : `Доступ к «${p.title}» закрыт`);
              if (res) setData(res);
            } catch {
              /* toast shown */
            }
          }} />
        </label>
      ))}
      {data.history.length > 0 && (
        <button className="text-xs font-semibold text-primary" onClick={() => setLog((x) => !x)}>{log ? "Скрыть журнал" : "Журнал изменений"}</button>
      )}
      {log && (
        <ul className="space-y-1 text-xs text-muted-foreground">
          {data.history.map((h, i) => (
            <li key={i}>
              {h.title}: выдан {h.granted_at.slice(8, 10)}.{h.granted_at.slice(5, 7)}{h.granted_by ? ` (${h.granted_by})` : ""}
              {h.revoked_at ? `, закрыт ${h.revoked_at.slice(8, 10)}.${h.revoked_at.slice(5, 7)}${h.revoked_by ? ` (${h.revoked_by})` : ""}` : ""}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** ТЗ 27.10 §24: a trainer's or an instructor's own rate per piece of their people (over the ladder and the common one). */
function OwnCommission({ user, save, busy }: {
  user: User; busy: boolean;
  save: (body: Parameters<typeof api.admin.setUserRates>[1], ok: string) => Promise<void>;
}) {
  const saved = user.personal_commission != null ? String(user.personal_commission) : "";
  const [value, setValue] = useState(saved);
  const whose = user.role === "trainer" ? "сети" : "своих людей";
  return (
    <>
      <div className="flex items-center gap-3">
        <span className="min-w-0 flex-1">
          <span className="block text-[15px] font-semibold">{user.role === "trainer" ? "Ставка тренера" : "Ставка инструктора"}</span>
          <span className="block text-xs text-muted-foreground">
            ₽ за штуку {whose}. Пусто — по лестнице сети или общая. Вместе тренер и инструктор получают не больше дельты (150 ₽ − общая ставка).
          </span>
        </span>
        <div className="relative w-24 shrink-0">
          <input inputMode="numeric" aria-label="Ставка с объёма, ₽ за штуку" placeholder="лестница" value={value}
                 onChange={(e) => setValue(e.target.value.replace(/\D/g, "").slice(0, 6))}
                 className="h-10 w-full rounded-xl border-0 bg-card pr-7 pl-3 text-sm font-semibold tabular outline-none focus:ring-2 focus:ring-ring/25" />
          <span className="absolute top-1/2 right-2.5 -translate-y-1/2 text-xs text-muted-foreground">₽</span>
        </div>
      </div>
      {value !== saved && (
        <Button size="sm" className="press h-9 w-full rounded-xl" disabled={busy}
                onClick={() => save(value ? { personal_commission: Number(value) } : { clear_personal_commission: true },
                  value ? `Ставка с объёма: ${value} ₽ за штуку` : "Ставка с объёма — по лестнице")}>
          Сохранить ставку с объёма
        </Button>
      )}
    </>
  );
}

function PersonalRates({ user, onUpdated }: { user: User; onUpdated: (u: User) => void }) {
  const { busy, run } = useAction();
  // 25.12 (ТЗ «Пешеходы» №7): конвертация копилки налога на лень в штрафные единицы — с предпросмотром
  const [convertOpen, setConvertOpen] = useState(false);
  const [rate, setRate] = useState(user.personal_rate != null ? String(user.personal_rate) : "");
  const saved = user.personal_rate != null ? String(user.personal_rate) : "";
  async function save(body: Parameters<typeof api.admin.setUserRates>[1], ok: string) {
    try {
      const res = await run("rates", (k) => api.admin.setUserRates(user.id, body, k), ok);
      if (res) onUpdated(res.user);
    } catch {
      /* toast shown */
    }
  }
  // 19.11: the toggle reports what was forgiven on the spot — the backlog goes away with one switch
  async function fines(on: boolean) {
    try {
      const res = await run("fines", (k) => api.admin.setUserRates(user.id, { fines_exempt: on }, k),
        on ? "Автоматические штрафы не применяются" : "Автоматические штрафы применяются");
      if (res) {
        const c = res.cleared;
        if (on && c && (c.violations || c.no_shows)) {
          toast.success(`Прощено сразу: нарушений — ${c.violations}, неявок — ${c.no_shows}`);
        }
        onUpdated(res.user);
      }
    } catch {
      /* toast shown */
    }
  }
  return (
    <div className="mt-4 space-y-3 rounded-2xl bg-muted/50 px-4 py-3">
      <div className="flex items-center gap-3">
        <span className="min-w-0 flex-1">
          <span className="block text-[15px] font-semibold">Личная ставка</span>
          <span className="block text-xs text-muted-foreground">Пусто — общая ставка. Видит и меняет только владелец</span>
        </span>
        <div className="relative w-24 shrink-0">
          <input inputMode="numeric" aria-label="Личная ставка, ₽ за штуку" placeholder="общая" value={rate}
                 onChange={(e) => setRate(e.target.value.replace(/\D/g, "").slice(0, 6))}
                 className="h-10 w-full rounded-xl border-0 bg-card pr-7 pl-3 text-sm font-semibold tabular outline-none focus:ring-2 focus:ring-ring/25" />
          <span className="absolute top-1/2 right-2.5 -translate-y-1/2 text-xs text-muted-foreground">₽</span>
        </div>
      </div>
      {rate !== saved && (
        <Button size="sm" className="press h-9 w-full rounded-xl" disabled={!!busy}
                onClick={() => save(rate ? { personal_rate: Number(rate) } : { clear_personal_rate: true },
                  rate ? `Личная ставка: ${rate} ₽ за штуку` : "Личная ставка снята")}>
          {busy && <LoaderCircle className="animate-spin" />} Сохранить ставку
        </Button>
      )}
      {(user.role === "trainer" || user.role === "instructor") && <OwnCommission user={user} save={save} busy={!!busy} />}
      <label className="flex cursor-pointer items-center gap-3">
        <span className="min-w-0 flex-1">
          <span className="block text-[15px] font-semibold">Не применять налог на лень</span>
          <span className="block text-xs text-muted-foreground">Полная ставка, даже если за день сделано меньше порога</span>
        </span>
        <Switch checked={!!user.lazy_exempt} disabled={!!busy}
                onCheckedChange={(v) => save({ lazy_exempt: v }, v ? "Налог на лень не применяется" : "Налог на лень применяется")} />
      </label>
      {/* 19.11: «без штрафов» — the automatic fines don't apply to this person; enabling forgives the backlog */}
      <label className="flex cursor-pointer items-center gap-3">
        <span className="min-w-0 flex-1">
          <span className="block text-[15px] font-semibold">Без штрафов</span>
          <span className="block text-xs text-muted-foreground">
            Автоматические штрафы (норма недели, «не отметил день», неявки, срок отметки в рассылках) не выставляются,
            прощать не нужно; ручной штраф остаётся. Включение сразу прощает висящие
          </span>
        </span>
        <Switch checked={!!user.fines_exempt} disabled={!!busy} onCheckedChange={(v) => fines(v)} />
      </label>
      {/* 18.11: the owner watches the accumulated pool like bonuses, fines and deductions */}
      {user.lazy_pool != null && (
        <div className="space-y-2 text-xs text-muted-foreground">
          <p>
            Копилка налога на лень:{" "}
            <span className={cn("font-semibold tabular", user.lazy_pool > 0 ? "text-wait" : "text-foreground")}>
              {user.lazy_pool} шт.
            </span>
            {user.lazy_pool > 0
              ? ` — столько штук ближайшей выплаты оплатятся по ставке лени, не по полной${user.lazy_exempt ? " (сейчас налог не применяется)" : ""}`
              : " — пуста"}
          </p>
          {/* 25.12 (№7): конвертация копилки в штрафные единицы — предпросмотр с расчётом и подтверждением */}
          {user.lazy_pool > 0 && (
            <Button size="sm" variant="outline" className="press h-8 rounded-lg text-xs" disabled={!!busy}
                    onClick={() => setConvertOpen(true)}>
              <Coins /> Конвертировать в штрафные
            </Button>
          )}
        </div>
      )}
      <LazyConvertDialog person={{ id: user.id, name: `${user.first_name} ${user.last_name}` }}
                         open={convertOpen} onOpenChange={setConvertOpen}
                         onDone={(c) => onUpdated({ ...user, lazy_pool: (user.lazy_pool ?? 0) - c.written_units })} />
    </div>
  );
}
