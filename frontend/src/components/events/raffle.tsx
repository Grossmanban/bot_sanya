"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Disc3, LoaderCircle, Megaphone, PartyPopper, RotateCcw, Trophy, Volume2, VolumeX } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { api, type LiveEvent, type RaffleState } from "@/lib/api";
import { plural, rub } from "@/lib/format";
import { readLocal, useAction, writeLocal } from "@/lib/hooks";
import { useMediaQuery } from "@/lib/use-media";
import { tapHaptic } from "@/lib/telegram";
import { cn } from "@/lib/utils";
import { Avatar } from "../avatar";
import { prizeText } from "../lifecycle";
import { useCountdown } from "./live";

/** The wheel of fortune (10.12): whoever confirmed the threshold is on the wheel; when the people are called up,
 * the wheel turns on every open screen at the same moment — the angle is counted from the server's clock and the
 * moment of the turn, not from a timer of this screen. A latecomer sees the turn once, then the winner at once. */

const TURNS = 6;                     // full circles in one turn
const CONFETTI = ["#d9820b", "#f5a524", "#0e9f6e", "#3dd68c", "#e5484d", "#161a33", "#eceef8"];

const ease = (p: number) => 1 - Math.pow(1 - p, 4);
const norm = (deg: number) => ((deg % 360) + 360) % 360;
/** Which sector stands under the pointer (12 o'clock) when the wheel is turned by `rotation` degrees. */
const sectorAt = (rotation: number, count: number) => Math.floor((norm(360 - rotation) / 360) * count) % count;
/** The angle that stops the pointer inside sector `k` — a little off its middle, never exactly on a line; the shift
 * is the same on every screen (it comes from the event and the number of the turn). */
const landing = (k: number, count: number, seed: number) => norm(360 - (k + 0.5 + (((seed * 37) % 41) - 20) / 100) * (360 / count));

/** The wheel's sounds on WebAudio, no files: a short tick under every sector the pointer passes and a fanfare at
 * the stop. Silent until the person taps the speaker — a phone lets sound start only after a tap. */
class WheelAudio {
  private ctx: AudioContext | null = null;

  on() {
    const Ctx = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!Ctx) return;
    this.ctx ??= new Ctx();
    void this.ctx.resume();
  }

  private tone(freq: number, at: number, dur: number, gain: number, type: OscillatorType = "triangle", slide?: number) {
    const ctx = this.ctx;
    if (!ctx) return;
    const t = ctx.currentTime + at;
    const osc = ctx.createOscillator();
    const g = ctx.createGain();
    osc.type = type;
    osc.frequency.setValueAtTime(freq, t);
    if (slide) osc.frequency.exponentialRampToValueAtTime(slide, t + dur);
    g.gain.setValueAtTime(0.0001, t);
    g.gain.exponentialRampToValueAtTime(gain, t + 0.012);
    g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
    osc.connect(g).connect(ctx.destination);
    osc.start(t);
    osc.stop(t + dur + 0.03);
  }

  tick() { this.tone(1500, 0, 0.045, 0.07, "square", 900); }
  fanfare() { [523.25, 659.25, 783.99, 1046.5].forEach((f, i) => this.tone(f, i * 0.13, i === 3 ? 0.75 : 0.22, 0.16)); }
}

function sectorPath(c: number, r: number, a0: number, a1: number) {
  const point = (a: number) => [c + r * Math.sin((a * Math.PI) / 180), c - r * Math.cos((a * Math.PI) / 180)];
  const [x0, y0] = point(a0);
  const [x1, y1] = point(a1);
  return `M${c},${c} L${x0.toFixed(2)},${y0.toFixed(2)} A${r},${r} 0 ${a1 - a0 > 180 ? 1 : 0} 1 ${x1.toFixed(2)},${y1.toFixed(2)} Z`;
}

