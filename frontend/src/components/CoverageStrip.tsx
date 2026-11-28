import type { Clip, TimelineSection } from "../api";
import { timecode } from "../lib";

/** The whole video as one bar: every analysed section shaded by visual interest, with the chosen clips marked. */
export default function CoverageStrip({ duration, timeline, clips }: { duration: number; timeline: TimelineSection[]; clips: Clip[] }) {
  if (!duration) return null;
  const pct = (t: number) => `${Math.max(0, Math.min(100, (t / duration) * 100))}%`;
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => f * duration);

  return (
    <div className="coverage">
      <div className="coverage-head">
        <h3>Where the clips come from</h3>
        <span>
          {timeline.length} sections analysed across the full {timecode(duration)} · brighter = more visual interest
        </span>
      </div>
      <div className="coverage-bar">
        {timeline.map((s, i) => (
          <i
            key={i}
            className="coverage-section"
            style={{ left: pct(s.start), width: `calc(${pct(s.end - s.start)} + 0.5px)`, opacity: 0.12 + ((s.interest ?? 0) / 10) * 0.6 }}
          />
        ))}
        {clips.map((c, i) => (
          <a
            key={c.id}
            href={`#clip-${c.id}`}
            className="coverage-clip"
            style={{ left: pct(c.start), width: `max(${pct(c.end - c.start)}, 14px)` }}
            title={`Clip ${i + 1}: ${c.title} (${timecode(c.start)} to ${timecode(c.end)})`}
            onClick={(e) => {
              e.preventDefault();
              document.getElementById(`clip-${c.id}`)?.scrollIntoView({ behavior: "smooth", block: "start" });
            }}
          >
            {i + 1}
          </a>
        ))}
      </div>
      <div className="coverage-ticks mono">
        {ticks.map((t) => (
          <span key={t}>{timecode(t)}</span>
        ))}
      </div>
    </div>
  );
}
