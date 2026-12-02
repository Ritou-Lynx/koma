import type { ReactNode } from "react";

/**
 * Koma Logo —— 三个手绘风圆角语块（描边 / 实心 / 描边），支持白昼 (light) 与暗房 (dark) 双色自适应。
 */
export interface KomaLogoProps {
  size?: number;
  /** 描边粗细倍率；16–22px 小尺寸时建议 1.3–1.45，保证线条清晰 */
  weight?: number;
  /** light = 浅色底深墨线条 + 草木青柠；dark = 深色底暖白线条 + 荧光青柠 */
  variant?: "light" | "dark";
}

const COLORS = {
  light: { ink: "oklch(0.2 0.012 120)", accent: "oklch(0.6 0.165 128)" },
  dark: { ink: "oklch(0.95 0.006 110)", accent: "oklch(0.88 0.17 118)" },
} as const;

function Svg({ size, children }: { size: number; children: ReactNode }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 48 48"
      fill="none"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      style={{ flexShrink: 0, overflow: "visible" }}
    >
      {children}
    </svg>
  );
}

const n = (v: number) => v.toFixed(2);

/** 边缘微微弯曲的圆角方块，模拟钢笔手绘稿纸格与语块感 */
function wobbleSquare(x: number, y: number, s: number, j: number[]): string {
  const r = s * 0.28;
  const [a, b, c, d] = j;
  return [
    `M${n(x + r)} ${n(y + a * 0.4)}`,
    `C${n(x + s * 0.4)} ${n(y - a * 0.5)} ${n(x + s * 0.65)} ${n(y + b * 0.4)} ${n(x + s - r)} ${n(y + b * 0.2)}`,
    `Q${n(x + s + b * 0.3)} ${n(y)} ${n(x + s + b * 0.2)} ${n(y + r)}`,
    `C${n(x + s + c * 0.5)} ${n(y + s * 0.4)} ${n(x + s - c * 0.3)} ${n(y + s * 0.66)} ${n(x + s - c * 0.1)} ${n(y + s - r)}`,
    `Q${n(x + s)} ${n(y + s + c * 0.3)} ${n(x + s - r)} ${n(y + s + c * 0.2)}`,
    `C${n(x + s * 0.62)} ${n(y + s + d * 0.5)} ${n(x + s * 0.36)} ${n(y + s - d * 0.3)} ${n(x + r)} ${n(y + s - d * 0.1)}`,
    `Q${n(x - d * 0.3)} ${n(y + s)} ${n(x - d * 0.2)} ${n(y + s - r)}`,
    `C${n(x - a * 0.5)} ${n(y + s * 0.62)} ${n(x + a * 0.3)} ${n(y + s * 0.36)} ${n(x)} ${n(y + r)}`,
    `Q${n(x)} ${n(y + a * 0.4)} ${n(x + r)} ${n(y + a * 0.4)}Z`,
  ].join("");
}

export function KomaLogo({
  size = 20,
  weight = 1.35,
  variant = "light",
}: KomaLogoProps) {
  const w = 2.2 * weight;
  const { ink, accent } = COLORS[variant];
  return (
    <Svg size={size}>
      {/* 左：手绘描边语块 */}
      <path
        fill="none"
        stroke={ink}
        strokeWidth={w}
        d={wobbleSquare(3.6, 18.4, 11.2, [0.8, -0.5, 0.6, -0.7])}
      />
      {/* 中：实心强调色语块 */}
      <path
        fill={accent}
        stroke={accent}
        strokeWidth={w}
        d={wobbleSquare(18.4, 18.2, 11.2, [-0.6, 0.7, -0.5, 0.8])}
      />
      {/* 右：手绘描边语块 */}
      <path
        fill="none"
        stroke={ink}
        strokeWidth={w}
        d={wobbleSquare(33.2, 18.5, 11.2, [0.5, 0.8, -0.7, 0.4])}
      />
    </Svg>
  );
}

export default KomaLogo;