/** «Артём С.» on a sector; a crowd is named shorter — a first name, then initials. */
function label(name: string, count: number) {
  const parts = name.split(" ").filter(Boolean);
  if (count > 30) return parts.map((p) => p[0]).join("").slice(0, 3);
  if (count > 16) return parts[0].slice(0, 9);
  return name.length > 13 ? `${name.slice(0, 12)}…` : name;
}

/** The wheel itself: ink sectors with names, a pointer at 12 o'clock, the winning sector outlined. */
function Wheel({ names, rotation, winner, size = 296 }: { names: string[]; rotation: number; winner: number | null; size?: number }) {
  const count = names.length;
  const c = size / 2;
  const r = c - 9;
  const step = count ? 360 / count : 360;
  const font = count > 30 ? 10 : count > 16 ? 11 : count > 8 ? 12 : 13;
  return (
    <div className="relative mx-auto" style={{ width: size, height: size }}>
      <svg viewBox={`0 0 ${size} ${size}`} width={size} height={size} className="block" role="img" aria-label="Колесо удачи">
        <circle cx={c} cy={c} r={r + 8} className="fill-foreground" />
        <circle cx={c} cy={c} r={r + 4} className="fill-background" />
        <g transform={rotation ? `rotate(${rotation.toFixed(2)} ${c} ${c})` : undefined}>
          {count === 1 && <circle cx={c} cy={c} r={r} className={cn("fill-primary", winner === 0 && "stroke-wait")} strokeWidth={winner === 0 ? 3 : 0} />}
          {names.map((name, i) => {
            const a0 = i * step;
            const mid = a0 + step / 2;
            const dark = i % 2 === 0;
            const x = c + r * 0.64 * Math.sin((mid * Math.PI) / 180);
            const y = c - r * 0.64 * Math.cos((mid * Math.PI) / 180);
            // a name lies along the radius: outward on the right half, inward on the left one — never upside down
            const tilt = mid > 0 && mid < 180 ? mid - 90 : mid + 90;
            return (
              <g key={i}>
                {count > 1 && (
                  <path d={sectorPath(c, r, a0, a0 + step)}
                        className={cn("stroke-background", dark ? "fill-primary" : "fill-secondary")} strokeWidth={1.5} />
                )}
                <text x={x} y={y} transform={`rotate(${tilt} ${x} ${y})`} textAnchor="middle" dominantBaseline="middle"
                      fontSize={font} fontWeight={600} className={cn("select-none", dark ? "fill-primary-foreground" : "fill-foreground")}>
                  {label(name, count)}
                </text>
                {count > 1 && winner === i && <path d={sectorPath(c, r, a0, a0 + step)} className="fill-wait/20 stroke-wait" strokeWidth={3} />}
              </g>
            );
          })}
        </g>
        <circle cx={c} cy={c} r={27} className="fill-card stroke-border" strokeWidth={2} />
        <circle cx={c} cy={c} r={5} className="fill-foreground" />
        {/* the pointer */}
        <polygon points={`${c - 12},1 ${c + 12},1 ${c},27`} className={cn("transition-colors", winner != null ? "fill-wait" : "fill-foreground")} />
        <circle cx={c} cy={8} r={3} className="fill-background" />
      </svg>
      {!count && <p className="absolute inset-0 grid place-items-center px-10 text-center text-sm text-muted-foreground">Пока никто не дошёл до порога</p>}
    </div>
  );
}

