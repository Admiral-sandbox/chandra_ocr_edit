import * as echarts from "echarts";

export type ColumnType = "numeric" | "category" | "datetime" | "text";
export type SynthChartType = "bar" | "line" | "scatter" | "groupedBar" | "multiLine";

export interface GraphAnalysis {
  graphable: boolean;
  chartType?: SynthChartType;
  columns: string[];
  rows: string[][];
  columnTypes: ColumnType[];
  categoryColumn?: number;
  dateColumn?: number;
  numericColumns: number[];
  xNumericColumn?: number;
  yNumericColumn?: number;
  reason?: string;
}

const clean = (value: unknown) => String(value ?? "").trim();

const parseNumber = (value: unknown) => {
  const raw = clean(value).replace(/[$,%]/g, "").replace(/,/g, "");
  if (!raw || /^[-+.]$/.test(raw)) return null;
  const parsed = Number(raw);
  return Number.isFinite(parsed) ? parsed : null;
};

const parseDateValue = (value: unknown) => {
  const raw = clean(value);
  if (!raw || parseNumber(raw) !== null) return null;
  const parsed = Date.parse(raw);
  return Number.isFinite(parsed) ? parsed : null;
};

const inferColumnType = (values: string[]): ColumnType => {
  const nonEmpty = values.map(clean).filter(Boolean);
  if (!nonEmpty.length) return "text";

  const numericCount = nonEmpty.filter((value) => parseNumber(value) !== null).length;
  if (numericCount / nonEmpty.length >= 0.65) return "numeric";

  const dateCount = nonEmpty.filter((value) => parseDateValue(value) !== null).length;
  if (dateCount / nonEmpty.length >= 0.65) return "datetime";

  const uniqueCount = new Set(nonEmpty.map((value) => value.toLowerCase())).size;
  const avgLength = nonEmpty.reduce((sum, value) => sum + value.length, 0) / nonEmpty.length;
  if (avgLength <= 32 && uniqueCount <= Math.max(12, nonEmpty.length * 0.9)) return "category";

  return "text";
};

const buildMatrix = (table: any) => {
  const cells = Array.isArray(table?.cells) ? table.cells : [];
  const rowCount = Number(table?.rows) || Math.max(0, ...cells.map((cell: any) => Number(cell.row) + 1));
  const colCount = Number(table?.cols) || Math.max(0, ...cells.map((cell: any) => Number(cell.col) + 1));
  const matrix = Array.from({ length: rowCount }, () => Array.from({ length: colCount }, () => ""));

  cells.forEach((cell: any) => {
    const row = Number(cell.row);
    const col = Number(cell.col);
    if (Number.isInteger(row) && Number.isInteger(col) && row >= 0 && col >= 0 && row < rowCount && col < colCount) {
      matrix[row][col] = clean(cell.content);
    }
  });

  return matrix.filter((row) => row.some(Boolean));
};

const looksLikeHeader = (firstRow: string[], bodyRows: string[][]) => {
  if (!firstRow.length || !bodyRows.length) return false;
  const firstTypes = firstRow.map((value) => inferColumnType([value]));
  const bodyTypes = firstRow.map((_, idx) => inferColumnType(bodyRows.map((row) => row[idx] || "")));
  return firstTypes.some((type, idx) => type !== "numeric" && bodyTypes[idx] === "numeric");
};

