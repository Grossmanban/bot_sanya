import { ApiError, type OcrBudget } from "./api";
import { plural } from "./format";

/** «1 распознавание / 2 распознавания / 5 распознаваний». */
export const recognitions = (n: number) => `${n} ${plural(n, "распознавание", "распознавания", "распознаваний")}`;

/** 18.12: строка о лимите распознаваний для экрана — перерыв и его конец либо сколько осталось до него.
 * `warn` — осталось мало (последние идут только после вопроса) или уже перерыв; `hint` — «суммы можно вписать
 * вручную» (в мастере выплат; в LADDER вписывать нечего). */
export function ocrLine(budget: OcrBudget | null | undefined, now = Date.now(), hint = true):
  { text: string; warn: boolean } | null {
  if (!budget || budget.left == null) return null;
  if (budget.until && Date.parse(budget.until) > now) {
    // перерыв выставил сам OpenCode — время названо неточно: это «не раньше», замок может продлиться
    const tail = hint ? ". Суммы можно вписать вручную" : "";
    const text = budget.refused
      ? `OpenCode исчерпал лимит бесплатных моделей — ближайшая попытка не раньше ${budget.until_hm}${tail}`
      : `Перерыв в распознавании до ${budget.until_hm} — лимит исчерпан${hint ? ", суммы можно вписать вручную" : ""}`;
    return { text, warn: true };
  }
  return { text: `До перерыва осталось ещё ${recognitions(budget.left)}`, warn: budget.left <= budget.reserve };
}

/** 18.12: счётчик из ошибки сервера (429 ocr_limit / 409 ocr_confirm несут `ocr_budget`), если он там есть. */
export function budgetOf(e: unknown): OcrBudget | null {
  const budget = e instanceof ApiError ? e.data.ocr_budget : undefined;
  return budget && typeof budget === "object" ? (budget as OcrBudget) : null;
}
