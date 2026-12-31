"use client";

import * as React from "react";
import {
  Bar,
  BarChart,
  Cell,
  LabelList,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

export type ChartKind = "bar" | "pie" | "donut";
export type ChartDepth = "2d" | "3d";

export interface ChartSlice {
  name: string;
  value: number;
  color: string;
}

const tooltipStyle = {
  background: "var(--karya-bg-canvas)",
  border: "1px solid var(--karya-border-strong)",
  borderRadius: 8,
  color: "var(--karya-text-primary)",
  fontSize: 12,
};

export function DistributionChart({
  slices,
  kind,
  depth,
}: {
  slices: ChartSlice[];
  kind: ChartKind;
  depth: ChartDepth;
}) {
  const pieData = slices.filter((slice) => slice.value > 0);
  const total = slices.reduce((sum, slice) => sum + slice.value, 0);

  if (total === 0) {
    return (
      <p className="py-8 text-center text-[16px] leading-6 text-[var(--karya-text-secondary)]">
        No attendance days to chart for this month.
      </p>
    );
  }

  const tilt =
    depth === "3d"
      ? {
          transform: "perspective(800px) rotateX(52deg)",
          transformOrigin: "center 70%",
        }
      : undefined;

  return (
    <div className="space-y-4">
      <div className="h-64 w-full" style={tilt}>
        <ResponsiveContainer width="100%" height="100%">
          {kind === "bar" ? (
            <BarChart
              data={slices}
              margin={{ top: 24, right: 8, left: 0, bottom: 8 }}
            >
              <XAxis
                dataKey="name"
                interval={0}
                angle={-30}
                textAnchor="end"
                height={56}
                tick={{ fill: "var(--karya-text-secondary)", fontSize: 12 }}
                axisLine={{ stroke: "var(--karya-border-default)" }}
                tickLine={false}
              />
              <YAxis
                allowDecimals
                tick={{ fill: "var(--karya-text-secondary)", fontSize: 12 }}
                axisLine={false}
                tickLine={false}
              />
              <Tooltip contentStyle={tooltipStyle} />
              <Bar
                dataKey="value"
                radius={depth === "3d" ? [4, 4, 0, 0] : [8, 8, 0, 0]}
              >
                {slices.map((slice) => (
                  <Cell key={slice.name} fill={slice.color} />
                ))}
                <LabelList
                  dataKey="value"
                  position="top"
                  fill="var(--karya-text-primary)"
                  fontSize={12}
                />
              </Bar>
            </BarChart>
          ) : (
            <PieChart>
              <Tooltip contentStyle={tooltipStyle} />
              <Pie
                data={pieData}
                dataKey="value"
                nameKey="name"
                innerRadius={kind === "donut" ? 56 : 0}
                outerRadius={88}
                paddingAngle={2}
                stroke="var(--karya-bg-canvas)"
                strokeWidth={2}
              >
                {pieData.map((slice) => (
                  <Cell key={slice.name} fill={slice.color} />
                ))}
              </Pie>
            </PieChart>
          )}
        </ResponsiveContainer>
      </div>
      <ul className="flex flex-wrap gap-3">
        {slices.map((slice) => (
          <li
            key={slice.name}
            className="flex items-center gap-2 text-[16px] leading-6 text-[var(--karya-text-secondary)]"
          >
            <span
              className="h-3 w-3 rounded-full"
              style={{ background: slice.color }}
              aria-hidden="true"
            />
            <span>
              {slice.name}{" "}
              <span className="tabular-nums text-[var(--karya-text-primary)]">
                {slice.value}
              </span>
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
