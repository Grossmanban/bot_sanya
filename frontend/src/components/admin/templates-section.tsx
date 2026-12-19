"use client";

import { useState } from "react";
import { Check, ChevronDown, LoaderCircle, Pencil, Plus, RotateCcw, Trash2, X } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { api, type HeaderTitleState, type MessageText, type ReasonKind } from "@/lib/api";
import { rememberHeader } from "@/lib/header";
import { compressImage } from "@/lib/image";
import { useAction, useLoad } from "@/lib/hooks";
import { setReasons } from "@/lib/reasons";
import { cn } from "@/lib/utils";
import { Wordmark } from "../wordmark";
import { AutoSaveBadge } from "./settings-ui";

const input = "w-full rounded-xl border-0 bg-muted px-3 py-2.5 text-[15px] outline-none focus:ring-2 focus:ring-ring/25";

/** 11.12: inside a group of «Настройки» a card has no chrome of its own (`bare`).
 * 19.12 (ТЗ редизайна): the lists stay INSIDE the group's padding on a nested surface — the old -mx-5
 * stretched them to the edges and cut the search's FLASH outline; the card says it saves by itself. */
const bareCard = "rounded-2xl bg-muted/30";

/** ТЗ 28.10 §2 (В2): the reason templates by kind of action — offered in every form, edited before sending. */
export function ReasonsCard({ bare = false, filter = "" }: { bare?: boolean; filter?: string } = {}) {
  const { data, setData } = useLoad(() => api.admin.reasons(), []);
  const [open, setOpen] = useState<string | null>(null);
  if (!data) return <Skeleton className="h-40 rounded-3xl" />;
  const update = (kinds: ReasonKind[]) => {
    setData({ kinds });
    setReasons(kinds);
  };
  const q = filter.trim().toLowerCase();
  const kinds = q
    ? data.kinds.filter((k) => k.title.toLowerCase().includes(q) || k.items.some((i) => i.text.toLowerCase().includes(q)))
    : data.kinds;
  const px = bare ? "px-4" : "px-5 md:px-6";
  return (
    <section className={cn("overflow-hidden", bare ? bareCard : "rounded-3xl bg-card shadow-lift")}>
      <div className={cn(bare ? "px-4 pt-4 pb-2" : "px-5 pt-5 pb-2 md:px-6")}>
        <span className="flex items-center justify-between gap-2">
          <h2 className="font-semibold">Шаблоны причин</h2>
          {bare && <AutoSaveBadge />}
        </span>
        <p className="text-sm text-muted-foreground">
          Появляются кнопками там, где нужно указать причину: штраф, блокировка, отказ, отмена и другие. Текст можно поправить перед отправкой.
        </p>
      </div>
      <ul className="divide-y divide-border/60">
        {kinds.map((k) => (
          <li key={k.kind}>
            <button className={cn("press flex w-full items-center gap-3 py-3.5 text-left", px)} onClick={() => setOpen(open === k.kind ? null : k.kind)}>
              <span className="min-w-0 flex-1">
                <span className="block font-medium">{k.title}</span>
                {/* 10.12: two lines — on one, the list of templates broke off with «…» after the second word */}
                <span className="line-clamp-2 text-sm leading-snug text-muted-foreground">
                  {k.items.length ? k.items.map((i) => i.text).join(" · ") : "шаблонов нет"}
                </span>
              </span>
              <ChevronDown className={cn("size-4 shrink-0 text-muted-foreground transition-transform", open === k.kind && "rotate-180")} />
            </button>
            {open === k.kind && <ReasonKindEditor kind={k} onChange={update} bare={bare} />}
          </li>
        ))}
        {kinds.length === 0 && <li className={cn("py-3 text-sm text-muted-foreground", px)}>Ничего не нашлось.</li>}
      </ul>
    </section>
  );
}

