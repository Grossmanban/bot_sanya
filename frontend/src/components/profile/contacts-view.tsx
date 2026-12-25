"use client";

import { useState } from "react";
import { Check, ChevronLeft, LoaderCircle, Phone, ShieldCheck } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { api, type ContactsView as ContactsViewT, type ProfileStatus } from "@/lib/api";
import { useAction, useLoad } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import { ContactRows, rowsBody, rowsChanged, rowsProblem, toRows, type ContactRow } from "./contact-rows";

const STATE: Record<ProfileStatus, { label: string; tone: string }> = {
  complete: { label: "Подтверждены", tone: "bg-go-soft text-go" },
  incomplete: { label: "Не указаны", tone: "bg-wait-soft text-wait" },
  pending: { label: "Ожидает подтверждения", tone: "bg-wait-soft text-wait" },
  rejected: { label: "Отклонены — исправьте", tone: "bg-cancel-soft text-cancel" },
};

/** 10.12 (просьба заказчика): «Контакты для связи» — the numbers a manager calls the person by. Mandatory:
 * without a confirmed number the person is reminded. A change is a request — the manager calls the number,
 * makes sure it is that person and confirms («Команда»). The first number is the main one; up to four spare
 * ones — if the main one does not answer, the next is rung. */
export function ContactsView({ onBack }: { onBack: () => void }) {
  const { data, setData } = useLoad(() => api.myContacts(), []);
  return (
    <div className="mx-auto max-w-2xl space-y-4">
      <div className="mb-5 flex items-center gap-2">
        <button onClick={onBack} className="press -ml-2 grid size-10 place-items-center rounded-full hover:bg-muted" aria-label="Назад">
          <ChevronLeft className="size-5" />
        </button>
        <h1 className="font-display text-xl font-semibold">Контакты для связи</h1>
      </div>
      {!data ? <Skeleton className="h-96 rounded-3xl" /> : <Form data={data} setData={setData} />}
    </div>
  );
}

function Form({ data, setData }: { data: ContactsViewT; setData: (v: ContactsViewT) => void }) {
  const { contacts, state, pending, rejected, replacement } = data;
  const [rows, setRows] = useState<ContactRow[]>(() => toRows((rejected ?? pending)?.data.contacts ?? contacts));
  const { busy, run } = useAction();
  const s = STATE[state.status];
  const editing = !pending;
  const problem = rowsProblem(rows);
  // nothing changed against what is already confirmed — there is nothing to send
  const dirty = rowsChanged(rows, contacts);
  const asked = !!replacement && (replacement.status === "sent" || replacement.status === "waiting");

  /** 25.12 (ТЗ «Пешеходы» №16): the button marks the manager's request «Ждёт номер» (opening this screen does
   * it too) and scrolls to the form. */
  async function acknowledge() {
    try {
      const res = await api.myContacts();
      setData(res);
      document.getElementById("contacts-form")?.scrollIntoView({ behavior: "smooth", block: "start" });
    } catch {
      /* toast shown */
    }
  }

  return (
    <section className="space-y-4 rounded-3xl bg-card p-5 shadow-lift md:p-6">
      <div className="flex flex-wrap items-center gap-2">
        <span className="grid size-10 place-items-center rounded-xl bg-muted">
          <Phone className="size-5" strokeWidth={1.8} />
        </span>
        <span className={cn("inline-flex rounded-full px-2.5 py-1 text-xs font-semibold", s.tone)}>{s.label}</span>
      </div>
      <p className="text-sm leading-relaxed text-muted-foreground">
        По этим номерам с вами связывается руководитель — например, чтобы предложить выход на смену.
        Указывайте номер, по которому действительно можно дозвониться.
      </p>

      {contacts.length > 0 && (
        <div className="space-y-2 rounded-2xl bg-muted/50 p-4">
          <p className="text-sm text-muted-foreground">Действуют:</p>
          {contacts.map((c) => (
            <p key={c.id} className="flex flex-wrap items-baseline gap-x-2 text-[15px] font-semibold tabular">
              {c.pretty}
              <span className="text-xs font-normal text-muted-foreground">{c.primary ? "основной" : c.label || "запасной"}</span>
            </p>
          ))}
        </div>
      )}

      {asked && replacement && (
        <div className="space-y-2 rounded-2xl bg-wait-soft px-4 py-3 text-sm text-wait">
          <p className="font-semibold">Руководитель просит заменить номер</p>
          {replacement.reason && <p>{replacement.reason}</p>}
          <p className="text-foreground/75">Запрос: {replacement.status_label}. Укажите актуальный номер в форме ниже.</p>
          <Button size="sm" className="press h-10 rounded-xl px-4 font-semibold" disabled={!!busy} onClick={() => void acknowledge()}>
            Указать новый номер
          </Button>
        </div>
      )}

      {rejected && (
        <p className="rounded-2xl bg-cancel-soft px-4 py-3 text-sm">
          Руководитель отклонил номера: <b>{rejected.reason}</b>. Исправьте и отправьте снова.
        </p>
      )}
      {pending && (
        <>
          <p className="rounded-2xl bg-wait-soft px-4 py-3 text-sm">
            Номера на проверке: руководителю нужно позвонить и убедиться, что это вы. После подтверждения по ним
            можно будет дозвониться. До решения новые изменения отправить нельзя.
          </p>
          <ul className="space-y-2">
            {pending.data.contacts.map((c, i) => (
              <li key={i} className="flex flex-wrap items-center gap-2 text-[15px] font-semibold tabular">
                <Phone className="size-4 shrink-0 text-muted-foreground" /> {c.pretty ?? c.phone}
                <span className="text-xs font-normal text-muted-foreground">{i === 0 ? "основной" : c.label || "запасной"}</span>
              </li>
            ))}
          </ul>
          <p className="flex items-center gap-2 text-sm text-muted-foreground">
            <Check className="size-4 text-go" /> Как только руководитель подтвердит, номера появятся здесь.
          </p>
        </>
      )}

      {editing && (
        <div id="contacts-form" className="space-y-4">
          <ContactRows rows={rows} onChange={setRows} disabled={!!busy} />
          {problem && <p className="text-xs text-muted-foreground">{problem}</p>}
          <p className="flex items-start gap-2 text-xs text-muted-foreground">
            <ShieldCheck className="mt-0.5 size-4 shrink-0" />
            Номера видят только ваши руководители. Изменения вступают в силу после подтверждения — так у команды
            всегда есть рабочий способ дозвониться до вас.
          </p>
          <Button className="press h-12 w-full rounded-2xl text-[15px] font-semibold" disabled={!!busy || !!problem || !dirty}
                  onClick={async () => {
                    try {
                      const res = await run("send", (k) => api.saveContacts(rowsBody(rows), k), "Отправлено — руководитель позвонит и подтвердит");
                      if (res) {
                        setData(res);
                        setRows(toRows(res.pending?.data.contacts ?? res.contacts));
                      }
                    } catch {
                      /* toast shown */
                    }
                  }}>
            {busy && <LoaderCircle className="animate-spin" />} Отправить на подтверждение
          </Button>
        </div>
      )}
    </section>
  );
}
