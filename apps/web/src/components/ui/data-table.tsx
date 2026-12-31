"use client";

import * as React from "react";
import {
  columnFilteringFeature,
  columnVisibilityFeature,
  createFilteredRowModel,
  createSortedRowModel,
  globalFilteringFeature,
  rowSortingFeature,
  tableFeatures,
  useTable,
  type RowData,
} from "@tanstack/react-table";
import { ArrowDown, ArrowUp, Columns3, Search } from "lucide-react";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { Skeleton } from "@/components/ui/skeleton";

export interface DataColumn<T> {
  key: string;
  header: string;
  align?: "left" | "right";
  sortable?: boolean;
  defaultWidth?: number;
  render: (row: T) => React.ReactNode;
  sortValue?: (row: T) => string | number;
  searchValue?: (row: T) => string;
}

const features = tableFeatures({
  columnFilteringFeature,
  columnVisibilityFeature,
  rowSortingFeature,
  globalFilteringFeature,
  sortedRowModel: createSortedRowModel(),
  filteredRowModel: createFilteredRowModel(),
});

function rowSearchText<T>(col: DataColumn<T>, row: T): string {
  if (col.searchValue) return col.searchValue(row);
  if (col.sortValue) return String(col.sortValue(row));
  try {
    return JSON.stringify(row);
  } catch {
    return "";
  }
}