function ReasonKindEditor({ kind, onChange, bare }: { kind: ReasonKind; onChange: (k: ReasonKind[]) => void; bare?: boolean }) {
  const [text, setText] = useState("");
  const [editing, setEditing] = useState<{ id: number; text: string } | null>(null);
  const { busy, run } = useAction();
  const act = async (name: string, fn: (k: string) => Promise<{ kinds: ReasonKind[] }>, ok?: string) => {
    try {
      const res = await run(name, fn, ok);
      if (res) onChange(res.kinds);
      return res;
    } catch {
      return undefined;
    }
  };
  return (
    <div className={cn("space-y-2 pb-4", bare ? "px-4" : "px-5 md:px-6")}>
      {kind.items.map((i) => (
        <div key={i.id} className="flex items-center gap-2 rounded-xl bg-muted/60 p-1.5 pl-3">
          {editing?.id === i.id ? (
            <>
              <input className={cn(input, "bg-card py-1.5")} value={editing.text} autoFocus
                     onChange={(e) => setEditing({ id: i.id, text: e.target.value.slice(0, 500) })} />
              <Button size="icon" className="press size-9 shrink-0 rounded-lg" disabled={!!busy || !editing.text.trim()} aria-label="Сохранить"
                      onClick={async () => { if (await act(`e${i.id}`, (k) => api.admin.editReason(i.id, { text: editing.text }, k), "Сохранено")) setEditing(null); }}>
                <Check />
              </Button>
              <Button size="icon" variant="ghost" className="size-9 shrink-0 rounded-lg" aria-label="Отмена" onClick={() => setEditing(null)}><X /></Button>
            </>
          ) : (
            <>
              <span className="min-w-0 flex-1 text-sm break-words">{i.text}</span>
              <Button size="icon" variant="ghost" className="size-9 shrink-0 rounded-lg" aria-label="Изменить"
                      onClick={() => setEditing({ id: i.id, text: i.text })}><Pencil /></Button>
              <Button size="icon" variant="ghost" className="size-9 shrink-0 rounded-lg text-cancel" aria-label="Удалить" disabled={!!busy}
                      onClick={() => act(`d${i.id}`, (k) => api.admin.editReason(i.id, { delete: true }, k), "Шаблон удалён")}><Trash2 /></Button>
            </>
          )}
        </div>
      ))}
      <div className="flex gap-2">
        <input className={input} placeholder="Новый шаблон" value={text} onChange={(e) => setText(e.target.value.slice(0, 500))} />
        <Button className="press h-11 shrink-0 rounded-xl" disabled={!!busy || !text.trim()}
                onClick={async () => { if (await act("add", (k) => api.admin.addReason(kind.kind, text.trim(), k), "Шаблон добавлен")) setText(""); }}>
          {busy === "add" ? <LoaderCircle className="animate-spin" /> : <Plus />} Добавить
        </Button>
      </div>
    </div>
  );
}

/** ТЗ 28.10 §2 (В1): the bot's messages an admin may reword; placeholders like {ФИО_тренера} are filled by the bot. */
export function TextsCard({ bare = false, filter = "" }: { bare?: boolean; filter?: string } = {}) {
  const { data, setData } = useLoad(() => api.admin.texts(), []);
  const [open, setOpen] = useState<string | null>(null);
  if (!data) return <Skeleton className="h-40 rounded-3xl" />;
  const q = filter.trim().toLowerCase();
  const items = q ? data.items.filter((t) => t.title.toLowerCase().includes(q) || t.text.toLowerCase().includes(q)) : data.items;
  const px = bare ? "px-4" : "px-5 md:px-6";
  return (
    <section className={cn("overflow-hidden", bare ? bareCard : "rounded-3xl bg-card shadow-lift")}>
      <div className={cn(bare ? "px-4 pt-4 pb-2" : "px-5 pt-5 pb-2 md:px-6")}>
        <span className="flex items-center justify-between gap-2">
          <h2 className="font-semibold">Тексты сообщений</h2>
          {bare && <AutoSaveBadge />}
        </span>
        <p className="text-sm text-muted-foreground">Что бот пишет кандидатам и сотрудникам. Слова в фигурных скобках бот заменит сам — их нужно оставить.</p>
      </div>
      <ul className="divide-y divide-border/60">
        {items.map((t) => (
          <li key={t.key}>
            <button className={cn("press flex w-full items-center gap-3 py-3.5 text-left", px)} onClick={() => setOpen(open === t.key ? null : t.key)}>
              <span className="min-w-0 flex-1">
                <span className="block font-medium">{t.title}</span>
                <span className="block text-sm text-muted-foreground">{t.edited ? "изменён" : "исходный текст"}</span>
              </span>
              <ChevronDown className={cn("size-4 shrink-0 text-muted-foreground transition-transform", open === t.key && "rotate-180")} />
            </button>
            {open === t.key && <TextEditor item={t} onSaved={(items) => setData({ items })} bare={bare} />}
          </li>
        ))}
        {items.length === 0 && <li className={cn("py-3 text-sm text-muted-foreground", px)}>Ничего не нашлось.</li>}
      </ul>
    </section>
  );
}

