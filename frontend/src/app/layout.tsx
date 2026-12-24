import type { Metadata, Viewport } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Выход",
  description: "График выходов команды",
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  maximumScale: 1,
  userScalable: false,
  viewportFit: "cover",
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#f2f3f7" },
    { media: "(prefers-color-scheme: dark)", color: "#0d1024" },
  ],
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="ru" suppressHydrationWarning>
      <head>
        {/* Telegram Mini App SDK: provides window.Telegram.WebApp (initData, theme, haptics, fullscreen).
            Синхронно: стаб стенда и initData должны быть готовы до старта приложения (defer ломает порядок
            со стабом стенда — отложено до отдельной аккуратной правки). */}
        {/* eslint-disable-next-line @next/next/no-sync-scripts */}
        <script src="https://telegram.org/js/telegram-web-app.js?59" />
        {/* 19.12 (ТЗ улучшения §5): эмблемы LADDER больше не preload-ятся все пять на каждой загрузке (~406 КБ).
            Они в WebP (~20 КБ) и кэшируются (max-age=300); нужная грузится при отрисовке, остальные — когда
            открыта «Карьера». Шапка рисует свою эмблему сразу, без лишнего eagerly-трафика. */}
      </head>
      <body>{children}</body>
    </html>
  );
}