/** A burst of paper for the moment the wheel stops. */
function Confetti({ active }: { active: boolean }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current;
    if (!active || !canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const w = canvas.clientWidth;
    const h = canvas.clientHeight;
    canvas.width = w * dpr;
    canvas.height = h * dpr;
    ctx.scale(dpr, dpr);
    const parts = Array.from({ length: 120 }, () => ({
      x: Math.random() * w, y: -12 - Math.random() * h * 0.3, vx: (Math.random() - 0.5) * 2.2, vy: 1.8 + Math.random() * 2.8,
      rot: Math.random() * Math.PI, vr: (Math.random() - 0.5) * 0.28, pw: 5 + Math.random() * 5, ph: 8 + Math.random() * 7,
      color: CONFETTI[Math.floor(Math.random() * CONFETTI.length)], sway: Math.random() * Math.PI * 2,
    }));
    let frame = 0;
    let raf = 0;
    const draw = () => {
      frame++;
      ctx.clearRect(0, 0, w, h);
      let alive = 0;
      for (const p of parts) {
        p.x += p.vx + Math.sin(frame / 14 + p.sway) * 0.7;
        p.y += p.vy;
        p.rot += p.vr;
        if (p.y < h + 24) alive++;
        ctx.save();
        ctx.translate(p.x, p.y);
        ctx.rotate(p.rot);
        ctx.fillStyle = p.color;
        ctx.fillRect(-p.pw / 2, -p.ph / 2, p.pw, p.ph);
        ctx.restore();
      }
      if (alive && frame < 270) raf = requestAnimationFrame(draw);
      else ctx.clearRect(0, 0, w, h);
    };
    raf = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(raf);
  }, [active]);
  return <canvas ref={ref} className="pointer-events-none absolute inset-0 h-full w-full" aria-hidden />;
}

/** «Закрутится само через 2:59» — while the people are called up and the timer is set. */
function AutoSpin({ at }: { at: string }) {
  const c = useCountdown(at);
  return <>Закрутится само через {c.days > 0 ? c.short : c.text}</>;
}

const INK = "font-display font-semibold tabular";

export function RafflePanel({ event, onChanged }: { event: LiveEvent; onChanged?: () => void }) {
  const r = event.raffle;
  return r ? <Raffle event={event} r={r} onChanged={onChanged} /> : null;
}