export function DataTable<T>({
  columns,
  rows,
  rowKey,
  isLoading,
  emptyTitle,
  emptyDescription,
  emptyAction,
  onRowClick,
  page = 1,
  pageSize = 25,
  total,
  onPageChange,
  searchPlaceholder = "Search records",
}: {
  columns: DataColumn<T>[];
  rows: T[];
  rowKey: (row: T) => string;
  isLoading?: boolean;
  emptyTitle: string;
  emptyDescription: string;
  emptyAction?: React.ReactNode;
  onRowClick?: (row: T) => void;
  page?: number;
  pageSize?: number;
  total?: number;
  onPageChange?: (nextPage: number) => void;
  searchPlaceholder?: string;
}) {
  const [hiddenCols, setHiddenCols] = React.useState<Record<string, boolean>>(
    {},
  );
  const [colMenuOpen, setColMenuOpen] = React.useState(false);
  const [query, setQuery] = React.useState("");
  const [density, setDensity] = React.useState<"comfortable" | "compact">(
    "comfortable",
  );
  const [widths, setWidths] = React.useState<Record<string, number>>({});

  const tableColumns = React.useMemo(
    () =>
      columns.map((col) => ({
        id: col.key,
        accessorFn: (row: RowData) => rowSearchText(col, row as T),
        header: col.header,
        enableSorting: Boolean(col.sortable && col.sortValue),
        sortingFn: (
          rowA: { original: RowData },
          rowB: { original: RowData },
        ) => {
          if (!col.sortValue) return 0;
          const av = col.sortValue(rowA.original as T);
          const bv = col.sortValue(rowB.original as T);
          if (av < bv) return -1;
          if (av > bv) return 1;
          return 0;
        },
        cell: ({ row }: { row: { original: RowData } }) =>
          col.render(row.original as T),
      })),
    [columns],
  );

  const columnVisibility = React.useMemo(() => {
    const next: Record<string, boolean> = {};
    for (const col of columns) next[col.key] = !hiddenCols[col.key];
    return next;
  }, [columns, hiddenCols]);

  const table = useTable({
    features,
    columns: tableColumns,
    data: rows as RowData[],
    getRowId: (row) => rowKey(row as T),
    state: {
      columnVisibility,
      globalFilter: query,
    },
  });

  const visibleColumns = columns.filter((col) => !hiddenCols[col.key]);
  const modelRows = table.getRowModel().rows;
  const statusColumn = visibleColumns.find((col) =>
    /status|state/i.test(col.header),
  );
  const titleColumn = visibleColumns[0];
  const detailColumns = visibleColumns.filter(
    (col) => col.key !== titleColumn?.key && col.key !== statusColumn?.key,
  );

  const startResize = (
    colKey: string,
    initialX: number,
    initialWidth: number,
  ) => {
    const onMove = (ev: MouseEvent) => {
      const next = Math.max(96, initialWidth + (ev.clientX - initialX));
      setWidths((prev) => ({ ...prev, [colKey]: next }));
    };
    const onUp = () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };

  const totalCount = total ?? rows.length;
  const totalPages = Math.max(1, Math.ceil(totalCount / pageSize));
  const cellPad = density === "compact" ? "px-3 py-2" : "px-4 py-3";

  return (
    <div className="karya-glass-1 overflow-hidden rounded-[var(--karya-radius-md)]">
      <div className="flex flex-col gap-2 border-b border-[var(--karya-border-default)] px-4 py-3 sm:flex-row sm:items-center sm:justify-between">
        <label className="relative min-w-0 flex-1">
          <span className="sr-only">{searchPlaceholder}</span>
          <Search
            className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[var(--karya-text-muted)]"
            strokeWidth={1.5}
          />
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder={searchPlaceholder}
            className="h-12 w-full rounded-[var(--karya-radius-sm)] border border-[var(--karya-border-default)] bg-[var(--karya-glass-1-fill)] pl-10 pr-3 text-[16px] leading-6 sm:max-w-xs md:h-10"
          />
        </label>
        <div className="flex items-center justify-between gap-2 sm:justify-end">
          <span className="karya-caption tabular-nums text-[var(--karya-text-secondary)]">
            {totalCount} record{totalCount === 1 ? "" : "s"}
          </span>
          <Button
            variant="ghost"
            size="sm"
            onClick={() =>
              setDensity((value) =>
                value === "compact" ? "comfortable" : "compact",
              )
            }
          >
            {density === "compact" ? "Comfortable" : "Compact"}
          </Button>
          <div className="relative">
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setColMenuOpen((value) => !value)}
              aria-expanded={colMenuOpen}
            >
              <Columns3
                className="h-4 w-4"
                strokeWidth={1.5}
                aria-hidden="true"
              />
              <span>Columns</span>
            </Button>
            {colMenuOpen && (
              <div className="karya-glass-2 absolute right-0 z-20 mt-2 w-48 rounded-[var(--karya-radius-sm)] p-2">
                {columns.map((col) => (
                  <label
                    key={col.key}
                    className="flex min-h-10 cursor-pointer items-center gap-2 rounded px-2 py-2 text-[16px] leading-6 hover:bg-[var(--karya-bg-subtle)]"
                  >
                    <input
                      type="checkbox"
                      checked={!hiddenCols[col.key]}
                      onChange={() =>
                        setHiddenCols((prev) => ({
                          ...prev,
                          [col.key]: !prev[col.key],
                        }))
                      }
                    />
                    <span>{col.header}</span>
                  </label>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>

      {isLoading ? (
        <div className="space-y-2 p-4">
          <Skeleton className="h-10 w-full" />
          <Skeleton className="h-10 w-full" />
          <Skeleton className="h-10 w-full" />
        </div>
      ) : modelRows.length === 0 ? (
        <EmptyState
          title={emptyTitle}
          description={emptyDescription}
          action={emptyAction}
          className="rounded-none border-0"
        />
      ) : (
        <>
          <div className="hidden overflow-x-auto md:block">
            <table className="w-full border-collapse text-left text-[16px] leading-6">
              <thead className="karya-caption sticky top-0 bg-[var(--karya-bg-subtle)] uppercase text-[var(--karya-text-secondary)]">
                {table.getHeaderGroups().map((group) => (
                  <tr
                    key={group.id}
                    className="border-b border-[var(--karya-border-default)]"
                  >
                    {group.headers.map((header) => {
                      const col = columns.find(
                        (item) => item.key === header.column.id,
                      );
                      if (!col || hiddenCols[col.key]) return null;
                      const width = widths[col.key] ?? col.defaultWidth;
                      const sorted = header.column.getIsSorted();
                      return (
                        <th
                          key={header.id}
                          style={
                            width
                              ? { width: `${width}px`, minWidth: `${width}px` }
                              : undefined
                          }
                          className={cn(
                            "relative select-none",
                            cellPad,
                            col.align === "right" && "text-right",
                          )}
                        >
                          {col.sortable && col.sortValue ? (
                            <button
                              type="button"
                              onClick={header.column.getToggleSortingHandler()}
                              className="inline-flex items-center gap-1 hover:text-[var(--karya-text-primary)]"
                            >
                              <span>{col.header}</span>
                              {sorted === "asc" ? (
                                <ArrowUp
                                  className="h-4 w-4"
                                  strokeWidth={1.5}
                                />
                              ) : sorted === "desc" ? (
                                <ArrowDown
                                  className="h-4 w-4"
                                  strokeWidth={1.5}
                                />
                              ) : null}
                            </button>
                          ) : (
                            col.header
                          )}
                          <span
                            role="separator"
                            aria-orientation="vertical"
                            onMouseDown={(event) =>
                              startResize(col.key, event.clientX, width ?? 150)
                            }
                            className="absolute bottom-1 right-0 top-1 w-1.5 cursor-col-resize hover:bg-[var(--karya-border-strong)]"
                          />
                        </th>
                      );
                    })}
                  </tr>
                ))}
              </thead>
              <tbody className="divide-y divide-[var(--karya-border-default)]">
                {modelRows.map((row) => (
                  <tr
                    key={row.id}
                    onClick={
                      onRowClick
                        ? () => onRowClick(row.original as T)
                        : undefined
                    }
                    className={cn(
                      "transition-colors hover:bg-[var(--karya-bg-subtle)]",
                      onRowClick && "cursor-pointer",
                    )}
                  >
                    {row.getVisibleCells().map((cell) => {
                      const col = columns.find(
                        (item) => item.key === cell.column.id,
                      );
                      return (
                        <td
                          key={cell.id}
                          className={cn(
                            cellPad,
                            "text-[var(--karya-text-primary)]",
                            col?.align === "right" && "tabular-nums text-right",
                          )}
                        >
                          <table.FlexRender cell={cell} />
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <ul className="divide-y divide-[var(--karya-border-default)] md:hidden">
            {modelRows.map((row) => (
              <li key={row.id}>
                <div
                  role={onRowClick ? "button" : undefined}
                  tabIndex={onRowClick ? 0 : undefined}
                  onClick={
                    onRowClick ? () => onRowClick(row.original as T) : undefined
                  }
                  onKeyDown={
                    onRowClick
                      ? (event) => {
                          if (event.key === "Enter" || event.key === " ") {
                            event.preventDefault();
                            onRowClick(row.original as T);
                          }
                        }
                      : undefined
                  }
                  className="flex min-h-12 w-full flex-col gap-2 px-4 py-3 text-left"
                >
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0 text-[16px] leading-6 font-medium text-[var(--karya-text-primary)]">
                      {titleColumn?.render(row.original as T)}
                    </div>
                    {statusColumn && (
                      <div className="shrink-0">
                        {statusColumn.render(row.original as T)}
                      </div>
                    )}
                  </div>
                  <dl className="grid grid-cols-2 gap-x-3 gap-y-1">
                    {detailColumns.slice(0, 3).map((col) => (
                      <div key={col.key} className="min-w-0">
                        <dt className="karya-caption text-[var(--karya-text-muted)]">
                          {col.header}
                        </dt>
                        <dd className="truncate text-[16px] leading-6 text-[var(--karya-text-secondary)]">
                          {col.render(row.original as T)}
                        </dd>
                      </div>
                    ))}
                  </dl>
                </div>
              </li>
            ))}
          </ul>
        </>
      )}

      {onPageChange && totalPages > 1 && (
        <div className="karya-caption flex items-center justify-between border-t border-[var(--karya-border-default)] px-4 py-3 text-[var(--karya-text-secondary)]">
          <span className="tabular-nums">
            Page {page} of {totalPages}
          </span>
          <div className="flex gap-2">
            <Button
              variant="outline"
              size="sm"
              disabled={page <= 1}
              onClick={() => onPageChange(page - 1)}
            >
              Previous
            </Button>
            <Button
              variant="outline"
              size="sm"
              disabled={page >= totalPages}
              onClick={() => onPageChange(page + 1)}
            >
              Next
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}

export { DataTable as ResponsiveDataTable };
