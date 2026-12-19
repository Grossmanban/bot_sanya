// Проверка групп и поиска настроек (src/lib/settings-groups.ts) без сборки и npm ci, Node 22:
//   node --experimental-strip-types frontend/scripts/settings-groups-check.mjs
// На машине без Node — одноразовый контейнер из корня репозитория:
//   docker run --rm -v "$(pwd):/app" -w /app node:22-alpine node --experimental-strip-types frontend/scripts/settings-groups-check.mjs
// 11.12 (ТЗ финансовой системы, §18): настройки руководителя собраны в сворачиваемые группы, по ним можно искать.
// Здесь проверяется то, что легко сломать молча: ни одна настройка не правится в двух группах, каждая строка
// экрана достижима поиском, владельцу показываются его группы, а администратору — нет.
import { readFileSync } from "node:fs";
import { DEFAULT_OPEN, GROUPS, ROWS, SEARCH, findSettings, parseList } from "../src/lib/settings-groups.ts";

let fails = 0;
const assert = (c, m) => { if (!c) { fails++; console.error("ПРОВАЛ: " + m); } else console.log("  ок — " + m); };
const section = readFileSync(new URL("../src/components/admin/settings-section.tsx", import.meta.url), "utf8");

// 1. группы: уникальные имена, открытые по умолчанию существуют
const ids = GROUPS.map((g) => g.id);
assert(new Set(ids).size === ids.length, "имена групп уникальны");
assert(DEFAULT_OPEN.every((id) => ids.includes(id)), "группы, открытые по умолчанию, существуют: " + DEFAULT_OPEN.join(", "));
assert(GROUPS.every((g) => g.title && g.hint), "у каждой группы есть название и подсказка");

// 2. ни одна настройка не правится в двух группах — иначе «изменено» и поиск указывали бы в два места
const owner = new Map();
for (const g of GROUPS) for (const k of g.keys) {
  if (owner.has(k)) assert(false, `настройка ${k} — и в «${owner.get(k)}», и в «${g.title}»`);
  owner.set(k, g.title);
}
assert(true, `${owner.size} настроек распределены по группам без повторов`);

// 3. каждая настройка, которую экран правит напрямую, лежит в своей группе
const used = new Set([...section.matchAll(/cfg\.([a-z_]+)/g)].map((m) => m[1]));
const orphan = [...used].filter((k) => !owner.has(k));
assert(orphan.length === 0, "у каждой правимой на экране настройки есть группа" + (orphan.length ? " — вне групп: " + orphan.join(", ") : ""));

// 4. каждая строка экрана достижима поиском
const anchors = new Set(SEARCH.map((h) => h.anchor));
const drawn = [...section.matchAll(/\bk="([a-z_-]+)"/g)].map((m) => m[1]).filter((k) => k !== "${");
const unreachable = [...new Set(drawn)].filter((k) => !anchors.has(k));
assert(unreachable.length === 0, "поиск находит каждую строку экрана" + (unreachable.length ? " — вне поиска: " + unreachable.join(", ") : ""));
assert(ROWS.every((r) => anchors.has(r.enabled)), "каждое автоматическое сообщение — в поиске");

// 5. каждая строка поиска находится по своему названию; строки владельца скрыты администратору
const owners = new Set(GROUPS.filter((g) => g.owner).map((g) => g.id));
let selfFound = 0;
for (const h of SEARCH) {
  if (findSettings(h.title, true).some((x) => x.anchor === h.anchor && x.title === h.title)) selfFound++;
  else assert(false, `строка «${h.title}» не находится по своему названию`);
}
assert(selfFound === SEARCH.length, `${SEARCH.length} строк поиска находятся по названию`);
assert(SEARCH.every((h) => ids.includes(h.group)), "у каждой строки поиска есть её группа");
const hidden = SEARCH.filter((h) => owners.has(h.group)).length;
assert(hidden > 0 && findSettings("а", false).length === 0 && findSettings("", false).length === 0, "пустой запрос и одна буква не ищутся");
for (const probe of ["комисси", "фонд", "копилк"]) {
  const mine = findSettings(probe, true).length;
  const theirs = findSettings(probe, false).length;
  assert(mine > 0 && theirs === 0, `«${probe}»: владельцу — ${mine} строк, администратору — ни одной`);
}
assert(findSettings("снег", false).some((h) => h.anchor === "snow_enabled"), "«снег» — отдельный тумблер снега (ключевое слово)");
assert(findSettings("новый год", false).some((h) => h.anchor === "festive_theme"), "«новый год» — новогодняя тема (ключевое слово)");
assert(findSettings("тихие часы", false).some((h) => h.anchor === "staff_digest_quiet"), "«тихие часы» — несколько слов подряд");
assert(findSettings("погрешность", false)[0]?.anchor === "analytics_tolerance_hours", "«погрешность» — аналитика: погрешность времени");
assert(findSettings("лимит", false).some((h) => h.anchor === "team_limits_enabled"), "«лимит» — командные лимиты");
assert(findSettings("ё", false).length === 0 && findSettings("отчёт", false).some((h) => h.anchor === "fact_request_enabled"), "«ё» и «е» — одна буква: «отчёт» находит запрос отчёта");

// 6. сохранённый список открытых групп читается терпимо к мусору
const known = ["app", "notify"];
assert(JSON.stringify(parseList('["app","notify"]', known)) === '["app","notify"]', "список читается");
assert(JSON.stringify(parseList('["app","gone",7]', known)) === '["app"]', "неизвестные имена и мусор отбрасываются");
assert(parseList("not json", known) === null && parseList('{"a":1}', known) === null && parseList(null, known) === null, "битый файл — null: берётся то, что открыто по умолчанию");

if (fails) { console.error(`проверка групп настроек: ${fails} провалов`); process.exit(1); }
console.log(`проверка групп настроек: всё прошло — ${GROUPS.length} групп, ${owner.size} настроек, ${SEARCH.length} строк поиска`);