function Raffle({ event, r, onChanged }: { event: LiveEvent; r: RaffleState; onChanged?: () => void }) {
  const people = useMemo(() => new Map(event.leaderboard.map((x) => [x.user_id, x])), [event.leaderboard]);
  const names = r.wheel_ids.map((id) => people.get(id)?.short_name ?? people.get(id)?.name ?? "—");
  const count = Math.max(1, names.length);
  const winnerIndex = r.winner ? r.wheel_ids.indexOf(r.winner.user_id) : -1;
  const land = landing(Math.max(0, winnerIndex), count, event.id * 100 + r.spins);
  const total = TURNS * 360 + land;        // where the wheel stands after the last turn
  const calm = useMediaQuery("(prefers-reduced-motion: reduce)");
  const offset = useRef(0);                 // the server's clock against this device's
  useEffect(() => { offset.current = Date.parse(event.server_now) - Date.now(); }, [event.server_now]);

  const seen = `raffle-seen:${event.id}:${r.spins}`;
  const [play, setPlay] = useState<{ start: number } | null>(null);   // a local playback: the first look, «Пересмотреть»
  const [rotation, setRotation] = useState<number | null>(null);      // the last angle drawn (null — the wheel never turned here)
  const shown = useRef(0);                                            // the angle on the screen now
  const watched = useRef<number | null>(null);                        // the turn this screen has watched live
  const [celebrate, setCelebrate] = useState(0);
  const [sound, setSound] = useState(() => readLocal("raffle-sound") === "1");
  const loud = useRef(sound);                                         // what the running turn reads
  useEffect(() => { loud.current = sound; }, [sound]);
  const audio = useMemo(() => new WheelAudio(), []);

  const angle = rotation ?? (r.state === "done" ? total : 0);
  useEffect(() => { shown.current = angle; }, [angle]);

  useEffect(() => {
    if (r.state === "spinning") watched.current = r.spins;
  }, [r.state, r.spins]);

  // The turn: from the server's clock while it goes, from the first frame for a playback. The wheel starts from
  // where it stands, makes six circles and stops inside the winner's sector.
  const live = (r.state === "spinning" || (r.state === "done" && watched.current === r.spins)) && !!r.spun_at;
  useEffect(() => {
    if (calm) return;
    if (!play && !live) {
      // the first look at a wheel that has already stopped: the turn is shown once, then — the winner at once
      if (r.state === "done" && r.spins > 0 && watched.current !== r.spins && !readLocal(seen)) {
        writeLocal(seen, "1");
        setPlay({ start: performance.now() });
      }
      return;
    }
    const from = shown.current;
    const distance = TURNS * 360 + norm(land - from);
    const local = play?.start ?? 0;
    const started = r.spun_at ? Date.parse(r.spun_at) : 0;
    let last = -1;
    let raf = 0;
    const frame = () => {
      const gone = play ? performance.now() - local : Date.now() + offset.current - started;
      const q = Math.min(1, Math.max(0, gone / (r.spin_s * 1000)));
      shown.current = from + distance * ease(q);
      setRotation(shown.current);
      const sector = sectorAt(shown.current, count);
      if (sector !== last) {
        last = sector;
        if (loud.current) audio.tick();
      }
      if (q < 1) raf = requestAnimationFrame(frame);
      else {
        writeLocal(seen, "1");
        setPlay(null);
        setCelebrate((n) => n + 1);
        if (loud.current) audio.fanfare();
      }
    };
    raf = requestAnimationFrame(frame);
    return () => cancelAnimationFrame(raf);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- a new playback, turn or winner starts a new run
  }, [play, live, r.spun_at, r.spin_s, land, total, calm]);

  const drawn = r.state === "done" && r.spins > 0 && !!r.winner;
  const mine = drawn && !!event.my.winner;
  const prize = prizeText(event);

  function toggleSound() {
    tapHaptic();
    if (!sound) audio.on();
    setSound(!sound);
    writeLocal("raffle-sound", sound ? "0" : "1");
  }

  let status: string;
  if (r.state === "spinning" || play) status = "Колесо крутится…";
  else if (r.state === "ready") status = "Приём заявок закрыт. Скоро всех позовут на розыгрыш — придёт сообщение.";
  else if (r.state === "invited") status = "Вас позвали — колесо вот-вот закрутится. Не уходите.";
  else if (r.state === "done") status = "Колесо остановилось — победитель определён.";
  else status = r.why ?? "";

  return (
    <section className="relative space-y-4 overflow-hidden rounded-3xl bg-card p-5 shadow-lift md:p-6">
      <Confetti key={celebrate} active={celebrate > 0} />
      <div className="relative flex items-center justify-between">
        <h2 className="flex items-center gap-2 font-semibold"><Disc3 className="size-4" /> Колесо удачи</h2>
        <button type="button" aria-label={sound ? "Выключить звук" : "Включить звук"} aria-pressed={sound}
                className={cn("press grid size-9 place-items-center rounded-full", sound ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground")}
                onClick={toggleSound}>
          {sound ? <Volume2 className="size-4" /> : <VolumeX className="size-4" />}
        </button>
      </div>

      <Wheel names={names} rotation={angle} winner={drawn && !play ? winnerIndex : null} />

      <div className="relative space-y-1.5 text-center">
        {r.state === "invited" && r.raffle_at && <p className={cn(INK, "text-lg")}><AutoSpin at={r.raffle_at} /></p>}
        <p className="text-sm text-muted-foreground">{status}</p>
        {r.wheel > 0 && r.state !== "done" && (
          <p className="text-sm">
            В колесе: {r.wheel} {plural(r.wheel, "человек", "человека", "человек")}{r.wheel <= 6 ? ` — ${names.join(", ")}` : ""}
          </p>
        )}
        {!sound && (r.state === "invited" || r.state === "spinning" || play) && (
          <p className="text-xs text-muted-foreground">Звук — по кнопке с динамиком справа</p>
        )}
      </div>

      {drawn && !play && (
        <div className="pop relative rounded-3xl bg-wait-soft p-5 text-center">
          <p className="text-xs font-bold tracking-wide text-wait uppercase">Победитель розыгрыша</p>
          <Avatar user={{ name: r.winner!.name }} className="mx-auto mt-3 size-16 rounded-full text-xl" />
          <p className="mt-3 font-display text-2xl font-semibold break-words">{r.winner!.short_name}</p>
          {mine && <p className="mt-1 text-sm font-semibold text-go">Это вы! 🎉</p>}
          {prize && <p className="mt-2 flex items-center justify-center gap-1.5 text-[15px] font-medium"><Trophy className="size-4 shrink-0 text-wait" />{prize}</p>}
          <p className="mt-1 text-xs text-muted-foreground">Прокрут №{r.spins}</p>
          <Button variant="ghost" size="sm" className="press mt-2 rounded-xl text-muted-foreground"
                  onClick={() => { tapHaptic(); setPlay({ start: performance.now() }); }}>
            <RotateCcw /> Пересмотреть
          </Button>
        </div>
      )}

      {event.can_manage && r.state !== "closed" && <Controls event={event} r={r} onChanged={onChanged} />}

      {r.history.length > 1 && (
        <details className="group rounded-2xl bg-muted/40 px-4 py-3">
          <summary className="cursor-pointer text-sm font-medium">История розыгрышей <span className="text-muted-foreground">{r.history.length}</span></summary>
          <ul className="mt-2 divide-y">
            {[...r.history].reverse().map((h) => (
              <li key={h.spin} className="flex items-center justify-between gap-3 py-1.5 text-sm">
                <span className="min-w-0 truncate">№{h.spin} — {h.short_name}</span>
                <span className="shrink-0 text-xs text-muted-foreground">{h.by_hand ? "вручную" : "по таймеру"} · {h.spun_at.slice(11, 16)}</span>
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}

const CHIP = "press h-9 flex-1 rounded-xl bg-card text-sm font-semibold tabular ring-1 ring-border";

/** The manager's buttons: call the people up, turn the wheel (again — without the former winners), pay the bonus. */
function Controls({ event, r, onChanged }: { event: LiveEvent; r: RaffleState; onChanged?: () => void }) {
  const { busy, run } = useAction();
  const [exclude, setExclude] = useState(true);
  const [ask, setAsk] = useState(false);
  const [amount, setAmount] = useState("1000");

  async function invite() {
    try {
      await run("invite", (k) => api.admin.raffleInvite(event.id, k), "Участников позвали — им пришло сообщение");
      onChanged?.();
    } catch {
      /* toast shown */
    }
  }

  async function spin() {
    setAsk(false);
    try {
      await run("spin", (k) => api.admin.raffleSpin(event.id, exclude, k));
      onChanged?.();
    } catch {
      /* toast shown */
    }
  }

  async function bonus() {
    try {
      const res = await run("bonus", (k) => api.admin.raffleBonus(event.id, Number(amount), k));
      if (res) toast.success(`Бонус ${rub(res.tx.amount ?? n)} начислен — попадёт в следующую выплату`);
      onChanged?.();
    } catch {
      /* toast shown */
    }
  }

  const n = Number(amount);
  return (
    <div className="space-y-3 border-t border-border pt-4">
      {r.state === "spinning" && (
        <Button className="h-12 w-full rounded-2xl font-semibold" disabled><LoaderCircle className="animate-spin" /> Колесо крутится…</Button>
      )}
      {r.can_invite && (
        <div className="space-y-1.5">
          <Button className="press h-12 w-full rounded-2xl bg-go font-semibold text-white hover:bg-go/90" disabled={!!busy}
                  onClick={() => { tapHaptic(); void invite(); }}>
            {busy === "invite" ? <LoaderCircle className="animate-spin" /> : <Megaphone />}
            {r.spins ? "Позвать ещё раз" : "Позвать на розыгрыш"}
          </Button>
          <p className="text-xs text-muted-foreground">
            {r.spins ? "Участники снова получат сообщение с кнопкой — пусть заходят посмотреть перекрутку."
              : "Участникам придёт сообщение «Розыгрыш прямо сейчас» с кнопкой. Пусть зайдут в приложение — потом крутите."}
          </p>
        </div>
      )}
      {r.can_spin && (
        <div className="space-y-2">
          {r.spins > 0 && (
            <label className="flex cursor-pointer items-center gap-2.5 text-sm">
              <input type="checkbox" className="size-4 accent-[var(--primary)]" checked={exclude} disabled={!!busy}
                     onChange={(e) => setExclude(e.target.checked)} />
              Не выбирать прежних победителей
            </label>
          )}
          <Button className="press h-12 w-full rounded-2xl text-[15px] font-semibold" disabled={!!busy}
                  onClick={() => {
                    tapHaptic();
                    if (r.spins > 0 && r.prize_paid) setAsk(true);
                    else void spin();
                  }}>
            {busy === "spin" ? <LoaderCircle className="animate-spin" /> : <Disc3 className="size-5" />}
            {r.spins ? "Крутить ещё раз" : "Крутить колесо"}
          </Button>
          <p className="text-xs text-muted-foreground">
            {r.raffle_at ? "Можно не ждать таймера — крутите, когда соберутся." : "У всех, у кого открыто событие, колесо закрутится одновременно."}
          </p>
        </div>
      )}
      {/* the bonus waits for the wheel to stop: while it turns the server keeps the winner a secret */}
      {r.state === "done" && r.winner && (
        r.prize_paid ? (
          <p className="flex items-center gap-2 rounded-2xl bg-go-soft px-4 py-3 text-sm font-medium text-go">
            <PartyPopper className="size-4 shrink-0" /> Бонус победителю начислен{r.prize_amount ? `: ${rub(r.prize_amount)}` : ""}
          </p>
        ) : (
          <div className="space-y-2 rounded-2xl bg-muted/50 p-3">
            <p className="text-sm font-medium">Бонус победителю — в журнал финансов и следующую выплату</p>
            <div className="flex gap-1.5">
              {[500, 1000, 2000, 5000].map((v) => (
                <button key={v} type="button" onClick={() => setAmount(String(v))}
                        className={cn(CHIP, n === v && "bg-primary text-primary-foreground ring-primary")}>{v.toLocaleString("ru-RU")}</button>
              ))}
            </div>
            <div className="flex gap-2">
              <input inputMode="numeric" aria-label="Сумма бонуса" placeholder="Сумма" value={amount}
                     onChange={(e) => setAmount(e.target.value.replace(/\D/g, "").slice(0, 9))}
                     className="h-12 min-w-0 flex-1 rounded-2xl border-0 bg-card px-4 text-[15px] font-semibold tabular outline-none focus:ring-2 focus:ring-ring/25" />
              <Button className="press h-12 shrink-0 rounded-2xl px-4 font-semibold" disabled={!!busy || !(n > 0)}
                      onClick={() => { tapHaptic(); void bonus(); }}>
                {busy === "bonus" ? <LoaderCircle className="animate-spin" /> : <PartyPopper className="size-4" />} Начислить
              </Button>
            </div>
            <p className="text-xs text-muted-foreground">Одному человеку — один бонус за событие.</p>
          </div>
        )
      )}

      <AlertDialog open={ask} onOpenChange={setAsk}>
        <AlertDialogContent className="rounded-3xl">
          <AlertDialogHeader>
            <AlertDialogTitle className="font-display">Крутить ещё раз?</AlertDialogTitle>
            <AlertDialogDescription>
              Прежнему победителю уже начислен бонус{r.prize_amount ? ` (${rub(r.prize_amount)})` : ""} — он останется у него.
              Колесо выберет другого{exclude ? ", из тех, кто ещё не выигрывал" : ""}.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter className="gap-2">
            <AlertDialogCancel className="rounded-xl">Отмена</AlertDialogCancel>
            <AlertDialogAction className="rounded-xl" onClick={() => void spin()}>Крутить</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
