"use client";

import * as React from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Background,
  Controls,
  ReactFlow,
  type Edge,
  type Node,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { CaretDown, CaretRight, MagnifyingGlass } from "@phosphor-icons/react";
import { apiFetch } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { AppShell } from "@/components/layout/app-shell";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { LoadingSkeleton } from "@/components/ui/loading-skeleton";
import { PageHeader, PageShell } from "@/components/ui/page-header";

interface OrgNode {
  id: string;
  emp_code: string;
  name: string;
  designation: string;
  department: string;
  manager_inactive: boolean;
  children: OrgNode[];
}

function nodeMatches(node: OrgNode, query: string): boolean {
  if (!query) return false;
  const haystack =
    `${node.name} ${node.emp_code} ${node.designation} ${node.department}`.toLowerCase();
  return haystack.includes(query);
}

function subtreeMatches(node: OrgNode, query: string): boolean {
  return (
    nodeMatches(node, query) ||
    node.children.some((child) => subtreeMatches(child, query))
  );
}

function subtreeWidth(
  node: OrgNode,
  collapsed: Set<string>,
  query: string,
): number {
  if (query && !subtreeMatches(node, query)) return 0;
  if (collapsed.has(node.id) || node.children.length === 0) return 1;
  const width = node.children.reduce(
    (sum, child) => sum + subtreeWidth(child, collapsed, query),
    0,
  );
  return Math.max(1, width);
}

function flatten(
  nodes: OrgNode[],
  collapsed: Set<string>,
  query: string,
  depth = 0,
  parentId: string | null = null,
  xOffset = { value: 0 },
): { nodes: Node[]; edges: Edge[] } {
  const flowNodes: Node[] = [];
  const edges: Edge[] = [];
  for (const node of nodes) {
    if (query && !subtreeMatches(node, query)) continue;
    const width = subtreeWidth(node, collapsed, query);
    const x = (xOffset.value + width / 2 - 0.5) * 250;
    const y = depth * 170;
    const childStart = xOffset.value;
    xOffset.value += width;
    const highlighted = nodeMatches(node, query);
    flowNodes.push({
      id: node.id,
      position: { x, y },
      data: {
        label: (
          <div className="min-w-[200px] text-left">
            <p className="text-[16px] leading-6 font-semibold text-[var(--karya-text-primary)]">
              {node.name}
            </p>
            <p className="font-mono karya-caption text-[var(--karya-text-muted)]">
              {node.emp_code}
            </p>
            <p className="karya-caption text-[var(--karya-text-secondary)]">
              {node.designation} · {node.department}
            </p>
            <p className="mt-1 karya-caption text-[var(--karya-text-muted)]">
              {node.children.length} direct report
              {node.children.length === 1 ? "" : "s"}
            </p>
          </div>
        ),
      },
      style: {
        border: highlighted
          ? "1px solid var(--karya-brand)"
          : "1px solid var(--karya-border-default)",
        borderRadius: 12,
        background: highlighted
          ? "var(--karya-brand-soft)"
          : "var(--karya-bg-surface)",
        padding: 10,
        width: 240,
      },
    });
    if (parentId) {
      edges.push({
        id: `${parentId}-${node.id}`,
        source: parentId,
        target: node.id,
        style: { stroke: "var(--karya-border-strong)" },
      });
    }
    if (!collapsed.has(node.id)) {
      const child = flatten(
        node.children,
        collapsed,
        query,
        depth + 1,
        node.id,
        { value: childStart },
      );
      flowNodes.push(...child.nodes);
      edges.push(...child.edges);
    }
  }
  return { nodes: flowNodes, edges };
}

function OrgTreeNode({
  node,
  query,
  expanded,
  onToggle,
}: {
  node: OrgNode;
  query: string;
  expanded: Set<string>;
  onToggle: (id: string) => void;
}) {
  const hasChildren = node.children.length > 0;
  const isOpen =
    expanded.has(node.id) || (query.length > 0 && subtreeMatches(node, query));
  const highlighted = nodeMatches(node, query);

  return (
    <li className="border-l border-[var(--karya-border-default)] pl-2">
      <div
        className={`my-1 flex items-start gap-2 rounded-lg px-2 py-2 ${
          highlighted ? "bg-[var(--karya-brand-soft)]" : ""
        }`}
      >
        {hasChildren ? (
          <button
            type="button"
            aria-label={
              isOpen ? `Collapse ${node.name}` : `Expand ${node.name}`
            }
            onClick={() => onToggle(node.id)}
            className="mt-1 inline-flex h-12 w-12 shrink-0 items-center justify-center rounded-lg border-0 bg-transparent p-0 text-[var(--karya-text-muted)] hover:bg-[var(--karya-bg-subtle)] md:h-8 md:w-8"
          >
            {isOpen ? <CaretDown size={16} /> : <CaretRight size={16} />}
          </button>
        ) : (
          <span className="inline-block h-12 w-12 shrink-0 md:h-8 md:w-8" />
        )}
        <div className="min-w-0">
          <p className="text-[16px] leading-6 font-medium">
            {node.name}{" "}
            <span className="font-mono karya-caption text-[var(--karya-text-muted)]">
              {node.emp_code}
            </span>
          </p>
          <p className="karya-caption text-[var(--karya-text-secondary)]">
            {node.designation} · {node.department}
          </p>
          {node.manager_inactive && (
            <p className="karya-caption text-[var(--karya-warning-fg)]">
              Reporting manager is inactive. Reassign this employee.
            </p>
          )}
        </div>
      </div>
      {hasChildren && isOpen && (
        <ul>
          {node.children.map((child) => (
            <OrgTreeNode
              key={child.id}
              node={child}
              query={query}
              expanded={expanded}
              onToggle={onToggle}
            />
          ))}
        </ul>
      )}
    </li>
  );
}

