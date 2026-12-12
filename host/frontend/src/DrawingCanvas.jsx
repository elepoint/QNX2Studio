import React from "react";
import { formatValue } from "./studioUtils.js";

const LAYER_STYLE = {
  WALLS: { stroke: "#6b7a90", width: 1.4 },
  EQUIPMENT: { stroke: "#2b8aa8", width: 1.6 },
  SIGNALS: { stroke: "#2f9e6b", width: 1.8, dash: "6 4" },
};

/**
 * CAD drawing with one clickable Conv1 overlay. The two numbers drawn next to the
 * signal labels come from the same observation payload as the inspector panel.
 */
export default function DrawingCanvas({ drawing, observation, selected, onSelect }) {
  if (!drawing) return <div className="canvas-empty">Loading drawing</div>;
  const { min_x, min_y, max_x, max_y } = drawing.bounds;
  const pad = 20;
  const box = [min_x - pad, -(max_y + pad), max_x - min_x + 2 * pad, max_y - min_y + 2 * pad];
  const byLabel = Object.fromEntries(drawing.binding.map((b) => [b.label, b]));
  const conv = byLabel.Conv1;
  const signals = observation?.signals;
  const readings = [
    { key: "QueueDepth", unit: "items", signal: signals?.queue_depth },
    { key: "TargetSpeedPct", unit: "%", signal: signals?.target_speed_pct },
  ];

  return (
    <svg className="canvas" viewBox={box.join(" ")} role="img" aria-label="Conv1 lab drawing">
      <g transform="scale(1,-1)">
        {drawing.entities.map((entity, index) => {
          const style = LAYER_STYLE[entity.layer] ?? LAYER_STYLE.WALLS;
          const points = entity.points.map((p) => p.join(",")).join(" ");
          const Shape = entity.closed ? "polygon" : "polyline";
          return (
            <Shape key={index} points={points} fill="none" stroke={style.stroke}
              strokeWidth={style.width} strokeDasharray={style.dash} />
          );
        })}
      </g>
      {drawing.labels.map((label, index) => (
        <text key={index} x={label.x} y={-label.y} className="cad-label">{label.cad_label}</text>
      ))}
      {conv?.found && (
        <g className={`conv-hit${selected ? " selected" : ""}`} tabIndex={0} role="button"
          aria-label="Select Conv1" onClick={onSelect}
          onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && onSelect()}>
          <rect x={160} y={-270} width={480} height={100} rx={6} />
        </g>
      )}
      {readings.map(({ key, unit, signal }) => {
        const anchor = byLabel[key];
        if (!anchor?.found) {
          return anchor ? <text key={key} x={20} y={-20} className="reading missing">{key}: no drawing label</text> : null;
        }
        const shown = formatValue(signal);
        return (
          <text key={key} x={anchor.x} y={-(anchor.y + 150)} className="reading">
            {shown}{shown === "\u2014" ? "" : ` ${unit}`}
          </text>
        );
      })}
    </svg>
  );
}
