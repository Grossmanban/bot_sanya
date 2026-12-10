/** 10.12: the phone numbers for calls — the input mask and the spelling, one for the employee's form,
 * «Команда» and «Обзвон». A Russian number is typed as +7 900 123-45-67; a number of another country keeps
 * its code (the server normalises the same way: contacts.normalize). */
export function formatPhoneInput(raw: string): string {
  let s = raw.replace(/[^\d+]/g, "");
  s = s.startsWith("+") ? "+" + s.slice(1).replace(/\+/g, "") : s.replace(/\+/g, "");
  let d = s.slice(1);
  if (d.length === 11 && d[0] === "8") d = "7" + d.slice(1); // 8 900… — the same number as +7 900…
  if (d.length === 10) d = "7" + d; // typed without the code — a Russian number
  if (d.length === 11 && d[0] === "7") return `+7 ${d.slice(1, 4)} ${d.slice(4, 7)}-${d.slice(7, 9)}-${d.slice(9)}`;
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