export const analyzeGraphableTable = (table: any): GraphAnalysis => {
  const matrix = buildMatrix(table);
  if (matrix.length < 2 || matrix[0].length < 2) {
    return { graphable: false, columns: [], rows: [], columnTypes: [], numericColumns: [], reason: "Table is too small" };
  }

  const hasHeader = looksLikeHeader(matrix[0], matrix.slice(1));
  const columns = hasHeader ? matrix[0].map((value, idx) => clean(value) || `Column ${idx + 1}`) : matrix[0].map((_, idx) => `Column ${idx + 1}`);
  const rows = hasHeader ? matrix.slice(1) : matrix;
  const columnTypes = columns.map((_, idx) => inferColumnType(rows.map((row) => row[idx] || "")));
  const numericColumns = columnTypes.map((type, idx) => (type === "numeric" ? idx : -1)).filter((idx) => idx >= 0);
  const categoryColumn = columnTypes.findIndex((type) => type === "category");
  const dateColumn = columnTypes.findIndex((type) => type === "datetime");

  if (dateColumn >= 0 && numericColumns.length >= 1) {
    return { graphable: true, chartType: "line", columns, rows, columnTypes, dateColumn, numericColumns };
  }

  if (categoryColumn >= 0 && numericColumns.length > 1) {
    return { graphable: true, chartType: "groupedBar", columns, rows, columnTypes, categoryColumn, numericColumns };
  }

  if (categoryColumn >= 0 && numericColumns.length === 1) {
    return { graphable: true, chartType: "bar", columns, rows, columnTypes, categoryColumn, numericColumns };
  }

  if (numericColumns.length >= 2) {
    return {
      graphable: true,
      chartType: "scatter",
      columns,
      rows,
      columnTypes,
      numericColumns,
      xNumericColumn: numericColumns[0],
      yNumericColumn: numericColumns[1],
    };
  }

  return { graphable: false, columns, rows, columnTypes, numericColumns, reason: "No graphable column pattern" };
};

export const buildChartOption = (analysis: GraphAnalysis) => {
  const type = analysis.chartType || "bar";
  const labelColumn = analysis.dateColumn ?? analysis.categoryColumn ?? 0;
  const labels = analysis.rows.map((row) => row[labelColumn] || "");
  const palette = ["#2563eb", "#059669", "#dc2626", "#7c3aed", "#ea580c", "#0891b2"];
  const textStyle = { color: "#1f2937", fontFamily: "Arial, sans-serif" };

  const base = {
    backgroundColor: "transparent",
    color: palette,
    animation: false,
    textStyle,
    grid: { left: 48, right: 28, top: 36, bottom: 48, containLabel: true },
    tooltip: { trigger: type === "scatter" ? "item" : "axis" },
  };

  if (type === "scatter") {
    const xIdx = analysis.xNumericColumn ?? analysis.numericColumns[0];
    const yIdx = analysis.yNumericColumn ?? analysis.numericColumns[1];
    return {
      ...base,
      xAxis: { type: "value", name: analysis.columns[xIdx], nameGap: 24, axisLabel: textStyle },
      yAxis: { type: "value", name: analysis.columns[yIdx], nameGap: 36, axisLabel: textStyle },
      series: [{
        type: "scatter",
        name: `${analysis.columns[xIdx]} / ${analysis.columns[yIdx]}`,
        symbolSize: 9,
        data: analysis.rows.map((row) => [parseNumber(row[xIdx]) ?? 0, parseNumber(row[yIdx]) ?? 0]),
      }],
    };
  }

  const seriesType = type === "line" || type === "multiLine" ? "line" : "bar";
  return {
    ...base,
    legend: analysis.numericColumns.length > 1 ? { top: 4, textStyle } : undefined,
    xAxis: {
      type: "category",
      data: labels,
      axisLabel: { ...textStyle, rotate: labels.some((label) => label.length > 10) ? 25 : 0 },
    },
    yAxis: { type: "value", axisLabel: textStyle },
    series: analysis.numericColumns.map((idx) => ({
      type: seriesType,
      name: analysis.columns[idx],
      smooth: seriesType === "line",
      data: analysis.rows.map((row) => parseNumber(row[idx]) ?? 0),
    })),
  };
};

export const renderChartDataUrl = async (analysis: GraphAnalysis, width = 520, height = 320) => {
  const host = document.createElement("div");
  host.style.position = "fixed";
  host.style.left = "-10000px";
  host.style.top = "-10000px";
  host.style.width = `${width}px`;
  host.style.height = `${height}px`;
  host.style.background = "transparent";
  document.body.appendChild(host);

  const chart = echarts.init(host, undefined, { renderer: "canvas", width, height });
  chart.setOption(buildChartOption(analysis), true);
  await new Promise((resolve) => window.requestAnimationFrame(resolve));
  const url = chart.getDataURL({
    type: "png",
    pixelRatio: 3,
    backgroundColor: "transparent",
  });
  chart.dispose();
  host.remove();
  return url;
};
