"use client";

import { DateInput } from "@/components/ui/date-input";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { Ban, Camera, Eye, EyeOff, LoaderCircle, Pencil, Plus, RotateCcw, Undo2, Wallet } from "lucide-react";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { fund, type FundCategory, type FundExpense, type FundExpenseInput, type FundExpenseStatus, type FundSubcategory } from "@/lib/fund-api";
import { plural, rub } from "@/lib/format";
import { useAction, useLoad, moscowToday } from "@/lib/hooks";
import { compressImage } from "@/lib/image";
import { tapHaptic } from "@/lib/telegram";
import { cn } from "@/lib/utils";
import {
  Back, Card, CATEGORY_HINT, CATEGORY_TITLE, CATEGORY_TEXT, digits, Empty, group, ExpenseChip, FIELD, FIELD_AREA, FilterStrip, Line, Loading, Progress, Receipt,
  Segmented, toTop, when,
} from "./fund-ui";

/** «Расходы»: the list with filters, a new expense, a receipt's photos, refunds, annulment, subcategories. */

const CATEGORIES: FundCategory[] = ["ops", "team", "reserve"];
const BUDGET_FILTERS: { id: FundCategory | "all"; label: string }[] = [
  { id: "all", label: "Все бюджеты" }, ...CATEGORIES.map((c) => ({ id: c, label: CATEGORY_TITLE[c] })),
];
const PAGE = 50;
const STATUS_FILTERS = [
  { id: "all", label: "Все" }, { id: "draft", label: "Черновики" }, { id: "planned", label: "Запланированы" },
  { id: "posted", label: "Проведены" }, { id: "partial_refund", label: "Частичный возврат" }, { id: "refunded", label: "Возвращены" },
  { id: "annulled", label: "Аннулированы" },
] as const;
type StatusFilter = (typeof STATUS_FILTERS)[number]["id"];

