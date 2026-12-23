import type { ReactNode } from "react";

export function Logo({ size = 28 }: { size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 32 32"
      fill="none"
      aria-hidden
      className="logo-mark"
    >
      <rect x="2.5" y="2.5" width="27" height="27" rx="8" fill="url(#tela-grad)" />
      <rect x="2.5" y="2.5" width="27" height="27" rx="8" stroke="rgba(255,255,255,.16)" />
      <path d="M12.4 10.6v10.8l9-5.4-9-5.4Z" fill="#1A1206" />
      <defs>
        <linearGradient id="tela-grad" x1="5" y1="4" x2="28" y2="29" gradientUnits="userSpaceOnUse">
          <stop stopColor="#F7C377" />
          <stop offset="1" stopColor="#D99E45" />
        </linearGradient>
      </defs>
    </svg>
  );
}

export function BrandMark({ children }: { children?: ReactNode }) {
  return (
    <span className="brand-mark">
      <Logo size={26} />
      {children}
    </span>
  );
}
