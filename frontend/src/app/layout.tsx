import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "CMG AI Factory",
  description: "Plataforma de ingeniería asistida por IA de CMG Hidráulica",
};

export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="es">
      <body>{children}</body>
    </html>
  );
}