/** One text field with its name above. */
function Field({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return (
    <label className="block space-y-1.5">
      <span className="text-sm font-semibold">{label}</span>
      {children}
      {hint && <span className="block text-xs text-muted-foreground">{hint}</span>}
    </label>
  );
}

/** The three budgets as one choice; the hint under them says what each is for. */
function CategoryPick({ value, onChange }: { value: FundCategory; onChange: (c: FundCategory) => void }) {
  return (
    <div className="space-y-1.5">
      <div className="flex gap-1.5 min-[380px]:grid min-[380px]:grid-cols-3">
        {CATEGORIES.map((c) => (
          <button key={c} type="button" onClick={() => onChange(c)}
                  className={cn("press h-11 flex-auto whitespace-nowrap rounded-xl text-[13px] font-semibold min-[380px]:text-sm",
                                value === c ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground")}>
            {CATEGORY_TITLE[c]}
          </button>
        ))}
      </div>
      <p className="text-xs text-muted-foreground">{CATEGORY_HINT[value]}</p>
    </div>
  );
}

/** New expense, or the free edit of a draft / a planned one. */
function ExpenseForm({ subcategories, big, onClose, onSaved }: {
  subcategories: FundSubcategory[]; big: number; onClose: () => void; onSaved: (id: number) => Promise<void>;
}) {
  const today = moscowToday();
  const [title, setTitle] = useState("");
  const [category, setCategory] = useState<FundCategory>("ops");
  const [subId, setSubId] = useState("");
  const [amount, setAmount] = useState("");
  const [date, setDate] = useState(today);
  const [status, setStatus] = useState<"draft" | "planned" | "posted">("draft");
  const [description, setDescription] = useState("");
  const [comment, setComment] = useState("");
  const [photos, setPhotos] = useState<{ id: string; preview: string }[]>([]);
  const [uploading, setUploading] = useState(0);
  const [confirming, setConfirming] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const { busy, run } = useAction();
  const sum = Number(amount);
  const ready = title.trim().length > 0 && sum >= 1 && date.length === 10;

  async function pick(files: FileList | null) {
    if (!files) return;
    setUploading(files.length);
    for (const f of Array.from(files).slice(0, 10 - photos.length)) {
      try {
        const blob = await compressImage(f);
        const res = await api.admin.uploadMedia(blob);
        setPhotos((cur) => [...cur, { id: res.file_id, preview: URL.createObjectURL(blob) }]);
      } catch {
        toast.error("Не удалось загрузить фото");
      }
    }
    setUploading(0);
    if (input.current) input.current.value = "";
  }

  async function save() {
    const body: FundExpenseInput = {
      title: title.trim(), category, subcategory_id: subId ? Number(subId) : null, amount: sum, expense_date: date, status,
      description: description.trim() || null, comment: comment.trim() || null, media: photos.map((p) => p.id),
    };
    try {
      const res = await run("save", (k) => fund.addExpense(body, k), status === "posted" ? "Расход проведён" : "Расход сохранён");
      if (res) await onSaved(res.expense.id);
    } catch { /* toast shown */ }
  }

  const subs = subcategories.filter((s) => s.category === category && !s.archived);
  return (
    <div className="space-y-4">
      <Back onBack={onClose} label="Расходы" />
      <section className="space-y-4 rounded-3xl bg-card p-5 shadow-lift md:p-6">
        <h2 className="font-display text-lg font-semibold">Новый расход</h2>
        <Field label="Название">
          <input className={FIELD} value={title} onChange={(e) => setTitle(e.target.value.slice(0, 120))} placeholder="Например, аренда офиса" />
        </Field>
        <Field label="Бюджет"><CategoryPick value={category} onChange={(c) => { setCategory(c); setSubId(""); }} /></Field>
        <Field label="Подкатегория">
          <select className={FIELD} value={subId} onChange={(e) => setSubId(e.target.value)}>
            <option value="">Без подкатегории</option>
            {subs.map((s) => <option key={s.id} value={s.id}>{s.title}</option>)}
          </select>
        </Field>
        {/* the sum and the date each take the whole width: side by side the date field left the sum a few letters */}
        <Field label="Сумма">
          <span className="relative block">
            <input inputMode="numeric" value={group(amount)} onChange={(e) => setAmount(digits(e.target.value))} className={cn(FIELD, "pr-10 text-right tabular")} />
            <span className="pointer-events-none absolute inset-y-0 right-4 flex items-center text-muted-foreground">₽</span>
          </span>
        </Field>
        <Field label="Дата"><DateInput className={FIELD} value={date} onChange={(e) => setDate(e.target.value)} /></Field>
        <Field label="Статус" hint={status === "posted" ? "Уменьшит остаток бюджета сразу" : status === "planned" ? "Остаток не меняет, пока не проведёте" : "Просто запись — можно дополнить позже"}>
          <Segmented value={status} onChange={setStatus}
                     options={[{ id: "draft", label: "Черновик" }, { id: "planned", label: "Запланирован" }, { id: "posted", label: "Проведён" }]} />
        </Field>
        <Field label="Описание (по желанию)">
          <textarea rows={2} className={FIELD_AREA} value={description} onChange={(e) => setDescription(e.target.value.slice(0, 500))} />
        </Field>
        <Field label="Комментарий (по желанию)">
          <textarea rows={2} className={FIELD_AREA} value={comment} onChange={(e) => setComment(e.target.value.slice(0, 500))} />
        </Field>
        <div>
          <p className="text-sm font-semibold">Фото чека</p>
          <p className="text-xs text-muted-foreground">До 10 фотографий или скриншотов</p>
          <input ref={input} type="file" accept="image/*" multiple className="hidden" onChange={(e) => pick(e.target.files)} />
          <div className="mt-2 flex flex-wrap gap-2">
            {photos.map((p, i) => (
              <span key={p.id} className="relative">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img src={p.preview} alt={`Чек ${i + 1}`} className="size-16 rounded-xl object-cover" />
                <button type="button" aria-label="Убрать фото" onClick={() => setPhotos((cur) => cur.filter((x) => x.id !== p.id))}
                        className="absolute -top-1.5 -right-1.5 grid size-6 place-items-center rounded-full bg-foreground text-background">×</button>
              </span>
            ))}
            {photos.length < 10 && (
              <button type="button" onClick={() => input.current?.click()} disabled={uploading > 0}
                      className="press grid size-16 place-items-center rounded-xl border-2 border-dashed border-border text-muted-foreground">
                {uploading > 0 ? <LoaderCircle className="size-5 animate-spin" /> : <Camera className="size-5" />}
              </button>
            )}
          </div>
        </div>
        <Button className="press h-12 w-full rounded-2xl" disabled={!!busy || !ready || uploading > 0}
                onClick={() => {
                  // a large expense is confirmed once more: the sum is at or above the owner's own threshold
                  if (status === "posted" && big > 0 && sum >= big) setConfirming(true);
                  else void save();
                }}>
          {busy === "save" && <LoaderCircle className="animate-spin" />} Сохранить
        </Button>
      </section>
      <AlertDialog open={confirming} onOpenChange={setConfirming}>
        <AlertDialogContent className="rounded-3xl">
          <AlertDialogHeader>
            <AlertDialogTitle className="font-display">Крупный расход — провести?</AlertDialogTitle>
            <AlertDialogDescription>
              {rub(sum)} — не меньше вашего порога крупных расходов ({rub(big)}). Бюджет «{CATEGORY_TITLE[category]}» уменьшится сразу.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="rounded-xl">Назад</AlertDialogCancel>
            <AlertDialogAction className="rounded-xl" onClick={(e) => { e.preventDefault(); setConfirming(false); void save(); }}>Провести</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

/** Subcategories of one budget: add, rename, archive. */
function SubDialog({ category, sub, onClose, onChanged }: {
  category: FundCategory; sub: FundSubcategory | null; onClose: () => void; onChanged: () => Promise<void>;
}) {
  const [title, setTitle] = useState(sub?.title ?? "");
  const { busy, run } = useAction();
  const shut = () => { setTitle(""); onClose(); };
  return (
    <AlertDialog open onOpenChange={(o) => { if (!o && !busy) shut(); }}>
      <AlertDialogContent className="rounded-3xl">
        <AlertDialogHeader>
          <AlertDialogTitle className="font-display">{sub ? "Переименовать подкатегорию" : `Подкатегория · ${CATEGORY_TITLE[category]}`}</AlertDialogTitle>
        </AlertDialogHeader>
        <input className={FIELD} value={title} onChange={(e) => setTitle(e.target.value.slice(0, 120))} placeholder="Например, аренда" />
        <AlertDialogFooter className="sm:flex-row sm:justify-between">
          {sub && (
            <AlertDialogCancel className="rounded-xl text-cancel" disabled={!!busy}
                               onClick={async (e) => {
                                 e.preventDefault();
                                 try { if (await run("sub-archive", (k) => fund.archiveSubcategory(sub.id, k), "Подкатегория убрана в архив")) { shut(); await onChanged(); } } catch { /* toast */ }
                               }}>
              В архив
            </AlertDialogCancel>
          )}
          <span className="flex gap-2 sm:ml-auto">
            <AlertDialogCancel className="rounded-xl" onClick={shut}>Отмена</AlertDialogCancel>
            <AlertDialogAction className="rounded-xl" disabled={!!busy || !title.trim()}
                                onClick={async (e) => {
                                  e.preventDefault();
                                  try {
                                    const ok = await run("sub-save", (k) => (sub ? fund.patchSubcategory(sub.id, title.trim(), k)
                                                                                   : fund.addSubcategory(category, title.trim(), k)), "Подкатегория сохранена");
                                    if (ok) { shut(); await onChanged(); }
                                  } catch { /* toast */ }
                                }}>
              {busy === "sub-save" && <LoaderCircle className="animate-spin" />} Сохранить
            </AlertDialogAction>
          </span>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

function SubcategoryManager({ list, onClose, onChanged }: { list: FundSubcategory[]; onClose: () => void; onChanged: () => Promise<void> }) {
  const [open, setOpen] = useState<{ category: FundCategory; sub: FundSubcategory | null } | null>(null);
  return (
    <Card title="Подкатегории расходов" aside={<button className="press text-sm font-semibold text-primary" onClick={onClose}>Готово</button>}>
      <p className="mb-3 text-sm text-muted-foreground">Расходы группируются по трём бюджетам — внутри каждого свои подкатегории.</p>
      <div className="space-y-4">
        {CATEGORIES.map((c) => (
          <div key={c}>
            <p className={cn("mb-1.5 text-sm font-semibold", CATEGORY_TEXT[c])}>{CATEGORY_TITLE[c]}</p>
            <div className="flex flex-wrap gap-1.5">
              {list.filter((s) => s.category === c && !s.archived).map((s) => (
                <button key={s.id} onClick={() => setOpen({ category: c, sub: s })}
                        className="press h-9 rounded-full bg-muted px-3.5 text-sm font-medium">{s.title}</button>
              ))}
              <button onClick={() => setOpen({ category: c, sub: null })} className="press h-9 rounded-full border-2 border-dashed border-border px-3.5 text-sm font-semibold text-muted-foreground">
                + Добавить
              </button>
            </div>
          </div>
        ))}
      </div>
      {open && <SubDialog category={open.category} sub={open.sub} onClose={() => setOpen(null)} onChanged={onChanged} />}
    </Card>
  );
}

/** One expense: everything about it, the receipts, refunds and what may be done with it in its status. */
function ExpenseView({ id, enabled, big, subcategories, onBack, onChanged }: {
  id: number; enabled: boolean; big: number; subcategories: FundSubcategory[]; onBack: () => void; onChanged: () => Promise<void>;
}) {
  const { data, reload } = useLoad(() => fund.expense(id), [id]);
  const [editing, setEditing] = useState(false);
  const [posting, setPosting] = useState(false);
  const [annulling, setAnnulling] = useState(false);
  const [refunding, setRefunding] = useState(false);
  const [reason, setReason] = useState("");
  const [refund, setRefund] = useState("");
  const [refundComment, setRefundComment] = useState("");
  const [uploading, setUploading] = useState(false);
  const photoInput = useRef<HTMLInputElement>(null);
  const { busy, run } = useAction();
  const done = async () => { await reload(); await onChanged(); };
  if (!data) return <Loading />;
  const e = data;
  const free = e.status === "draft" || e.status === "planned";
  const live = e.status === "posted" || e.status === "partial_refund";
  const left = e.amount - e.refunded;
  const shut = () => { setReason(""); setAnnulling(false); };
  const upload = async (files: FileList | null) => {
    const f = files?.[0];
    if (!f) return;
    setUploading(true);
    try {
      const blob = await compressImage(f);
      if (await run("photo", (k) => fund.addExpensePhoto(e.id, blob, k), "Фото чека добавлено")) await done();
    } catch { /* toast shown */ } finally { setUploading(false); if (photoInput.current) photoInput.current.value = ""; }
  };
  if (editing) {
    return <ExpenseEdit e={e} subcategories={subcategories} onClose={() => setEditing(false)}
                        onSaved={async () => { setEditing(false); await done(); }} />;
  }
  return (
    <div className="space-y-4">
      <Back onBack={onBack} label="Расходы" />
      <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
        {/* on a phone the status chip goes under the title: next to a long title it touched the last letter */}
        <div className="flex flex-wrap items-start gap-x-2 gap-y-1.5">
          <h2 className="min-w-0 flex-1 basis-52 font-display text-lg font-semibold">{e.title}</h2>
          <ExpenseChip status={e.status} />
        </div>
        <p className="mt-1 font-display text-3xl font-semibold tabular text-cancel">−{rub(e.amount)}</p>
        {e.big && <p className="mt-1.5 text-sm font-semibold text-wait">Крупный расход — не меньше порога ({rub(big)})</p>}
        <div className="mt-4 divide-y divide-border/60">
          <Line label="Бюджет"><span className="font-medium">{CATEGORY_TITLE[e.category]}</span>{e.subcategory ? ` · ${e.subcategory}` : ""}</Line>
          <Line label="Дата">{when(e.expense_date)}</Line>
          {e.refunded > 0 && <Line label="Возвращено"><span className="font-medium text-go">{rub(e.refunded)}</span></Line>}
          {e.description && <Line label="Описание">{e.description}</Line>}
          {e.comment && <Line label="Комментарий">{e.comment}</Line>}
          {e.status === "annulled" && e.annul_reason && <Line label="Причина отмены">{e.annul_reason}</Line>}
          <Line label="Записал">{e.created_by_name} · {when(e.created_at, true)}</Line>
          {e.hidden === 1 && <Line label="В списке"><span className="text-muted-foreground">Скрыт</span></Line>}
        </div>
        {e.media.length > 0 && (
          <div className="mt-4">
            <p className="mb-2 text-sm font-semibold">Чеки и документы</p>
            <div className="flex flex-wrap gap-2">
              {e.media.map((url, i) => (
                <span key={i} className="relative">
                  <Receipt url={url} className="size-20" />
                  {free && enabled && (
                    <button aria-label="Убрать фото" disabled={!!busy}
                            onClick={async () => { try { if (await run("photo-del", (k) => fund.removeExpensePhoto(e.id, i, k), "Фото убрано")) await done(); } catch { /* toast */ } }}
                            className="absolute -top-1.5 -right-1.5 grid size-6 place-items-center rounded-full bg-foreground text-background">×</button>
                  )}
                </span>
              ))}
            </div>
          </div>
        )}
        {enabled && (
          <div className="mt-5 flex flex-wrap gap-2">
            {free && (
              <>
                <Button className="press h-11 rounded-xl" onClick={() => setPosting(true)}>
                  {e.status === "planned" ? "Провести" : "Провести расход"}
                </Button>
                <Button variant="outline" className="press h-11 rounded-xl" onClick={() => setEditing(true)}><Pencil /> Изменить</Button>
                <Button variant="ghost" className="press h-11 rounded-xl text-cancel hover:text-cancel" onClick={() => setAnnulling(true)}><Ban /> Аннулировать</Button>
                <input ref={photoInput} type="file" accept="image/*" className="hidden" onChange={(ev) => upload(ev.target.files)} />
                {e.media.length < 10 && (
                  <Button variant="outline" className="press h-11 rounded-xl" disabled={uploading} onClick={() => photoInput.current?.click()}>
                    {uploading ? <LoaderCircle className="animate-spin" /> : <Camera />} Фото чека
                  </Button>
                )}
              </>
            )}
            {live && (
              <>
                <Button className="press h-11 rounded-xl" onClick={() => { setRefund(String(left)); setRefunding(true); }}>
                  <Undo2 /> Вернуть деньги
                </Button>
                <Button variant="outline" className="press h-11 rounded-xl" onClick={() => setEditing(true)}><Pencil /> Изменить</Button>
                <Button variant="ghost" className="press h-11 rounded-xl text-cancel hover:text-cancel" onClick={() => setAnnulling(true)}><Ban /> Аннулировать</Button>
              </>
            )}
            {e.status === "annulled" && (
              <Button className="press h-11 rounded-xl" onClick={() => { tapHaptic(); void run("restore", (k) => fund.restoreExpense(e.id, k), "Расход восстановлен").then((ok) => ok && done()).catch(() => undefined); }}>
                <RotateCcw /> Восстановить
              </Button>
            )}
            {e.posted_at && e.status !== "annulled" && (
              <Button variant="outline" className="press h-11 rounded-xl"
                      onClick={() => { tapHaptic(); void run("hide", (k) => fund.hideExpense(e.id, e.hidden !== 1, k), e.hidden === 1 ? "Расход снова в списке" : "Расход скрыт из списка").then((ok) => ok && done()).catch(() => undefined); }}>
                {e.hidden === 1 ? <Eye /> : <EyeOff />} {e.hidden === 1 ? "Показать в списке" : "Скрыть из списка"}
              </Button>
            )}
          </div>
        )}
      </section>
      {(e.refunds.length > 0 || live) && (
        <Card title="Возвраты">
          {e.refunds.length === 0 ? <p className="text-sm text-muted-foreground">Возвратов ещё не было.</p> : (
            <ul className="divide-y">
              {e.refunds.map((r) => (
                <li key={r.id} className="flex items-baseline gap-3 py-2.5">
                  <span className="min-w-0 flex-1 text-sm">
                    {when(r.created_at, true)}
                    {r.comment && <span className="block text-xs text-muted-foreground">{r.comment}</span>}
                  </span>
                  <span className="font-semibold text-go tabular">+{rub(r.amount)}</span>
                </li>
              ))}
            </ul>
          )}
          <Progress value={e.refunded} max={e.amount} className="mt-3" />
          <p className="mt-1.5 text-xs text-muted-foreground">Возвращено {rub(e.refunded)} из {rub(e.amount)}</p>
        </Card>
      )}

      <AlertDialog open={posting} onOpenChange={(o) => { if (!o && !busy) setPosting(false); }}>
        <AlertDialogContent className="rounded-3xl">
          <AlertDialogHeader>
            <AlertDialogTitle className="font-display">Провести расход?</AlertDialogTitle>
            <AlertDialogDescription>
              Бюджет «{CATEGORY_TITLE[e.category]}» уменьшится на {rub(e.amount)}. Проведённый расход нельзя переписать — только вернуть деньги или аннулировать.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="rounded-xl">Отмена</AlertDialogCancel>
            <AlertDialogAction className="rounded-xl" disabled={!!busy}
                               onClick={async (ev) => { ev.preventDefault(); try { if (await run("post", (k) => fund.postExpense(e.id, k), "Расход проведён")) { setPosting(false); await done(); } } catch { /* toast */ } }}>
              {busy === "post" && <LoaderCircle className="animate-spin" />} Провести
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog open={annulling} onOpenChange={(o) => { if (!o && !busy) shut(); }}>
        <AlertDialogContent className="max-h-[90dvh] overflow-y-auto rounded-3xl">
          <AlertDialogHeader>
            <AlertDialogTitle className="font-display">Аннулировать расход?</AlertDialogTitle>
            <AlertDialogDescription className="text-left">
              {e.posted_at
                ? "Расчётный остаток бюджета вернётся. Это учётная отмена — она не доказывает, что деньги вернулись: фактический возврат отмечается отдельно кнопкой «Вернуть деньги»."
                : "Расход закроется. Запись останется в истории и аудите."}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <textarea rows={3} value={reason} onChange={(ev) => setReason(ev.target.value.slice(0, 300))} placeholder="Причина (обязательно)" className={FIELD_AREA} />
          <AlertDialogFooter>
            <AlertDialogCancel className="rounded-xl" onClick={shut}>Отмена</AlertDialogCancel>
            <AlertDialogAction variant="destructive" className="rounded-xl" disabled={!!busy || !reason.trim()}
                               onClick={async (ev) => { ev.preventDefault(); try { if (await run("annul", (k) => fund.annulExpense(e.id, reason.trim(), k), "Расход аннулирован")) { shut(); await done(); } } catch { /* toast */ } }}>
              {busy === "annul" && <LoaderCircle className="animate-spin" />} Аннулировать
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog open={refunding} onOpenChange={(o) => { if (!o && !busy) { setRefunding(false); setRefundComment(""); } }}>
        <AlertDialogContent className="max-h-[90dvh] overflow-y-auto rounded-3xl">
          <AlertDialogHeader>
            <AlertDialogTitle className="font-display">Вернуть деньги</AlertDialogTitle>
            <AlertDialogDescription className="text-left">Отметка о фактическом возврате: сумма вернётся в бюджет «{CATEGORY_TITLE[e.category]}».</AlertDialogDescription>
          </AlertDialogHeader>
          <label className="block space-y-1.5">
            <span className="text-sm font-semibold">Сколько вернули</span>
            <span className="relative block">
              <input inputMode="numeric" value={group(refund)} onChange={(ev) => setRefund(digits(ev.target.value))} className={cn(FIELD, "pr-10 text-right tabular")} />
              <span className="pointer-events-none absolute inset-y-0 right-4 flex items-center text-muted-foreground">₽</span>
            </span>
            <span className="block text-xs text-muted-foreground">Не больше {rub(left)} — столько ещё не возвращено</span>
          </label>
          <input className={FIELD} placeholder="Комментарий (по желанию)" value={refundComment} onChange={(ev) => setRefundComment(ev.target.value.slice(0, 300))} />
          <AlertDialogFooter>
            <AlertDialogCancel className="rounded-xl">Отмена</AlertDialogCancel>
            <AlertDialogAction className="rounded-xl" disabled={!!busy || Number(refund) < 1 || Number(refund) > left}
                               onClick={async (ev) => { ev.preventDefault(); try { if (await run("refund", (k) => fund.refundExpense(e.id, Number(refund), refundComment.trim() || null, k), "Возврат записан")) { setRefunding(false); setRefundComment(""); await done(); } } catch { /* toast */ } }}>
              {busy === "refund" && <LoaderCircle className="animate-spin" />} Записать возврат
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

/** The edit of an existing expense: a draft and a planned one change freely, a posted one — only the words. */
function ExpenseEdit({ e, subcategories, onClose, onSaved }: {
  e: FundExpense; subcategories: FundSubcategory[]; onClose: () => void; onSaved: () => Promise<void>;
}) {
  const free = e.status === "draft" || e.status === "planned";
  const [title, setTitle] = useState(e.title);
  const [category, setCategory] = useState<FundCategory>(e.category);
  const [subId, setSubId] = useState(e.subcategory_id ? String(e.subcategory_id) : "");
  const [amount, setAmount] = useState(String(e.amount));
  const [date, setDate] = useState(e.expense_date);
  const [description, setDescription] = useState(e.description ?? "");
  const [comment, setComment] = useState(e.comment ?? "");
  const { busy, run } = useAction();
  const sum = Number(amount);
  const subs = subcategories.filter((s) => s.category === category && !s.archived);
  const ready = title.trim().length > 0 && (free ? sum >= 1 && date.length === 10 : true);
  return (
    <section className="space-y-4 rounded-3xl bg-card p-5 shadow-lift md:p-6">
      <div className="flex items-center justify-between">
        <h2 className="font-display text-lg font-semibold">Изменить расход</h2>
        <button className="press text-sm font-semibold text-primary" onClick={onClose}>Отмена</button>
      </div>
      {!free && <p className="rounded-2xl bg-muted/60 px-4 py-3 text-sm text-muted-foreground">Расход проведён: сумма, дата и бюджет не меняются — только название, описание и комментарий.</p>}
      <Field label="Название"><input className={FIELD} value={title} onChange={(ev) => setTitle(ev.target.value.slice(0, 120))} /></Field>
      {free && (
        <>
          <Field label="Бюджет"><CategoryPick value={category} onChange={(c) => { setCategory(c); setSubId(""); }} /></Field>
          <Field label="Подкатегория">
            <select className={FIELD} value={subId} onChange={(ev) => setSubId(ev.target.value)}>
              <option value="">Без подкатегории</option>
              {subs.map((s) => <option key={s.id} value={s.id}>{s.title}</option>)}
            </select>
          </Field>
          <Field label="Сумма">
            <span className="relative block">
              <input inputMode="numeric" value={group(amount)} onChange={(ev) => setAmount(digits(ev.target.value))} className={cn(FIELD, "pr-10 text-right tabular")} />
              <span className="pointer-events-none absolute inset-y-0 right-4 flex items-center text-muted-foreground">₽</span>
            </span>
          </Field>
          <Field label="Дата"><DateInput className={FIELD} value={date} onChange={(ev) => setDate(ev.target.value)} /></Field>
        </>
      )}
      <Field label="Описание"><textarea rows={2} className={FIELD_AREA} value={description} onChange={(ev) => setDescription(ev.target.value.slice(0, 500))} /></Field>
      <Field label="Комментарий"><textarea rows={2} className={FIELD_AREA} value={comment} onChange={(ev) => setComment(ev.target.value.slice(0, 500))} /></Field>
      <Button className="press h-12 w-full rounded-2xl" disabled={!!busy || !ready}
              onClick={async () => {
                const body = free
                  ? { title: title.trim(), category, subcategory_id: subId ? Number(subId) : null, amount: sum, expense_date: date,
                      description: description.trim() || null, comment: comment.trim() || null }
                  : { title: title.trim(), description: description.trim() || null, comment: comment.trim() || null };
                try {
                  if (await run("edit", (k) => fund.patchExpense(e.id, body, k), "Расход изменён")) await onSaved();
                } catch { /* toast shown */ }
              }}>
        {busy === "edit" && <LoaderCircle className="animate-spin" />} Сохранить
      </Button>
    </section>
  );
}

export function FundExpenses({ enabled, big, onChanged }: { enabled: boolean; big: number; onChanged: () => Promise<void> }) {
  const [v, setV] = useState(0);
  const [status, setStatus] = useState<StatusFilter>("all");
  const [category, setCategory] = useState<FundCategory | "all">("all");
  const [q, setQ] = useState("");
  // the search waits for a pause in typing — not a request per letter
  const [query, setQuery] = useState("");
  useEffect(() => {
    const timer = setTimeout(() => setQuery(q), 300);
    return () => clearTimeout(timer);
  }, [q]);
  const [withHidden, setWithHidden] = useState(false);
  const [view, setView] = useState<"list" | "new" | "subs" | number>("list");
  const [limit, setLimit] = useState(PAGE);
  const filters = { category: category === "all" ? undefined : category, q: query.trim() || undefined,
                    hidden: withHidden ? undefined : false };
  // the sums and the chip counts are counted by the server over the whole filter, the page of the list — apart
  const totals = useLoad(() => fund.expenses({ ...filters, limit: 1 }), [v, category, query, withHidden]);
  const page = useLoad(() => fund.expenses({ ...filters, status: status === "all" ? undefined : (status as FundExpenseStatus), limit }),
                       [v, status, category, query, withHidden, limit]);
  const subs = useLoad(() => fund.subcategories(), [v]);
  const refresh = async () => { setV((x) => x + 1); await onChanged(); };
  const subcategories = subs.data?.items ?? [];
  if (view === "new") return <ExpenseForm subcategories={subcategories} big={big} onClose={() => setView("list")}
                                          onSaved={async () => { await refresh(); setView("list"); toTop(); }} />;
  if (view === "subs") return <SubcategoryManager list={subcategories} onClose={() => setView("list")} onChanged={refresh} />;
  if (typeof view === "number") {
    return <ExpenseView id={view} enabled={enabled} big={big} subcategories={subcategories} onBack={() => setView("list")} onChanged={refresh} />;
  }
  const shown = page.data?.items ?? [];
  const sums = totals.data?.sums ?? {};
  const totalAll = totals.data?.total ?? 0;
  const listTotal = page.data?.total ?? 0;
  const n = (f: StatusFilter) => (f === "all" ? totalAll : sums[f]?.count ?? 0);
  return (
    <div className="space-y-4">
      {enabled && (
        <Button className="press h-12 w-full rounded-2xl" onClick={() => { tapHaptic(); setView("new"); }}>
          <Plus /> Добавить расход
        </Button>
      )}
      {totalAll > 0 && (
        <Card flush className="overflow-hidden">
          <div className="grid grid-cols-3 divide-x divide-border/60">
            {([["posted", "Проведено", "text-cancel"], ["planned", "Запланировано", "text-wait"], ["draft", "Черновики", "text-muted-foreground"]] as const)
              .map(([key, label, tone]) => (
                <button key={key} onClick={() => { setStatus(key); setLimit(PAGE); }} className="press px-1.5 py-3 text-center">
                  <span className={cn("block font-display text-base font-semibold tabular", tone)}>{rub(sums[key]?.amount ?? 0)}</span>
                  <span className="block text-xs text-muted-foreground">{label}</span>
                </button>
              ))}
          </div>
        </Card>
      )}
      <FilterStrip value={status} onChange={(f) => { setStatus(f); setLimit(PAGE); }}
                   options={STATUS_FILTERS.map((f) => ({ id: f.id, label: f.label, n: totals.data ? n(f.id) : undefined }))} />
      <div className="flex gap-2">
        <input className={cn(FIELD, "h-11 flex-1 rounded-xl")} placeholder="Найти расход" value={q} onChange={(e) => setQ(e.target.value.slice(0, 80))} />
        <button onClick={() => setView("subs")} className="press inline-flex h-11 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-xl bg-card px-3.5 text-sm font-semibold shadow-lift">
          <Wallet className="size-4" /> Виды
        </button>
      </div>
      <FilterStrip value={category} onChange={(c) => { setCategory(c); setLimit(PAGE); }} options={BUDGET_FILTERS} />
      {!page.data ? <Loading /> : shown.length === 0 ? (
        <Empty>
          {totalAll === 0
            ? "Расходов пока нет. Добавьте первый — черновик, запланированный или проведённый."
            : "По этому фильтру расходов нет."}
          {totalAll > 0 && !withHidden && " Возможно, они скрыты — включите «Скрытые» ниже."}
        </Empty>
      ) : (
        <>
        <ul className="overflow-hidden rounded-3xl bg-card shadow-lift">
          {shown.map((e) => (
            <li key={e.id} className="border-b border-border/60 last:border-b-0">
              <button onClick={() => { tapHaptic(); setView(e.id); }} className="press flex w-full items-start gap-3 px-5 py-3.5 text-left hover:bg-muted/50 md:px-6">
                {/* the thumb is only there when there is a receipt: no empty boxes for the rows without one */}
                {e.media[0] && <Receipt url={e.media[0]} className="size-12 shrink-0" />}
                <span className="min-w-0 flex-1">
                  <span className="block text-[15px] leading-snug font-medium">{e.title}</span>
                  <span className="mt-0.5 block text-xs text-muted-foreground">
                    {CATEGORY_TITLE[e.category]}{e.subcategory ? ` · ${e.subcategory}` : ""} · {when(e.expense_date)}
                  </span>
                  <span className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1">
                    <ExpenseChip status={e.status} />
                    {e.big && <span className="text-[11px] font-semibold text-wait">крупный</span>}
                    {e.refunded > 0 && <span className="text-[11px] font-semibold text-go">возвращено {rub(e.refunded)}</span>}
                    {e.hidden === 1 && <EyeOff className="size-3.5 text-muted-foreground" />}
                  </span>
                </span>
                <span className={cn("shrink-0 text-base font-semibold tabular", e.status === "annulled" ? "text-muted-foreground line-through" : "text-cancel")}>
                  −{rub(e.amount)}
                </span>
              </button>
            </li>
          ))}
        </ul>
        {shown.length < listTotal && (
          <Button variant="outline" className="press h-11 w-full rounded-xl" onClick={() => setLimit((l) => l + PAGE)}>
            Показать ещё ({Math.min(PAGE, listTotal - shown.length)})
          </Button>
        )}
        {listTotal > PAGE && (
          <p className="text-center text-xs text-muted-foreground">
            Показано {shown.length} из {listTotal} {plural(listTotal, "расхода", "расходов", "расходов")}
          </p>
        )}
        </>
      )}
      <label className="flex items-center gap-2 px-1 text-sm text-muted-foreground">
        <input type="checkbox" className="size-4" checked={withHidden} onChange={(e) => setWithHidden(e.target.checked)} />
        Показывать скрытые из списка
      </label>
    </div>
  );
}
