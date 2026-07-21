import type { Metadata } from "next";
import { Inter, Poppins } from "next/font/google";
import "./globals.css";

// Tipografía con carácter para la identidad CMG: Poppins da personalidad a los
// títulos; Inter mantiene el texto legible y neutro. `next/font` las auto-aloja
// en el build (sin peticiones a terceros en tiempo de ejecución) y expone cada
// familia como una variable CSS que consume el sistema de diseño en globals.css.
const poppins = Poppins({
  subsets: ["latin"],
  weight: ["500", "600", "700"],
  variable: "--font-poppins",
  display: "swap",
});

const inter = Inter({
  subsets: ["latin"],
  variable: "--font-inter",
  display: "swap",
});

export const metadata: Metadata = {
  title: "CMG AI Factory",
  description: "Plataforma de ingeniería asistida por IA de CMG Hidráulica",
};

export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="es" className={`${poppins.variable} ${inter.variable}`}>
      <body>{children}</body>
    </html>
  );
}
