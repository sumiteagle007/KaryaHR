import type { Config } from "tailwindcss";

const config: Config = {
  content: ["./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      fontFamily: {
        sans: ["var(--font-inter)", "-apple-system", "BlinkMacSystemFont", "Segoe UI", "sans-serif"],
        mono: ["var(--font-mono)", "ui-monospace", "SFMono-Regular", "monospace"],
      },
      fontSize: {
        xs: ["12px", { lineHeight: "16px", letterSpacing: "0.02em", fontWeight: "500" }],
        sm: ["16px", { lineHeight: "24px" }],
        base: ["16px", { lineHeight: "24px" }],
        lg: ["20px", { lineHeight: "28px", letterSpacing: "-0.01em", fontWeight: "600" }],
        xl: ["20px", { lineHeight: "28px", letterSpacing: "-0.01em", fontWeight: "600" }],
        "2xl": ["32px", { lineHeight: "40px", letterSpacing: "-0.02em", fontWeight: "600" }],
        "3xl": ["32px", { lineHeight: "40px", letterSpacing: "-0.02em", fontWeight: "600" }],
        "4xl": ["32px", { lineHeight: "40px", letterSpacing: "-0.02em", fontWeight: "700" }],
        "5xl": ["32px", { lineHeight: "40px", letterSpacing: "-0.02em", fontWeight: "700" }],
      },
      colors: {
        canvas: "var(--karya-bg-canvas)",
        surface: "var(--karya-bg-surface)",
        subtle: "var(--karya-bg-subtle)",
        border: {
          DEFAULT: "var(--karya-border-default)",
          strong: "var(--karya-border-strong)",
        },
        text: {
          primary: "var(--karya-text-primary)",
          secondary: "var(--karya-text-secondary)",
          muted: "var(--karya-text-muted)",
        },
        brand: {
          DEFAULT: "var(--karya-brand)",
          hover: "var(--karya-brand-hover)",
          soft: "var(--karya-brand-soft)",
        },
        accent: "var(--karya-accent)",
      },
      boxShadow: {
        xs: "inset 0 1px 0 rgba(255, 255, 255, 0.12)",
        md: "0 16px 40px -12px rgba(0, 0, 0, 0.45)",
        lg: "0 16px 40px -12px rgba(0, 0, 0, 0.45)",
      },
      transitionTimingFunction: {
        karya: "cubic-bezier(0.2, 0.8, 0.2, 1)",
      },
      transitionDuration: {
        karya: "180ms",
      },
    },
  },
  plugins: [],
};

export default config;