function TextEditor({ item, onSaved, bare }: { item: MessageText; onSaved: (items: MessageText[]) => void; bare?: boolean }) {
  const [text, setText] = useState(item.text);
  const { busy, run } = useAction();
  const save = async (value: string | null) => {
    try {
      const res = await run(value === null ? "reset" : "save", (k) => api.admin.saveText(item.key, value, k),
        value === null ? "Вернули исходный текст" : "Текст сохранён");
      if (res) {
        onSaved(res.items);
        setText(res.items.find((i) => i.key === item.key)?.text ?? text);
      }
    } catch {
      /* toast shown */
    }
  };
  const copy = async (p: string) => {
    try {
      await navigator.clipboard.writeText(`{${p}}`);
      toast.success(`Скопировано: {${p}}`);
    } catch {
      toast(`Не вышло скопировать — впишите вручную: {${p}}`);
    }
  };
  return (
    <div className={cn("space-y-2 pb-4", bare ? "px-4" : "px-5 md:px-6")}>
      <textarea rows={8} className={cn(input, "resize-y leading-snug")} value={text} onChange={(e) => setText(e.target.value.slice(0, 3500))} />
      {item.placeholders.length > 0 && (
        <div className="space-y-1">
          <p className="text-xs text-muted-foreground">Обязательно оставить (нажмите, чтобы скопировать):</p>
          {/* 19.12 (ТЗ редизайна): подстановки — чипами, а не мелкой серой строкой */}
          <div className="flex flex-wrap gap-1.5">
            {item.placeholders.map((p) => (
              <button key={p} type="button" onClick={() => void copy(p)}
                      className="press rounded-lg bg-muted px-2 py-1 font-mono text-xs text-foreground hover:bg-muted/70">
                {`{${p}}`}
              </button>
            ))}
          </div>
        </div>
      )}
      <div className="flex flex-wrap gap-2">
        <Button className="press h-11 rounded-xl" disabled={!!busy || text === item.text || !text.trim()} onClick={() => save(text)}>
          {busy === "save" && <LoaderCircle className="animate-spin" />} Сохранить
        </Button>
        {item.edited && (
          <Button variant="secondary" className="press h-11 rounded-xl" disabled={!!busy} onClick={() => save(null)}>
            <RotateCcw /> Вернуть исходный
          </Button>
        )}
      </div>
    </div>
  );
}


/** ТЗ 28.10 §10: one button to another Telegram bot or Mini App, for everyone, next to the role in the header. */
export function GlobalLinkCard({ bare = false }: { bare?: boolean } = {}) {
  const { data, setData } = useLoad(() => api.admin.globalLink(), []);
  const [title, setTitle] = useState<string | null>(null);
  const [url, setUrl] = useState<string | null>(null);
  const { busy, run } = useAction();
  if (!data) return <Skeleton className="h-32 rounded-3xl" />;
  const link = data.link;
  const t = title ?? link?.title ?? "";
  // 19.12 (ТЗ редизайна): пустое поле пусто — «https://t.me/» только placeholder, не мнимый черновик
  const u = url ?? link?.url ?? "";
  const save = async (active: boolean, ok: string) => {
    try {
      const res = await run("link", () => api.admin.saveGlobalLink({ title: t.trim(), url: u.trim(), active }), ok);
      if (res) { setData(res); setTitle(null); setUrl(null); }
    } catch {
      /* toast shown */
    }
  };
  return (
    <section className={cn("space-y-3", !bare && "rounded-3xl bg-card p-5 shadow-lift md:p-6")}>
      <div>
        <h2 className="font-semibold">Кнопка в другой бот</h2>
        <p className="text-sm text-muted-foreground">
          Появляется у всех в шапке приложения рядом с ролью и открывает другой бот или Mini App внутри Telegram.
          {link ? (link.active ? " Сейчас показывается." : " Сейчас скрыта — настройки сохранены.") : " Пока не создана."}
        </p>
      </div>
      <input className={input} placeholder="Название кнопки" value={t} onChange={(e) => setTitle(e.target.value.slice(0, 40))} />
      <input className={input} placeholder="https://t.me/имя_бота" value={u} inputMode="url" onChange={(e) => setUrl(e.target.value.slice(0, 300))} />
      {(!t.trim() || !u.trim()) && (
        <p className="text-xs text-muted-foreground">Укажите название и ссылку — без них кнопка не создаётся.</p>
      )}
      <div className="flex flex-wrap gap-2">
        <Button className="press h-11 rounded-xl" disabled={!!busy || !t.trim() || !u.trim()} onClick={() => save(link ? link.active : true, link ? "Сохранено" : "Кнопка создана")}>
          {busy === "link" && <LoaderCircle className="animate-spin" />} {link ? "Сохранить" : "Создать"}
        </Button>
        {link && (
          <Button variant="secondary" className="press h-11 rounded-xl" disabled={!!busy}
                  onClick={() => save(!link.active, link.active ? "Кнопка скрыта" : "Кнопка показана")}>
            {link.active ? "Скрыть" : "Показать"}
          </Button>
        )}
        {link && (
          <Button variant="ghost" className="press h-11 rounded-xl text-cancel" disabled={!!busy}
                  onClick={async () => { try { if (await run("del", () => api.admin.deleteGlobalLink(), "Кнопка удалена")) { setData({ link: null }); setTitle(null); setUrl(null); } } catch { /* */ } }}>
            <Trash2 /> Удалить
          </Button>
        )}
      </div>
    </section>
  );
}

