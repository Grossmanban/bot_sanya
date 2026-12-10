// Проверка маски номера (src/lib/phone.ts) без сборки и npm ci, Node 22:
//   node --experimental-strip-types frontend/scripts/phone-mask-check.mjs
// На машине без Node — одноразовый контейнер из корня репозитория:
//   docker run --rm -v "$(pwd):/app" -w /app node:22-alpine node --experimental-strip-types frontend/scripts/phone-mask-check.mjs
// Сценарий заказчика 10.12: ввод +7985… превращался в +77985… (маска дописывала семёрку на каждой клавише),
// стирание заполняло номер семёрками. Маска не должна менять уже набранные цифры.
import { formatPhoneInput, phoneDigits } from "../src/lib/phone.ts";

let fails = 0;
const assert = (c, m) => { if (!c) { fails++; console.error("ПРОВАЛ: " + m); } else console.log("  ок — " + m); };

function typeCheck(input, wantFinal, name) {
  let v = "", ok = true;
  for (let i = 0; i < input.length; i++) {
    v = formatPhoneInput(v + input[i]);
    const raw = input.slice(0, i + 1).replace(/\D/g, "");
    let want = raw;
    if (!input.startsWith("+") && raw) {
      if (raw[0] === "8") want = "7" + raw.slice(1);
      else if (raw[0] === "9") want = "7" + raw;
    }
    if (phoneDigits(v) !== want) { ok = false; console.error(`  шаг ${i} («${input[i]}»): «${v}» цифры ${phoneDigits(v)} ≠ ${want}`); }
  }
  assert(ok && v === wantFinal, `${name}: итог «${v}»`);
  return v;
}

console.log("1. Посимвольный ввод — цифры не искажаются");
const full = typeCheck("+79853010101", "+7 985 301-01-01", "ввод +79853010101 (сценарий заказчика)");
typeCheck("89853010101", "+7 985 301-01-01", "ввод 89853010101");
typeCheck("9853010101", "+7 985 301-01-01", "ввод 9853010101 без кода");
typeCheck("79853010101", "+7 985 301-01-01", "ввод 79853010101 без плюса");
typeCheck("+493012345678", "+493 01 234-56-78", "ввод номера другой страны +49…");

console.log("2. Стирание — цифры только убывают, поле очищается");
let v = full, ok = true, prev = phoneDigits(full).length;
while (v) {
  v = formatPhoneInput(v.slice(0, -1));
  const n = phoneDigits(v).length;
  if (n > prev) { ok = false; console.error(`  стирание: «${v}» цифр стало больше (${n} > ${prev})`); }
  prev = n;
}
assert(ok && v === "" && prev === 0, "стирание до пустого");

console.log("3. Вставка готового номера");
assert(formatPhoneInput("9001234567") === "+7 900 123-45-67", "вставка 9001234567");
assert(formatPhoneInput("89001234567") === "+7 900 123-45-67", "вставка 89001234567");
assert(formatPhoneInput("+7 900 123-45-67") === "+7 900 123-45-67", "вставка готового +7 900 123-45-67");
assert(formatPhoneInput("4951234567") === "+7 495 123-45-67", "вставка 10 цифр не с 9/8/7 — как сервер (contacts.normalize)");
assert(formatPhoneInput("+79853010101") === "+7 985 301-01-01", "сохранённый номер из базы");
assert(formatPhoneInput("") === "" && formatPhoneInput("+") === "+", "пусто и одиночный плюс");

if (fails) { console.error(`проверки маски: ${fails} провалов`); process.exit(1); }
console.log("проверки маски номера: всё прошло");
