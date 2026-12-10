/** 10.12: the phone numbers for calls — the input mask and the spelling, one for the employee's form,
 * «Команда» and «Обзвон». A Russian number is typed as +7 900 123-45-67; a number of another country keeps
 * its code (the server normalises the same way: contacts.normalize). */
export function formatPhoneInput(raw: string): string {
  const hasPlus = raw.startsWith("+");
  let d = raw.replace(/\D/g, "");
  if (!d) return hasPlus ? "+" : "";
  // Код страны угадывается только по первой цифре без «+»: 8 → 7, 9… → +7 9…, вставка 10 цифр — как на сервере.
  // Когда «+» уже есть (в том числе +7 при неполном номере), ничего не дописывать: иначе каждая клавиша и каждое
  // стирание добавляли семёрку (хотфикс 10.12: ввод +7985… превращался в +77985…).
  if (!hasPlus) {
    if (d[0] === "8") d = "7" + d.slice(1);
    else if (d[0] === "9") d = "7" + d;
    else if (d.length === 10 && d[0] !== "7") d = "7" + d;
  }
  if (d[0] === "7" && d.length <= 11) {
    const p = d.slice(1);
    let out = "+7";
    if (p.length > 0) out += " " + p.slice(0, 3);
    if (p.length > 3) out += " " + p.slice(3, 6);
    if (p.length > 6) out += "-" + p.slice(6, 8);
    if (p.length > 8) out += "-" + p.slice(8, 10);
    return out;
  }
  if (d.length === 12) return `+${d.slice(0, 3)} ${d.slice(3, 5)} ${d.slice(5, 8)}-${d.slice(8, 10)}-${d.slice(10)}`;
  if (d.length === 13) return `+${d.slice(0, 3)} ${d.slice(3, 6)} ${d.slice(6, 8)}-${d.slice(8, 10)}-${d.slice(10)}`;
  return "+" + d;
}

/** Only the digits of a typed number — to see whether it is complete. */
export function phoneDigits(value: string): string {
  return value.replace(/\D/g, "");
}

/** The number as it is dialled: tel:+7… */
export function telOf(value: string): string {
  return `tel:+${phoneDigits(value)}`;
}