export default function OrgChartPage() {
  const { token, me } = useAuth();
  const [query, setQuery] = React.useState("");
  const [expanded, setExpanded] = React.useState<Set<string>>(new Set());
  const [collapsed, setCollapsed] = React.useState<Set<string>>(new Set());

  const chartQ = useQuery({
    queryKey: ["employees", "org-chart", me?.tenant_id],
    enabled: Boolean(token),
    queryFn: () => apiFetch<OrgNode[]>("/employees/org-chart", { token }),
  });

  const initialized = React.useRef(false);
  React.useEffect(() => {
    if (!chartQ.data || initialized.current) return;
    initialized.current = true;
    setExpanded(new Set(chartQ.data.map((node) => node.id)));
  }, [chartQ.data]);

  const normalized = query.trim().toLowerCase();
  const graph = React.useMemo(
    () => flatten(chartQ.data ?? [], collapsed, normalized),
    [chartQ.data, collapsed, normalized],
  );

  const collectIds = () => {
    const ids = new Set<string>();
    const walk = (nodes: OrgNode[]) => {
      for (const node of nodes) {
        ids.add(node.id);
        walk(node.children);
      }
    };
    walk(chartQ.data ?? []);
    return ids;
  };

  return (
    <AppShell>
      <PageShell>
        <PageHeader
          title="Org Chart"
          description="Reporting lines for this workspace. Search to highlight a person."
        />
        <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap">
          <div className="relative w-full sm:min-w-[220px] sm:max-w-md sm:flex-1">
            <MagnifyingGlass
              className="pointer-events-none absolute left-3 top-3 text-[var(--karya-text-muted)]"
              size={16}
            />
            <input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Search people"
              aria-label="Search org chart"
              className="h-10 w-full karya-glass-1 rounded-[var(--karya-radius-sm)] pl-9 pr-3 text-[16px] leading-6"
            />
          </div>
          <Button
            variant="outline"
            onClick={() => {
              setExpanded(collectIds());
              setCollapsed(new Set());
            }}
          >
            Expand all
          </Button>
          <Button
            variant="outline"
            onClick={() => {
              setExpanded(new Set());
              setCollapsed(collectIds());
            }}
          >
            Collapse all
          </Button>
        </div>

        {chartQ.isLoading ? (
          <LoadingSkeleton rows={3} />
        ) : (chartQ.data ?? []).length === 0 ? (
          <EmptyState
            title="No hierarchy yet"
            description="Add employees and reporting managers to build the org chart."
          />
        ) : (
          <>
            <Card className="hidden h-[640px] overflow-hidden p-0 md:block">
              <ReactFlow
                nodes={graph.nodes}
                edges={graph.edges}
                fitView
                fitViewOptions={{ padding: 0.18, maxZoom: 1 }}
                minZoom={0.35}
                nodesDraggable={false}
                nodesConnectable={false}
                onNodeClick={(_, node) => {
                  setCollapsed((current) => {
                    const next = new Set(current);
                    if (next.has(node.id)) next.delete(node.id);
                    else next.add(node.id);
                    return next;
                  });
                }}
                proOptions={{ hideAttribution: false }}
              >
                <Background color="var(--karya-border-default)" />
                <Controls showInteractive={false} />
              </ReactFlow>
            </Card>
            <Card className="p-3 md:hidden">
              <ul className="space-y-1">
                {(chartQ.data ?? []).map((node) => (
                  <OrgTreeNode
                    key={node.id}
                    node={node}
                    query={normalized}
                    expanded={expanded}
                    onToggle={(id) => {
                      setExpanded((current) => {
                        const next = new Set(current);
                        if (next.has(id)) next.delete(id);
                        else next.add(id);
                        return next;
                      });
                    }}
                  />
                ))}
              </ul>
            </Card>
          </>
        )}
      </PageShell>
    </AppShell>
  );
}
