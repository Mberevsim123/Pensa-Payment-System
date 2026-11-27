/**
 * Oniko-style adire resist pattern: rows of tied concentric circles, the motif
 * left when cloth is bound with raffia before the indigo bath. Drawn in SVG so
 * it stays crisp on every screen density. Used once — on the balance panel.
 */
import React from 'react';
import Svg, { Circle, G } from 'react-native-svg';

export function AdirePattern({ width, height, opacity = 0.16 }: { width: number; height: number; opacity?: number }) {
  const step = 46;
  const cols = Math.ceil(width / step) + 1;
  const rows = Math.ceil(height / step) + 1;
  const dots: React.ReactNode[] = [];
  for (let r = 0; r < rows; r++) {
    for (let c = 0; c < cols; c++) {
      const cx = c * step + (r % 2 ? step / 2 : 0);
      const cy = r * step;
      dots.push(
        <G key={`${r}-${c}`}>
          <Circle cx={cx} cy={cy} r={16} stroke="#FFFFFF" strokeWidth={1.4} fill="none" />
          <Circle cx={cx} cy={cy} r={9} stroke="#FFFFFF" strokeWidth={1.4} fill="none" strokeDasharray="2 3" />
          <Circle cx={cx} cy={cy} r={2.6} fill="#FFFFFF" />
        </G>,
      );
    }
  }
  return (
    <Svg width={width} height={height} style={{ position: 'absolute', top: 0, left: 0, opacity }} pointerEvents="none">
      {dots}
    </Svg>
  );
}
