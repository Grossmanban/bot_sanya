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
  deadline_custom: boolean;
  deadline_value: string;
  deadline_unit: "sec" | "min" | "hour" | "day";
  reward_type: "money" | "lp" | "prize" | "none";
  reward_amount: string;
  reward_text: string;
  penalty_type: "money" | "lp" | "none";
  penalty_amount: string;
}

export const emptyPoll = (): PollState => ({
  question: "", description: "", options: [{ text: "", correct: false }],
  multiple: false, show_names: false, allow_suggest: false, allow_change: false, random_order: false, quiz: false,
  deadline_min: null, deadline_custom: false, deadline_value: "", deadline_unit: "min",
  reward_type: "none", reward_amount: "", reward_text: "", penalty_type: "none", penalty_amount: "",
});

const MAX_OPTIONS = 10;
const UNITS: { v: PollState["deadline_unit"]; label: string }[] = [
  { v: "sec", label: "секунды" }, { v: "min", label: "минуты" }, { v: "hour", label: "часы" }, { v: "day", label: "дни" },
];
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
            <button key={label} type="button" onClick={() => set({ deadline_min: v, deadline_custom: false })}
                    className={cn("press rounded-full px-3.5 py-1.5 text-sm font-semibold",
                      !value.deadline_custom && value.deadline_min === v ? "bg-primary text-primary-foreground" : "bg-muted")}>
              {label}
            </button>
          ))}
          <button type="button" onClick={() => set({ deadline_custom: true, deadline_min: null })}
                  className={cn("press rounded-full px-3.5 py-1.5 text-sm font-semibold",
                    value.deadline_custom ? "bg-primary text-primary-foreground" : "bg-muted")}>
            Своё время
          </button>
        </div>
        {value.deadline_custom && (
          <div className="flex items-center gap-2">
            <input className={cn(input, "h-11 w-28 text-center tabular")} inputMode="numeric" value={value.deadline_value}
                   onChange={(e) => set({ deadline_value: e.target.value.replace(/[^\d]/g, "") })} placeholder="Число" />
            <select className={cn(input, "h-11 flex-1")} value={value.deadline_unit}
                    onChange={(e) => set({ deadline_unit: e.target.value as PollState["deadline_unit"] })}>
              {UNITS.map((u) => <option key={u.v} value={u.v}>{u.label}</option>)}
            </select>
          </div>
        )}
        <p className="text-xs text-muted-foreground">Когда срок пройдёт, опрос закроется сам, а итоги придут вам и участникам.</p>
      </div>

      {value.quiz && (
        <div className="space-y-2 rounded-2xl bg-muted/40 p-3">
          <span className="block text-sm font-semibold">Награды викторины <span className="font-normal text-muted-foreground">· необязательно</span></span>
          <div className="space-y-1.5">
            <span className="block text-xs font-semibold text-muted-foreground">За правильный ответ</span>
            <div className="flex flex-wrap gap-2">
              {([["none", "Ничего"], ["money", "Бонус ₽"], ["lp", "Баллы LP"], ["prize", "Свой приз"]] as const).map(([v, label]) => (
                <button key={v} type="button" onClick={() => set({ reward_type: v })}
                        className={cn("press rounded-full px-3 py-1.5 text-xs font-semibold",
                          value.reward_type === v ? "bg-primary text-primary-foreground" : "bg-muted")}>
                  {label}
                </button>
              ))}
            </div>
            {(value.reward_type === "money" || value.reward_type === "lp") && (
              <input className={cn(input, "h-11")} inputMode="numeric" value={value.reward_amount}
                     onChange={(e) => set({ reward_amount: e.target.value.replace(/[^\d]/g, "") })}
                     placeholder={value.reward_type === "money" ? "Сумма бонуса, ₽" : "Сколько LP"} />
            )}
            {value.reward_type === "prize" && (
              <input className={cn(input, "h-11")} value={value.reward_text} maxLength={300}
                     onChange={(e) => set({ reward_text: e.target.value })} placeholder="Например: кофе за счёт компании" />
            )}
          </div>
          <div className="space-y-1.5">
            <span className="block text-xs font-semibold text-muted-foreground">За неправильный ответ</span>
            <div className="flex flex-wrap gap-2">
              {([["none", "Ничего"], ["money", "Штраф ₽"], ["lp", "Вычет LP"]] as const).map(([v, label]) => (
                <button key={v} type="button" onClick={() => set({ penalty_type: v })}
                        className={cn("press rounded-full px-3 py-1.5 text-xs font-semibold",
                          value.penalty_type === v ? "bg-primary text-primary-foreground" : "bg-muted")}>
                  {label}
                </button>
              ))}
            </div>
            {(value.penalty_type === "money" || value.penalty_type === "lp") && (
              <input className={cn(input, "h-11")} inputMode="numeric" value={value.penalty_amount}
                     onChange={(e) => set({ penalty_amount: e.target.value.replace(/[^\d]/g, "") })}
                     placeholder={value.penalty_type === "money" ? "Сумма штрафа, ₽" : "Сколько LP"} />
            )}
          </div>
          <p className="text-xs text-muted-foreground">Применяется один раз при закрытии опроса по итоговому ответу. Правильный — выбраны все правильные варианты и ни одного лишнего. Денежный бонус/штраф проводит владелец (или администратор с правом); баллы LP — при праве на LP.</p>
        </div>
      )}
    </div>
  );
}
