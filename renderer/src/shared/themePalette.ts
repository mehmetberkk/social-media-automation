import type { ThemeVariant } from "./layoutOverrides";

export interface ThemePalette {
  variant: ThemeVariant;
  background: string;
  titleColor: string;
  bodyColor: string;
  accentColor: string;
  logoTone: "light" | "dark";
}

const THEME_PALETTES: Record<ThemeVariant, ThemePalette> = {
  navy: {
    variant: "navy",
    background: "#071A52",
    titleColor: "#FFFFFF",
    bodyColor: "#E2E8F0",
    accentColor: "#D91E2A",
    logoTone: "light",
  },
  yellow: {
    variant: "yellow",
    background: "#FFD400",
    titleColor: "#071A52",
    bodyColor: "#071A52",
    accentColor: "#D91E2A",
    logoTone: "dark",
  },
  light: {
    variant: "light",
    background: "#F6F8FC",
    titleColor: "#071A52",
    bodyColor: "#1E293B",
    accentColor: "#D91E2A",
    logoTone: "dark",
  },
};

export function getThemePalette(variant: ThemeVariant): ThemePalette {
  return THEME_PALETTES[variant] ?? THEME_PALETTES.navy;
}
