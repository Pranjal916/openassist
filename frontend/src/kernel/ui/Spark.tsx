/* A sparkline: one series, no axis and no grid, the value printed beside it by the caller. Nothing animates (the motion budget here is empty), and
 * the line is `--brand`, as the prototype draws it: no colour beyond the state hues and neutral. Its own chunk: recharts is not on a page that has no series. */
import { Area, AreaChart, ResponsiveContainer, YAxis } from "recharts";

export default function Spark({ points, label }: { points: number[]; label: string }) {
  return (
    <div role="img" aria-label={label} className="h-14 w-full min-w-0">
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={points.map((v, i) => ({ i, v }))} margin={{ top: 4, right: 0, bottom: 0, left: 0 }}>
          <YAxis hide domain={["dataMin", "dataMax"]} />
          <Area type="monotone" dataKey="v" stroke="var(--brand)" strokeWidth={1.6} fill="var(--brand)" fillOpacity={0.12} dot={false}
            isAnimationActive={false} />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
}
