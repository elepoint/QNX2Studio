import React from "react";
import { formatValue } from "./studioUtils.js";

// Keep the equipment and its labels in view, with room above each text anchor.
function equipmentView(drawing) {
  const { min_x, min_y, max_x, max_y } = drawing.bounds;
  let bottom = Infinity;
  let top = -Infinity;
  for (const entity of drawing.entities) {
    if (entity.layer === "WALLS") continue;
    for (const [, y] of entity.points) {
      bottom = Math.min(bottom, y);
      top = Math.max(top, y);
    }
  }
  if (!Number.isFinite(top)) {
    bottom = min_y;
    top = max_y;
  }
  for (const { y } of drawing.labels) {
    bottom = Math.min(bottom, y);
    top = Math.max(top, y);
  }
  return [min_x, -top - 24, max_x - min_x, top - bottom + 36].join(" ");
}

function SignalReading({ binding, signal, unit, limit }) {
  if (!binding?.found) {
    return <div className="reading missing">{binding?.label} · no drawing label</div>;
  }
  const shown = formatValue(signal);
  return (
    <div className="reading">
      <span>{binding.label}</span>
      <strong>{shown}{shown !== "\u2014" && <small> {unit}</small>}</strong>
      <div className="scale" aria-hidden="true">
        {signal?.state === "VALID" && <i style={{ width: `${Math.max(0, Math.min(100, signal.value / limit * 100))}%` }} />}
      </div>
    </div>
  );
}

export default function DrawingCanvas({ drawing, observation, selected, onSelect }) {
  if (!drawing) return <div className="canvas-empty">Loading drawing</div>;
  const byLabel = Object.fromEntries(drawing.binding.map((b) => [b.label, b]));
  const signals = observation?.signals;
  const conv = byLabel.Conv1;

  return (
    <div className="canvas">
      <SignalReading binding={byLabel.QueueDepth} signal={signals?.queue_depth} unit="items" limit={20} />
      <svg className="drawing" viewBox={equipmentView(drawing)} role="group" aria-label="Conv1 lab drawing">
        <defs>
          <linearGradient id="roller" x1="0" y1="0" x2="0" y2="1">
            <stop stopColor="#9fbddc" /><stop offset=".65" stopColor="#f6fbff" /><stop offset="1" stopColor="#c2d4e7" />
          </linearGradient>
          <linearGradient id="bin" x1="0" y1="0" x2="0" y2="1">
            <stop stopColor="#0c59bb" /><stop offset="1" stopColor="#58b5f4" />
          </linearGradient>
        </defs>
        <g transform="scale(1,-1)">
          {drawing.entities.map((entity, index) => {
            const points = entity.points.map((p) => p.join(",")).join(" ");
            const Shape = entity.closed ? "polygon" : "polyline";
            return <Shape key={index} className={`cad ${entity.layer} ${entity.kind}`} points={points} />;
          })}
        </g>
        {drawing.labels.map(({ cad_label, x, y }, index) => {
          // The two bound names appear at full size beside the drawing.
          if (cad_label === "QueueDepth" || cad_label === "TargetSpeedPct") return null;
          return <text key={index} className="cad-label" x={x} y={-y}>{cad_label}</text>;
        })}
        {conv?.found && (
          <g className={`conv-hit${selected ? " selected" : ""}`} tabIndex={0} role="button"
            aria-label="Select Conv1" onClick={onSelect}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                onSelect();
              }
            }}>
            <rect x={160} y={-270} width={480} height={100} rx={8} />
          </g>
        )}
      </svg>
      <SignalReading binding={byLabel.TargetSpeedPct} signal={signals?.target_speed_pct} unit="%" limit={100} />
    </div>
  );
}