/** ТЗ 29.10 §7: the label above the role in the header (the «выход» wordmark): any text, hidden or back to «выход».
 * The preview is the header's own look — the same font, size and colour — with the viewer's role under it. */
export function HeaderTitleCard({ bare = false, roleTitle }: { bare?: boolean; roleTitle?: string } = {}) {
  const { data, setData } = useLoad(() => api.admin.headerTitle(), []);
  const [text, setText] = useState<string | null>(null);
  const [pending, setPending] = useState<{ blob: Blob; url: string } | null>(null);
  const { busy, run } = useAction();
  if (!data) return <Skeleton className="h-32 rounded-3xl" />;
  const h = data.header;
  const t = text ?? h.text;
  const apply = (res: HeaderTitleState | undefined | false) => {
    if (res) {
      setData(res);
      setText(null);
      rememberHeader(res.header.visible ? res.header.text : null);
    }
  };
  const save = async (visible: boolean, ok: string) => {
    try {
      apply(await run("header", () => api.admin.saveHeaderTitle({ text: t.trim(), visible }), ok));
    } catch {
      /* toast shown */
    }
  };
  const saveImage = async () => {
    if (!pending) return;
    try {
      const res = await run("himg", () => api.admin.uploadHeaderImage(pending.blob), "Картинка сохранена");
      if (res) {
        setData({ ...data, image_url: res.image_url });
        URL.revokeObjectURL(pending.url);
        setPending(null);
      }
    } catch { /* toast shown */ }
  };
  const cancelImage = () => { if (pending) URL.revokeObjectURL(pending.url); setPending(null); };
  const shownInPreview = (text !== null ? text.trim() : h.visible ? h.text : "") || null;
  const previewUrl = pending?.url ?? data.image_url ?? undefined;
  return (
    <section className={cn("space-y-3", !bare && "rounded-3xl bg-card p-5 shadow-lift md:p-6")}>
      <div>
        <h2 className="font-semibold">Надпись над ролью</h2>
        <p className="text-sm text-muted-foreground">
          Слово в шапке приложения над ролью — у всех пользователей. Можно написать название работы, организации или проекта.
          {h.visible ? (h.default ? " Сейчас — исходная «выход»." : " Сейчас показывается.") : " Сейчас скрыта."}
        </p>
      </div>
      <div className="rounded-2xl bg-muted/50 px-5 py-3" aria-label="Предпросмотр шапки">
        <p className="mb-1 text-[11px] font-medium text-muted-foreground">Предпросмотр{pending ? " — новая картинка, ещё не сохранена" : ""}</p>
        {previewUrl ? (
          /* the header shows the picture as a strip ~5:1 (64 px tall next to the network name), not 16:9 —
             the preview must crop the same way, otherwise a 16:9 picture looks whole here and cut in the header */
          <span className="block aspect-[5/1] w-full overflow-hidden rounded-lg">
            {/* eslint-disable-next-line @next/next/no-img-element -- a local blob preview, next/image cannot take it */}
            <img src={previewUrl} alt={shownInPreview ?? ""} className="size-full object-cover" />
          </span>
        ) : (
          <Wordmark className="block text-xl leading-tight" text={shownInPreview} />
        )}
        <span className="flex min-w-0 items-center gap-1.5 text-[11px] font-semibold text-muted-foreground">
          <span className="size-1.5 shrink-0 rounded-full bg-primary" /> {roleTitle ?? "Администратор"}
        </span>
      </div>
      <input className={input} placeholder={data.fallback} value={t} maxLength={32}
             onChange={(e) => setText(e.target.value.slice(0, 32))} />
      <div className="flex flex-wrap gap-2">
        <Button className="press h-11 rounded-xl" disabled={!!busy || !t.trim() || (t.trim() === h.text && h.visible)}
                onClick={() => save(true, "Надпись сохранена")}>
          {busy === "header" && <LoaderCircle className="animate-spin" />} {h.visible ? "Сохранить" : "Сохранить и показать"}
        </Button>
        {h.visible && (
          <Button variant="secondary" className="press h-11 rounded-xl" disabled={!!busy} onClick={() => save(false, "Надпись скрыта")}>
            Скрыть
          </Button>
        )}
        {(!h.default || !h.visible) && (
          <Button variant="ghost" className="press h-11 rounded-xl" disabled={!!busy}
                  onClick={async () => { try { apply(await run("reset", () => api.admin.resetHeaderTitle(), "Вернули «выход»")); } catch { /* */ } }}>
            <RotateCcw /> Вернуть «{data.fallback}»
          </Button>
        )}
      </div>
      {/* 10.12: картинка вместо надписи — PNG/JPEG/WebP до 5 МБ, ориентир 16:9 */}
      <div className="flex flex-wrap items-center gap-2">
        <label className="press flex h-11 cursor-pointer items-center gap-2 rounded-xl bg-muted px-4 text-sm font-semibold">
          {busy === "himg" && <LoaderCircle className="size-4 animate-spin" />}
          {data.image_url || pending ? "Заменить картинку" : "Прикрепить картинку"}
          <input type="file" accept="image/png,image/jpeg,image/webp" className="hidden" disabled={!!busy}
                 onChange={async (e) => {
                   const f = e.target.files?.[0];
                   e.target.value = "";
                   if (!f) return;
                   try {
                     const blob = await compressImage(f, 1280, 0.85, true);
                     // хотфикс 10.12: выбор файла — только предпросмотр, применяется кнопкой «Сохранить картинку»
                     setPending((cur) => { if (cur) URL.revokeObjectURL(cur.url); return { blob, url: URL.createObjectURL(blob) }; });
                   } catch { /* toast */ }
                 }} />
        </label>
        {pending ? (
          <>
            <Button className="press h-11 rounded-xl" disabled={!!busy} onClick={() => void saveImage()}>
              {busy === "himg" && <LoaderCircle className="animate-spin" />} Сохранить картинку
            </Button>
            <Button variant="ghost" className="press h-11 rounded-xl" disabled={!!busy} onClick={cancelImage}>
              Отмена
            </Button>
          </>
        ) : data.image_url ? (
          <Button variant="ghost" className="press h-11 rounded-xl" disabled={!!busy}
                  onClick={async () => {
                    try {
                      const res = await run("himgdel", () => api.admin.resetHeaderImage(), "Картинка убрана");
                      if (res) setData({ ...data, image_url: null });
                    } catch { /* toast */ }
                  }}>
            Убрать картинку
          </Button>
        ) : null}
      </div>
      <p className="text-xs text-muted-foreground">
        PNG, JPEG или WebP до 5 МБ; прозрачный фон PNG сохраняется. Шапка показывает картинку полоской —
        ориентир 5:1, например 1280×256 px (длинная сторона сжимается до 1280 px автоматически).
        Другие пропорции принимаются, но обрезаются по центру под полоску: 16:9 обрежется сверху и снизу,
        8:1 и 10:1 — по бокам. Важное держите в центре. Когда картинка есть, текст надписи не печатается.
      </p>
      <p className="text-xs text-muted-foreground">У остальных изменится при следующем открытии приложения.</p>
    </section>
  );
}
