"use client";

import { Ban, Clock3, LoaderCircle, Lock, RefreshCw, Send, TriangleAlert, UserPlus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { webApp } from "@/lib/telegram";
import { Wordmark } from "./wordmark";

type Kind = "outside" | "unregistered" | "invited" | "stale" | "pending" | "rejected" | "declined" | "blocked" | "error" | "expired";

const COPY: Record<Kind, { icon: typeof Clock3; title: string; text: string }> = {
  outside: {
    icon: Send,
    title: "Откройте из Telegram",
    text: "Приложение работает внутри Telegram. Откройте чат с ботом и нажмите кнопку «Приложение» слева от поля ввода.",
  },
  // ТЗ 27.10 §5: a stranger without an invitation — nothing to do here, no instructions
  unregistered: { icon: Lock, title: "Нет доступа", text: "" },
  invited: {
    icon: UserPlus,
    title: "Вас пригласили",
    text: "Заявка отправляется в чате с ботом: укажите фамилию и имя, администратор её рассмотрит.",
  },
  stale: {
    icon: Lock,
    title: "Ссылка неактуальна",
    text: "Эта ссылка больше неактуальна. Пожалуйста, обратитесь к человеку, который вас пригласил, чтобы получить новую ссылку для регистрации.",
  },
  pending: {
    icon: Clock3,
    title: "Заявка на рассмотрении",
    text: "Как только администратор примет решение, бот пришлёт сообщение.",
  },
  rejected: { icon: Lock, title: "Доступ закрыт", text: "Администратор отклонил заявку." },
  // 18.12 (ТЗ онбординга §8): the candidate pressed «Отказаться» — the account is not blocked, the way back is open
  declined: {
    icon: Lock,
    title: "Вы отказались от обучения",
    text: "Анкета закрыта по вашему решению, аккаунт не заблокирован. Если передумаете — напишите пригласившему вас человека: он попросит руководителя вернуть вас в кандидаты.",
  },
  blocked: {
    icon: Ban,
    title: "⛔ Доступ заблокирован",
    text: "Обратитесь к администратору.",
  },
  error: { icon: TriangleAlert, title: "Не удалось загрузить", text: "" },
  // 09.12: Telegram signs the app for a day; one left open longer has to be reopened
  expired: {
    icon: RefreshCw,
    title: "Обновите приложение",
    text: "Приложение открыто слишком давно, и его подпись устарела. Нажмите «Обновить». Если не помогло — закройте приложение и откройте снова из чата с ботом.",
  },
};

export function AccessScreen({
  kind,
  message,
  botUsername,
  onRetry,
}: {
  kind: Kind;
  message?: string;
  botUsername?: string | null;
  onRetry?: () => void;
}) {
  const { icon: Icon, title, text } = COPY[kind];
  return (
    <div className="pt-safe flex min-h-dvh flex-col items-center justify-center px-8 pb-12 text-center">
      <Wordmark className="text-lg" />
      <div className="mt-10 grid size-16 place-items-center rounded-3xl bg-card shadow-lift">
        <Icon className="size-7" strokeWidth={1.8} />
      </div>
      <h1 className="mt-6 font-display text-2xl font-semibold">{title}</h1>
      <p className="mt-3 max-w-xs text-[15px] leading-relaxed text-muted-foreground">{message ?? text}</p>
      {kind === "invited" && botUsername && (
        <Button
          className="mt-8 h-12 w-full max-w-xs rounded-2xl text-base"
          onClick={() => webApp()?.openTelegramLink(`https://t.me/${botUsername}`)}
        >
          Открыть бота
        </Button>
      )}
      {kind === "error" && onRetry && (
        <Button className="mt-8 h-12 w-full max-w-xs rounded-2xl text-base" variant="secondary" onClick={onRetry}>
          Повторить
        </Button>
      )}
      {kind === "expired" && (
        <div className="mt-8 flex w-full max-w-xs flex-col gap-2">
          <Button className="h-12 rounded-2xl text-base" onClick={() => window.location.reload()}>Обновить</Button>
          <Button className="h-12 rounded-2xl text-base" variant="secondary" onClick={() => webApp()?.close?.()}>
            Закрыть приложение
          </Button>
        </div>
      )}
    </div>
  );
}

export function LoadingScreen() {
  return (
    <div className="flex min-h-dvh flex-col items-center justify-center gap-4">
      <Wordmark className="text-2xl" />
      <LoaderCircle className="size-5 animate-spin text-muted-foreground" />
    </div>
  );
}
