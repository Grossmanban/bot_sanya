"use client";

import { Check, Plus, Trash2 } from "lucide-react";
import { Switch } from "@/components/ui/switch";
import { cn } from "@/lib/utils";

/** 11.12: the «Опрос» half of the broadcast composer — the question, the optional description, the options and the
 * voting settings. Controlled: the parent keeps the state and sends it as `poll` in the broadcast draft. */

export interface PollState {
  question: string;
  description: string;
  options: { text: string; correct: boolean }[];
  multiple: boolean;
  show_names: boolean;
  allow_suggest: boolean;
  allow_change: boolean;
  random_order: boolean;
  quiz: boolean;
  deadline_min: number | null;
}

export const emptyPoll = (): PollState => ({
  question: "", description: "", options: [{ text: "", correct: false }],
  multiple: false, show_names: false, allow_suggest: false, allow_change: false, random_order: false, quiz: false,
  deadline_min: null,
});

const MAX_OPTIONS = 10;
const input = "w-full rounded-2xl border-0 bg-muted px-4 text-sm outline-none focus:ring-2 focus:ring-ring/25";

function Toggle({ label, hint, checked, onChange }: { label: string; hint: string; checked: boolean; onChange: (v: boolean) => void }) {
  return (
    <label className="flex cursor-pointer items-center gap-3 rounded-2xl bg-muted/50 px-4 py-3">
      <span className="min-w-0 flex-1">
        <span className="block text-sm font-semibold">{label}</span>
        <span className="block text-xs text-muted-foreground">{hint}</span>
      </span>
      <Switch checked={checked} onCheckedChange={onChange} />
    </label>
  );
}

export function PollFields({ value, onChange }: { value: PollState; onChange: (p: PollState) => void }) {
  const set = (patch: Partial<PollState>) => onChange({ ...value, ...patch });
  const setOpt = (i: number, patch: Partial<{ text: string; correct: boolean }>) =>
    set({ options: value.options.map((o, j) => (j === i ? { ...o, ...patch } : o)) });
  return (
    <div className="space-y-4">
      <div className="space-y-1.5">
        <span className="block text-sm font-semibold">Вопрос опроса</span>
        <input className={cn(input, "h-12")} value={value.question} maxLength={200}
               onChange={(e) => set({ question: e.target.value })} placeholder="Например: идём на субботник в субботу?" />
      </div>
      <div className="space-y-1.5">
        <span className="block text-sm font-semibold">Описание <span className="font-normal text-muted-foreground">· необязательно</span></span>
        <textarea className={cn(input, "min-h-20 py-3")} value={value.description} maxLength={1000}
                  onChange={(e) => set({ description: e.target.value })} placeholder="Пояснение к вопросу — что именно спрашиваем и зачем" />
      </div>

      <div className="space-y-2">
        <span className="block text-sm font-semibold">Варианты ответа</span>
        {value.options.map((o, i) => (
          <div key={i} className="flex items-center gap-2">
            <input className={cn(input, "h-11 min-w-0 flex-1")} value={o.text} maxLength={120}
                   onChange={(e) => setOpt(i, { text: e.target.value })} placeholder={`Вариант ${i + 1}`} />
            {value.quiz && (
              <button type="button" title="Правильный ответ" onClick={() => setOpt(i, { correct: !o.correct })}
                      className={cn("press grid size-11 shrink-0 place-items-center rounded-2xl",
                        o.correct ? "bg-go-soft text-go" : "bg-muted text-muted-foreground")}>
                <Check className="size-4" strokeWidth={3} />
              </button>
            )}
            <button type="button" title="Убрать вариант" disabled={value.options.length <= 1}
                    onClick={() => set({ options: value.options.filter((_, j) => j !== i) })}
                    className="press grid size-11 shrink-0 place-items-center rounded-2xl bg-muted text-muted-foreground disabled:opacity-40">
              <Trash2 className="size-4" />
            </button>
          </div>
        ))}
        {value.options.length < MAX_OPTIONS && (
          <button type="button" onClick={() => set({ options: [...value.options, { text: "", correct: false }] })}
                  className="press flex items-center gap-2 rounded-2xl bg-muted px-4 py-2.5 text-sm font-semibold text-muted-foreground">
            <Plus className="size-4" /> Добавить ещё вариант
          </button>
        )}
        {value.quiz && <p className="text-xs text-muted-foreground">Отметьте галочкой один или несколько правильных ответов — они откроются участникам после закрытия.</p>}
      </div>

      <div className="space-y-2">
        <Toggle label="Несколько ответов" hint="Можно выбрать больше одного варианта (иначе — только один)"
                checked={value.multiple} onChange={(v) => set({ multiple: v })} />
        <Toggle label="Показывать имена участников" hint="Рядом с вариантами видно, кто проголосовал (иначе — анонимно)"
                checked={value.show_names} onChange={(v) => set({ show_names: v })} />
        <Toggle label="Участники предлагают варианты" hint="Можно добавить свой вариант ответа (до трёх на человека)"
                checked={value.allow_suggest} onChange={(v) => set({ allow_suggest: v })} />
        <Toggle label="Участники могут изменить ответ" hint="Разрешить переголосовать, пока опрос открыт"
                checked={value.allow_change} onChange={(v) => set({ allow_change: v })} />
        <Toggle label="Случайный порядок" hint="У каждого участника варианты перемешаны по-своему"
                checked={value.random_order} onChange={(v) => set({ random_order: v })} />
        <Toggle label="Правильные ответы (викторина)" hint="Отметить правильные варианты — участники увидят их после закрытия"
                checked={value.quiz} onChange={(v) => set({ quiz: v, options: value.options.map((o) => ({ ...o, correct: v ? o.correct : false })) })} />
      </div>

      <div className="space-y-1.5">
        <span className="block text-sm font-semibold">Срок опроса</span>
        <div className="flex flex-wrap gap-2">
          {([[null, "Без срока"], [30, "30 мин"], [60, "1 час"], [180, "3 часа"], [360, "6 часов"], [1440, "Сутки"]] as const).map(([v, label]) => (
            <button key={label} type="button" onClick={() => set({ deadline_min: v })}
                    className={cn("press rounded-full px-3.5 py-1.5 text-sm font-semibold",
                      value.deadline_min === v ? "bg-primary text-primary-foreground" : "bg-muted")}>
              {label}
            </button>
          ))}
        </div>
        <p className="text-xs text-muted-foreground">Когда срок пройдёт, опрос закроется сам, а итоги придут вам и участникам.</p>
      </div>
    </div>
  );
}
