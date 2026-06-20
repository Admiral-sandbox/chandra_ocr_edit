import React, { useEffect, useRef } from "react";
import { fabric } from "fabric";
import { analyzeGraphableTable, renderChartDataUrl } from "../utils/chartSynthesis";

interface LayoutEditorProps {
  pageData: any;
  onChange: (newData: any) => void;
  selectedElementId: string | null;
  setSelectedElementId: (id: string | null) => void;
}

const LayoutEditor: React.FC<LayoutEditorProps> = ({
  pageData,
  onChange,
  selectedElementId,
  setSelectedElementId,
}) => {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const fabricCanvasRef = useRef<fabric.Canvas | null>(null);
  const isUpdatingRef = useRef<boolean>(false);
  const undoStackRef = useRef<any[]>([]);
  const redoStackRef = useRef<any[]>([]);
  const pageDataRef = useRef<any>(pageData);
  const lastViewportRef = useRef<{
    windowX: number;
    windowY: number;
    panels: { el: Element; top: number; left: number }[];
  } | null>(null);

  const captureViewport = () => {
    lastViewportRef.current = {
      windowX: window.scrollX,
      windowY: window.scrollY,
      panels: Array.from(document.querySelectorAll(".panel-scroll-area")).map((el) => ({
        el,
        top: el.scrollTop,
        left: el.scrollLeft,
      })),
    };
  };

  const restoreViewport = () => {
    const snapshot = lastViewportRef.current;
    if (!snapshot) return;

    window.scrollTo(snapshot.windowX, snapshot.windowY);
    snapshot.panels.forEach(({ el, top, left }) => {
      el.scrollTop = top;
      el.scrollLeft = left;
    });
  };

  const restoreViewportSoon = () => {
    restoreViewport();
    window.requestAnimationFrame(restoreViewport);
    window.setTimeout(restoreViewport, 0);
    window.setTimeout(restoreViewport, 50);
  };

  // Snap helpers for small grid (2px)
  const GRID_SIZE = 2;
  const snapToGrid = (v: number) => Math.round(v / GRID_SIZE) * GRID_SIZE;
  const snapBBox = (bbox: number[]) => {
    if (!bbox || bbox.length < 4) return bbox;
    const [l, t, r, b] = bbox;
    const nl = snapToGrid(Number(l));
    const nt = snapToGrid(Number(t));
    const nr = Math.max(nl + 8, snapToGrid(Number(r)));
    const nb = Math.max(nt + 8, snapToGrid(Number(b)));
    return [nl, nt, nr, nb];
  };

  const fittedFontSize = (elem: any, width: number, height: number) => {
    const styles = elem.styles || {};
    const rawSize = Number(styles.font_size || styles.fontSize || 11);
    const text = String(elem.content || elem.label || "");
    const lines = Math.max(1, text.split(/\r?\n/).length);
    const longestLine = Math.max(1, ...text.split(/\r?\n/).map((line) => line.length));
    const byHeight = Math.max(6, height / (lines * 1.25));
    const byWidth = Math.max(6, width / (Math.min(longestLine, 90) * 0.55));
    return Math.max(6, Math.min(rawSize, byHeight, byWidth, 18));
  };

  const clamp = (value: number, min: number, max: number) => Math.max(min, Math.min(max, value));

  const commitImageCropChange = (imageObj: fabric.Image, crop: any, bbox: number[]) => {
    const elemId = (imageObj as any).elemId || (imageObj as any).id;
    if (!elemId) return;

    const normalizedCrop = {
      left: clamp(Number(crop.left || 0), 0, 90),
      top: clamp(Number(crop.top || 0), 0, 90),
      right: clamp(Number(crop.right || 0), 0, 90),
      bottom: clamp(Number(crop.bottom || 0), 0, 90),
    };

    if (normalizedCrop.left + normalizedCrop.right > 95) {
      normalizedCrop.right = Math.max(0, 95 - normalizedCrop.left);
    }
    if (normalizedCrop.top + normalizedCrop.bottom > 95) {
      normalizedCrop.bottom = Math.max(0, 95 - normalizedCrop.top);
    }

    isUpdatingRef.current = true;
    try {
      const updatedElements = (pageDataRef.current.elements || []).map((elem: any) => {
        if (elem.id !== elemId) return elem;
        return {
          ...elem,
          bbox: snapBBox(bbox),
          crop: normalizedCrop,
        };
      });
      onChange({
        ...pageDataRef.current,
        elements: updatedElements,
      });
      setSelectedElementId(elemId);
    } finally {
      isUpdatingRef.current = false;
    }
  };

  const applyImageCropToObject = (imageObj: fabric.Image, elem: any) => {
    const imageElement = imageObj.getElement() as HTMLImageElement;
    const iw = imageElement.naturalWidth || imageElement.width || 1;
    const ih = imageElement.naturalHeight || imageElement.height || 1;
    const crop = { left: 0, top: 0, right: 0, bottom: 0, ...(elem.crop || {}) };
    const displayW = Math.max(8, (elem.bbox?.[2] || 0) - (elem.bbox?.[0] || 0));
    const displayH = Math.max(8, (elem.bbox?.[3] || 0) - (elem.bbox?.[1] || 0));
    const cropX = clamp((iw * Number(crop.left || 0)) / 100, 0, iw - 1);
    const cropY = clamp((ih * Number(crop.top || 0)) / 100, 0, ih - 1);
    const cropW = Math.max(1, iw - cropX - (iw * Number(crop.right || 0)) / 100);
    const cropH = Math.max(1, ih - cropY - (ih * Number(crop.bottom || 0)) / 100);

    imageObj.set({
      cropX,
      cropY,
      width: cropW,
      height: cropH,
      scaleX: displayW / cropW,
      scaleY: displayH / cropH,
    });
    (imageObj as any).imageCrop = crop;
    imageObj.setCoords();
  };

  const installImageCropControls = (img: fabric.Image, naturalWidth: number, naturalHeight: number) => {
    const makeResizeHandler = (corner: "tl" | "tr" | "bl" | "br") => {
      return (eventData: MouseEvent, transform: any, x: number, y: number) => {
        const target = transform.target as fabric.Image;
        if (!target) return false;

        const canvas = target.canvas;
        const pointer = canvas?.getPointer(eventData) || { x, y };
        const left = Number(target.left || 0);
        const top = Number(target.top || 0);
        const sourceW = Math.max(1, Number(target.width || 1));
        const sourceH = Math.max(1, Number(target.height || 1));
        const displayW = Math.max(8, sourceW * Number(target.scaleX || 1));
        const displayH = Math.max(8, sourceH * Number(target.scaleY || 1));
        const right = left + displayW;
        const bottom = top + displayH;
        const minSize = 12;

        let nextLeft = left;
        let nextTop = top;
        let nextRight = right;
        let nextBottom = bottom;

        if (corner === "tl") {
          nextLeft = Math.min(pointer.x, right - minSize);
          nextTop = Math.min(pointer.y, bottom - minSize);
        } else if (corner === "tr") {
          nextRight = Math.max(pointer.x, left + minSize);
          nextTop = Math.min(pointer.y, bottom - minSize);
        } else if (corner === "bl") {
          nextLeft = Math.min(pointer.x, right - minSize);
          nextBottom = Math.max(pointer.y, top + minSize);
        } else {
          nextRight = Math.max(pointer.x, left + minSize);
          nextBottom = Math.max(pointer.y, top + minSize);
        }

        target.set({
          left: nextLeft,
          top: nextTop,
          scaleX: (nextRight - nextLeft) / sourceW,
          scaleY: (nextBottom - nextTop) / sourceH,
        });
        target.setCoords();
        canvas?.requestRenderAll();
        return true;
      };
    };

    const makeCropHandler = (edge: "left" | "right" | "top" | "bottom") => {
      return (eventData: MouseEvent, transform: any, x: number, y: number) => {
        const target = transform.target as fabric.Image;
        if (!target) return false;

        const canvas = target.canvas;
        const pointer = canvas?.getPointer(eventData) || { x, y };
        const left = Number(target.left || 0);
        const top = Number(target.top || 0);
        const displayW = Math.max(8, Number(target.width || 1) * Number(target.scaleX || 1));
        const displayH = Math.max(8, Number(target.height || 1) * Number(target.scaleY || 1));
        const right = left + displayW;
        const bottom = top + displayH;
        const crop = { left: 0, top: 0, right: 0, bottom: 0, ...((target as any).imageCrop || {}) };

        if (!(target as any).cropUndoSaved) {
          try {
            undoStackRef.current.push(JSON.parse(JSON.stringify(pageDataRef.current)));
            redoStackRef.current = [];
          } catch (err) {}
          (target as any).cropUndoSaved = true;
        }

        let nextLeft = left;
        let nextTop = top;
        let nextRight = right;
        let nextBottom = bottom;
        let nextCropX = Number(target.cropX || 0);
        let nextCropY = Number(target.cropY || 0);
        let nextSourceW = Math.max(1, Number(target.width || 1));
        let nextSourceH = Math.max(1, Number(target.height || 1));
        const pxPerDisplayX = nextSourceW / displayW;
        const pxPerDisplayY = nextSourceH / displayH;

        if (edge === "left") {
          const dx = clamp(pointer.x - left, -crop.left / 100 * naturalWidth / pxPerDisplayX, displayW - 12);
          nextLeft = left + dx;
          nextCropX = clamp(nextCropX + dx * pxPerDisplayX, 0, naturalWidth - 1);
          nextSourceW = Math.max(1, nextSourceW - dx * pxPerDisplayX);
        } else if (edge === "right") {
          const dx = clamp(pointer.x - right, -displayW + 12, crop.right / 100 * naturalWidth / pxPerDisplayX);
          nextRight = right + dx;
          nextSourceW = Math.max(1, nextSourceW + dx * pxPerDisplayX);
        } else if (edge === "top") {
          const dy = clamp(pointer.y - top, -crop.top / 100 * naturalHeight / pxPerDisplayY, displayH - 12);
          nextTop = top + dy;
          nextCropY = clamp(nextCropY + dy * pxPerDisplayY, 0, naturalHeight - 1);
          nextSourceH = Math.max(1, nextSourceH - dy * pxPerDisplayY);
        } else {
          const dy = clamp(pointer.y - bottom, -displayH + 12, crop.bottom / 100 * naturalHeight / pxPerDisplayY);
          nextBottom = bottom + dy;
          nextSourceH = Math.max(1, nextSourceH + dy * pxPerDisplayY);
        }

        const nextCrop = {
          left: (nextCropX / naturalWidth) * 100,
          top: (nextCropY / naturalHeight) * 100,
          right: ((naturalWidth - nextCropX - nextSourceW) / naturalWidth) * 100,
          bottom: ((naturalHeight - nextCropY - nextSourceH) / naturalHeight) * 100,
        };

        target.set({
          left: nextLeft,
          top: nextTop,
          cropX: nextCropX,
          cropY: nextCropY,
          width: nextSourceW,
          height: nextSourceH,
          scaleX: Math.max(12, nextRight - nextLeft) / nextSourceW,
          scaleY: Math.max(12, nextBottom - nextTop) / nextSourceH,
        });
        (target as any).imageCrop = nextCrop;
        target.setCoords();
        canvas?.requestRenderAll();
        commitImageCropChange(target, nextCrop, [nextLeft, nextTop, nextRight, nextBottom]);
        return true;
      };
    };

    const renderCropHandle = (ctx: CanvasRenderingContext2D, left: number, top: number) => {
      ctx.save();
      ctx.beginPath();
      ctx.arc(left, top, 6, 0, Math.PI * 2);
      ctx.fillStyle = "#14b8a6";
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 2;
      ctx.fill();
      ctx.stroke();
      ctx.restore();
    };

    const cropHandleStyle = {
      render: renderCropHandle,
      cornerSize: 13,
      cursorStyle: "crosshair",
    };

    const renderResizeHandle = (ctx: CanvasRenderingContext2D, left: number, top: number) => {
      ctx.save();
      ctx.fillStyle = "#2563eb";
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.rect(left - 5.5, top - 5.5, 11, 11);
      ctx.fill();
      ctx.stroke();
      ctx.restore();
    };

    const resizeHandleStyle = {
      render: renderResizeHandle,
      cornerSize: 13,
    };

    img.controls = {
      ...img.controls,
      tl: new fabric.Control({ x: -0.5, y: -0.5, actionHandler: makeResizeHandler("tl"), cursorStyle: "nwse-resize", ...resizeHandleStyle }),
      tr: new fabric.Control({ x: 0.5, y: -0.5, actionHandler: makeResizeHandler("tr"), cursorStyle: "nesw-resize", ...resizeHandleStyle }),
      bl: new fabric.Control({ x: -0.5, y: 0.5, actionHandler: makeResizeHandler("bl"), cursorStyle: "nesw-resize", ...resizeHandleStyle }),
      br: new fabric.Control({ x: 0.5, y: 0.5, actionHandler: makeResizeHandler("br"), cursorStyle: "nwse-resize", ...resizeHandleStyle }),
      ml: new fabric.Control({ x: -0.5, y: 0, actionHandler: makeCropHandler("left"), ...cropHandleStyle }),
      mr: new fabric.Control({ x: 0.5, y: 0, actionHandler: makeCropHandler("right"), ...cropHandleStyle }),
      mt: new fabric.Control({ x: 0, y: -0.5, actionHandler: makeCropHandler("top"), ...cropHandleStyle }),
      mb: new fabric.Control({ x: 0, y: 0.5, actionHandler: makeCropHandler("bottom"), ...cropHandleStyle }),
    };
  };

  // Helper function to create a table object
  const createTableObject = (canvas: fabric.Canvas, elem: any, x0: number, y0: number, w: number, h: number) => {
    const cells = elem.cells || [];
    const fabricCells: fabric.Object[] = [];

    const tableBg = new fabric.Rect({
      left: 0,
      top: 0,
      width: w > 5 ? w : 100,
      height: h > 5 ? h : 100,
      fill: "transparent",
      stroke: "#94a3b8",
      strokeWidth: 1.5,
    });
    fabricCells.push(tableBg);

    cells.forEach((cell: any) => {
      const cb = cell.bbox || [0, 0, 10, 10];
      const cx0 = cb[0] - x0;
      const cy0 = cb[1] - y0;
      const cw = cb[2] - cb[0];
      const ch = cb[3] - cb[1];

      const cellRect = new fabric.Rect({
        left: cx0,
        top: cy0,
        width: cw > 0 ? cw : 10,
        height: ch > 0 ? ch : 10,
        fill: "transparent",
        stroke: "#cbd5e1",
        strokeWidth: 1,
      });

      const cellText = new fabric.Textbox(cell.content, {
        left: cx0 + 4,
        top: cy0 + 4,
        width: cw - 8 > 5 ? cw - 8 : 5,
        fontSize: 9,
        fontFamily: "Arial",
        fill: "#1e293b",
        editable: true,
      });

      (cellRect as any).cellRow = cell.row;
      (cellRect as any).cellCol = cell.col;
      (cellText as any).cellRow = cell.row;
      (cellText as any).cellCol = cell.col;

      fabricCells.push(cellRect);
      fabricCells.push(cellText);
    });

    const group = new fabric.Group(fabricCells, {
      left: x0,
      top: y0,
      originX: 'left',
      originY: 'top',
      hasRotatingPoint: false,
    });
    (group as any).id = elem.id;
    (group as any).elemId = elem.id;
    (group as any).elemType = "table";
    (group as any).cellsData = cells;
    group.getObjects().forEach((o: any) => { o.elemId = elem.id; });

    canvas.add(group);
  };

  const createImageObject = (
    elem: any,
    imageElement: HTMLImageElement,
    x0: number,
    y0: number,
    w: number,
    h: number
  ) => {
    const iw = imageElement.naturalWidth || imageElement.width || 1;
    const ih = imageElement.naturalHeight || imageElement.height || 1;
    const crop = { left: 0, top: 0, right: 0, bottom: 0, ...(elem.crop || {}) };
    const cropX = Math.max(0, Math.min(iw - 1, (iw * Number(crop.left || 0)) / 100));
    const cropY = Math.max(0, Math.min(ih - 1, (ih * Number(crop.top || 0)) / 100));
    const cropW = Math.max(1, iw - cropX - (iw * Number(crop.right || 0)) / 100);
    const cropH = Math.max(1, ih - cropY - (ih * Number(crop.bottom || 0)) / 100);
    const img = new fabric.Image(imageElement, {
      left: x0,
      top: y0,
      cropX,
      cropY,
      width: cropW,
      height: cropH,
      scaleX: w / cropW,
      scaleY: h / cropH,
      originX: "left",
      originY: "top",
      hasRotatingPoint: false,
    });
    (img as any).id = elem.id;
    (img as any).elemId = elem.id;
    (img as any).elemType = elem.type || "image";
    (img as any).imageUrl = elem.image_url;
    (img as any).imageCrop = crop;
    if (elem.type === "image") {
      installImageCropControls(img, iw, ih);
    }
    return img;
  };

  // Helper function to create standard elements on the canvas
  const createSingleObject = (canvas: fabric.Canvas, elem: any, x0: number, y0: number, w: number, h: number) => {
    if (elem.type === "paragraph") {
      const styles = elem.styles || {};
      const familyLower = (styles.font_family || "").toLowerCase();
      const isBold = styles.font_weight === "bold" || familyLower.includes("bold");
      const isItalic = familyLower.includes("italic") || familyLower.includes("oblique");
      
      const textObj = new fabric.Textbox(elem.content, {
        left: x0,
        top: y0,
        width: w > 5 ? w : 100,
        fontSize: fittedFontSize(elem, w > 5 ? w : 100, h > 5 ? h : 14),
        fontFamily: styles.font_family || "Arial",
        fontWeight: isBold ? "bold" : "normal",
        fontStyle: isItalic ? "italic" : "normal",
        fill: styles.color || "#1e293b",
        textAlign: styles.align || "left",
        lineHeight: styles.line_height || 1.2,
        editable: true,
        hasRotatingPoint: false,
        originX: 'left',
        originY: 'top',
      });
      
      (textObj as any).id = elem.id;
      (textObj as any).elemId = elem.id;
      (textObj as any).elemType = "paragraph";
      canvas.add(textObj);

    } else if (elem.type === "image" || elem.type === "chart") {
      const rect = new fabric.Rect({
        left: 0,
        top: 0,
        width: w > 5 ? w : 100,
        height: h > 5 ? h : 100,
        fill: "rgba(226, 232, 240, 0.6)",
        stroke: "#94a3b8",
        strokeWidth: 2,
        strokeDashArray: [5, 5],
        rx: 4,
        ry: 4,
        hasRotatingPoint: false,
      });
      
      const label = new fabric.Text(elem.type === "chart" ? "Chart Object" : "Embedded Image Block", {
        left: 10,
        top: (h > 5 ? h : 100) / 2 - 6,
        fontSize: 10,
        fontFamily: "Arial",
        fill: "#64748b",
        selectable: false,
      });

      const placeholder = new fabric.Group([rect, label], {
        left: x0,
        top: y0,
        originX: 'left',
        originY: 'top',
        hasRotatingPoint: false,
      });

      (placeholder as any).id = elem.id;
      (placeholder as any).elemId = elem.id;
      (placeholder as any).elemType = elem.type;
      placeholder.getObjects().forEach((o: any) => { o.elemId = elem.id; });
      canvas.add(placeholder);

      // Asynchronously load the actual image and replace the placeholder when ready.
      try {
        const url = elem.image_url;
        if (url && typeof url === 'string') {
          const imageElement = new Image();
          imageElement.crossOrigin = "anonymous";
          imageElement.onload = () => {
            const img = createImageObject(elem, imageElement, x0, y0, w, h);
            try { canvas.remove(placeholder); } catch (e) {}
            canvas.add(img as any);
            img.setCoords();
            canvas.renderAll();
          };
          imageElement.onerror = () => {
            try {
              (placeholder as any).imageLoadError = true;
              label.set("text", elem.type === "chart" ? "Chart failed to render" : "Image failed to load");
              canvas.renderAll();
            } catch (e) {}
          };
          imageElement.src = url;
        }
      } catch (e) {
        // ignore image loading errors and keep placeholder
      }

    } else if (elem.type === "checkbox") {
      const checked = elem.checked || false;
      const boxRect = new fabric.Rect({
        left: 0,
        top: 0,
        width: 14,
        height: 14,
        fill: "transparent",
        stroke: "#475569",
        strokeWidth: 1.5,
        rx: 3,
        ry: 3,
      });

      const checkmark = new fabric.Text("✓", {
        left: 2,
        top: -1,
        fontSize: 12,
        fontWeight: "bold",
        fill: "#1e293b",
        visible: checked,
      });

      const labelText = new fabric.Textbox(elem.label || "", {
        left: 22,
        top: 0,
        width: w - 22 > 50 ? w - 22 : 200,
        fontSize: 12,
        fontFamily: "Arial",
        fill: "#1e293b",
        editable: true,
      });

      const group = new fabric.Group([boxRect, checkmark, labelText], {
        left: x0,
        top: y0,
        originX: 'left',
        originY: 'top',
        hasRotatingPoint: false,
      });

      (group as any).id = elem.id;
      (group as any).elemId = elem.id;
      (group as any).elemType = "checkbox";
      (group as any).isChecked = checked;
      (group as any).checkmark = checkmark;
      (group as any).labelText = labelText;
      group.getObjects().forEach((o: any) => { o.elemId = elem.id; });

      canvas.add(group);

    } else if (elem.type === "table") {
      createTableObject(canvas, elem, x0, y0, w, h);
    }
  };

  const handleGenerateGraph = async (table: any) => {
    const analysis = analyzeGraphableTable(table);
    if (!analysis.graphable || !analysis.chartType) return;

    try {
      const [x0, y0, , y1] = table.bbox || [40, 40, 340, 180];
      const pageWidth = pageDataRef.current?.width || 595;
      const pageHeight = pageDataRef.current?.height || 842;
      const width = Math.max(360, Math.min(560, pageWidth - 64));
      const height = 300;
      const left = Math.max(24, Math.min(pageWidth - width - 24, x0));
      const belowTop = y1 + 24;
      const top = belowTop + height <= pageHeight - 24 ? belowTop : Math.max(24, y0 - height - 24);
      const imageUrl = await renderChartDataUrl(analysis, width, height);
      const id = `chart_${Math.random().toString(36).slice(2, 9)}`;
      const chartElem = {
        id,
        type: "chart",
        chartType: analysis.chartType,
        bbox: [left, top, left + width, top + height],
        position: { x: left, y: top },
        size: { width, height },
        transparentBackground: true,
        movable: true,
        resizable: true,
        sourceTableId: table.id,
        image_url: imageUrl,
        chart_image_url: imageUrl,
        data: {
          columns: analysis.columns,
          rows: analysis.rows,
          columnTypes: analysis.columnTypes,
          numericColumns: analysis.numericColumns,
          categoryColumn: analysis.categoryColumn,
          dateColumn: analysis.dateColumn,
          xNumericColumn: analysis.xNumericColumn,
          yNumericColumn: analysis.yNumericColumn,
        },
      };

      undoStackRef.current.push(JSON.parse(JSON.stringify(pageDataRef.current)));
      redoStackRef.current = [];
      onChange({
        ...pageDataRef.current,
        elements: [...(pageDataRef.current.elements || []), chartElem],
      });
      setSelectedElementId(id);
    } catch (err) {
      console.error("Chart generation failed:", err);
      alert("Failed to generate chart from this table.");
    }
  };

  // 1. Recreate/Initialize Canvas only if active page dimensions change
  useEffect(() => {
    if (!canvasRef.current || !pageData) return;

    const canvasWidth = pageData.width || 595.0;
    const canvasHeight = pageData.height || 842.0;

    const canvas = new fabric.Canvas(canvasRef.current, {
      width: canvasWidth,
      height: canvasHeight,
      backgroundColor: "#ffffff",
      selection: true,
    });
    fabricCanvasRef.current = canvas;
    try {
      (canvas as any).hiddenTextareaContainer = (canvas as any).wrapperEl;
    } catch (e) {}
    try { (window as any).__APP_FABRIC_CANVAS = canvas; } catch (e) {}

    // Initial load of page elements
    const elements = pageData.elements || [];
    elements.forEach((elem: any) => {
      const bbox = elem.bbox || [0, 0, 100, 100];
      const x0 = bbox[0];
      const y0 = bbox[1];
      const w = bbox[2] - x0;
      const h = bbox[3] - y0;
      createSingleObject(canvas, elem, snapToGrid(x0), snapToGrid(y0), snapToGrid(w), snapToGrid(h));
    });
    canvas.renderAll();

    // Event Listeners
    const handleSelection = (e: any) => {
      const activeObj = e.selected?.[0] || canvas.getActiveObject();
      if (activeObj) {
        setSelectedElementId((activeObj as any).elemId || (activeObj as any).id);
      } else {
        setSelectedElementId(null);
      }
    };

    const handleModified = (e: any) => {
      let obj = e.target;
      if (!obj || isUpdatingRef.current) return;

      // If the event fired on a child object, prefer the group (owner) which holds the id
      const owner = ((obj as any).elemId ? obj : (obj.group ? obj.group : obj));
      const ownerId = (owner as any)?.elemId || (owner as any)?.id;
      if (!ownerId) return;

      // push previous state for undo (use latest pageData)
      try {
        const prev = JSON.parse(JSON.stringify(pageDataRef.current));
        undoStackRef.current.push(prev);
        redoStackRef.current = [];
      } catch (err) {}

      isUpdatingRef.current = true;

      const updatedElements = (pageDataRef.current.elements || []).map((elem: any) => {
        if (elem.id !== ownerId) return elem;

        // Prefer fabric's bounding rect which accounts for transforms
        let left = elem.bbox ? elem.bbox[0] : 0;
        let top = elem.bbox ? elem.bbox[1] : 0;
        let width = elem.bbox ? (elem.bbox[2] - elem.bbox[0]) : 0;
        let height = elem.bbox ? (elem.bbox[3] - elem.bbox[1]) : 0;
        try {
          if (owner && typeof owner.getBoundingRect === 'function') {
            owner.setCoords && owner.setCoords();
            const rect = owner.getBoundingRect(true);
            if (rect) {
              left = rect.left;
              top = rect.top;
              width = rect.width;
              height = rect.height;
            }
          }
        } catch (err) {
          // fallback to existing bbox
        }

        // Clamp to avoid zero/NaN sizes that make objects disappear
        width = Number.isFinite(width) ? width : 0;
        height = Number.isFinite(height) ? height : 0;
        width = Math.max(8, width);
        height = Math.max(8, height);
        const x1 = left + width;
        const y1 = top + height;

        // Debug trace for geometry updates
        try {
          (window as any).__LAYOUT_LOGS = (window as any).__LAYOUT_LOGS || [];
          (window as any).__LAYOUT_LOGS.push({
            evt: 'modified', id: ownerId, left, top, width, height, oldBBox: elem.bbox
          });
        } catch (e) {}

        const snapped = snapBBox([left, top, x1, y1]);
        const updated = { ...elem, bbox: snapped };
        if (elem.type === "chart") {
          updated.position = { x: snapped[0], y: snapped[1] };
          updated.size = { width: snapped[2] - snapped[0], height: snapped[3] - snapped[1] };
        }

        if (elem.type === "checkbox") {
          const labelTextObj = (owner as any).labelText || (obj as any).labelText;
          if (labelTextObj) {
            updated.label = labelTextObj.text;
          }
        }

        if (elem.type === "table") {
          const origW = elem.bbox[2] - elem.bbox[0] || 1;
          const origH = elem.bbox[3] - elem.bbox[1] || 1;
          const factorX = width / origW;
          const factorY = height / origH;

          updated.cells = (elem.cells || []).map((cell: any) => {
            const cb = cell.bbox;
            const cx0 = left + (cb[0] - elem.bbox[0]) * factorX;
            const cy0 = top + (cb[1] - elem.bbox[1]) * factorY;
            const cx1 = left + (cb[2] - elem.bbox[0]) * factorX;
            const cy1 = top + (cb[3] - elem.bbox[1]) * factorY;
            return {
              ...cell,
              bbox: [Number(cx0), Number(cy0), Number(cx1), Number(cy1)],
            };
          });
        }

        return updated;
      });

      // Commit updates immediately to avoid losing intermediate changes
      try {
        onChange({
          ...pageDataRef.current,
          elements: updatedElements,
        });
      } finally {
        isUpdatingRef.current = false;
      }
    };

    const handleTextChanged = (e: any) => {
      const obj = e.target;
      if (!obj || isUpdatingRef.current) return;
      // push previous state for undo (use latest pageData)
      try {
        const prev = JSON.parse(JSON.stringify(pageDataRef.current));
        undoStackRef.current.push(prev);
        redoStackRef.current = [];
      } catch (err) {}

      isUpdatingRef.current = true;
      const updatedElements = (pageDataRef.current.elements || []).map((elem: any) => {
        let matchId = (obj as any).elemId || (obj as any).id;
        if (!matchId && obj.group) {
          matchId = (obj.group as any).elemId || (obj.group as any).id;
        }

        if (elem.id !== matchId) return elem;

        if (elem.type === "paragraph") {
          return { ...elem, content: obj.text };
        } else if (elem.type === "checkbox") {
          return { ...elem, label: obj.text };
        } else if (elem.type === "table") {
          const r = (obj as any).cellRow;
          const c = (obj as any).cellCol;
          const updatedCells = (elem.cells || []).map((cell: any) => {
            if (cell.row === r && cell.col === c) {
              return { ...cell, content: obj.text };
            }
            return cell;
          });
          return { ...elem, cells: updatedCells };
        }

        return elem;
      });

      onChange({
        ...pageDataRef.current,
        elements: updatedElements,
      });
      isUpdatingRef.current = false;
    };

    canvas.on("mouse:down", (options) => {
      captureViewport();
      const target = options.target;
      if (!target || (target as any).elemType !== "checkbox") return;

      const chkObj = target as any;
      const mouseLocal = canvas.getPointer(options.e);
      const clickedBox = mouseLocal.x - chkObj.left < 25;
      
      if (clickedBox) {
        const newCheckedState = !chkObj.isChecked;
        chkObj.isChecked = newCheckedState;
        chkObj.checkmark.set("visible", newCheckedState);
        canvas.renderAll();

        // push previous state for undo (use latest pageData)
        try {
          const prev = JSON.parse(JSON.stringify(pageDataRef.current));
          undoStackRef.current.push(prev);
          redoStackRef.current = [];
        } catch (err) {}

        isUpdatingRef.current = true;
        const updatedElements = (pageDataRef.current.elements || []).map((elem: any) => {
          if (elem.id === (chkObj.elemId || chkObj.id)) {
            return { ...elem, checked: newCheckedState };
          }
          return elem;
        });

        onChange({
          ...pageDataRef.current,
          elements: updatedElements,
        });
        isUpdatingRef.current = false;
      }
    });

    const captureAndPreserveEditViewport = () => {
      captureViewport();
      restoreViewportSoon();
    };

    canvas.on("selection:created", handleSelection);
    canvas.on("selection:updated", handleSelection);
    canvas.on("selection:cleared", () => {
      if (!isUpdatingRef.current) setSelectedElementId(null);
    });
    canvas.on("object:modified", handleModified);
    canvas.on("text:changed", handleTextChanged);
    canvas.on("mouse:dblclick", captureAndPreserveEditViewport);
    canvas.on("text:editing:entered", restoreViewportSoon);
    canvas.on("text:editing:exited", restoreViewportSoon);
    canvas.on("mouse:up", () => {
      canvas.getObjects().forEach((obj: any) => {
        if (obj.cropUndoSaved) obj.cropUndoSaved = false;
      });
    });

    // keyboard shortcuts for undo/redo
    const handleKey = (ev: KeyboardEvent) => {
      const isMac = navigator.platform.toUpperCase().indexOf('MAC') >= 0;
      const mod = isMac ? ev.metaKey : ev.ctrlKey;
      if (mod && ev.key === 'z') {
        ev.preventDefault();
        undo();
      } else if ((mod && ev.key === 'y') || (isMac && ev.shiftKey && ev.key === 'Z')) {
        ev.preventDefault();
        redo();
      }
    };
    window.addEventListener('keydown', handleKey);

    return () => {
      canvas.off("selection:created", handleSelection);
      canvas.off("selection:updated", handleSelection);
      canvas.off("selection:cleared");
      canvas.off("object:modified", handleModified);
      canvas.off("text:changed", handleTextChanged);
      canvas.off("mouse:dblclick", captureAndPreserveEditViewport);
      canvas.off("text:editing:entered", restoreViewportSoon);
      canvas.off("text:editing:exited", restoreViewportSoon);
      canvas.off("mouse:up");
      window.removeEventListener('keydown', handleKey as any);
      try { if ((window as any).__APP_FABRIC_CANVAS === canvas) (window as any).__APP_FABRIC_CANVAS = null; } catch(e) {}
      canvas.dispose();
      fabricCanvasRef.current = null;
    };
  }, [pageData.width, pageData.height]); // Re-initialize only on dimension shifts

  // Undo / Redo helpers
  const restorePageData = (snapshot: any) => {
    if (!snapshot) return;
    isUpdatingRef.current = true;
    try {
      onChange(snapshot);
    } finally {
      isUpdatingRef.current = false;
    }
  };

  const undo = () => {
    if (!undoStackRef.current.length) return;
    const prev = undoStackRef.current.pop();
    try {
      const current = JSON.parse(JSON.stringify(pageData));
      redoStackRef.current.push(current);
    } catch (e) {}
    restorePageData(prev);
  };

  const redo = () => {
    if (!redoStackRef.current.length) return;
    const next = redoStackRef.current.pop();
    try {
      const current = JSON.parse(JSON.stringify(pageData));
      undoStackRef.current.push(current);
    } catch (e) {}
    restorePageData(next);
  };

  // expose undo/redo for external use (devtools)
  useEffect(() => {
    try {
      (window as any).__APP_UNDO = undo;
      (window as any).__APP_REDO = redo;
      (window as any).__APP_GENERATE_GRAPH = handleGenerateGraph;
    } catch (e) {}
  }, []);

  // keep a ref to the latest pageData so event handlers don't capture stale closures
  useEffect(() => {
    pageDataRef.current = pageData;
  }, [pageData]);

  // 2. Synchronize external modifications (e.g. from properties panel) WITHOUT reloading canvas
  useEffect(() => {
    const canvas = fabricCanvasRef.current;
    if (!canvas || !pageData) return;

    if (isUpdatingRef.current) return;
    isUpdatingRef.current = true;

    const elements = pageData.elements || [];
    const fabricObjects = canvas.getObjects();

    // Remove old objects (match by elemId or id)
    const elementIds = new Set(elements.map((el: any) => el.id));
    fabricObjects.forEach((obj: any) => {
      const oid = (obj as any).elemId || (obj as any).id;
      if (oid && !elementIds.has(oid)) {
        canvas.remove(obj);
      }
    });

    // Add or update objects
    elements.forEach((elem: any) => {
      const bbox = elem.bbox || [0, 0, 100, 100];
      const x0 = bbox[0];
      const y0 = bbox[1];
      const w = bbox[2] - x0;
      const h = bbox[3] - y0;

      const existingObj = canvas.getObjects().find((obj: any) => ((obj as any).elemId === elem.id) || ((obj as any).id === elem.id));

      if (existingObj) {
        let needsRender = false;

        // Position changes
        if (Math.abs((existingObj.left || 0) - x0) > 1 || Math.abs((existingObj.top || 0) - y0) > 1 ||
            Math.abs(((existingObj.width || 0) * (existingObj.scaleX || 1)) - w) > 2 ||
            Math.abs(((existingObj.height || 0) * (existingObj.scaleY || 1)) - h) > 2) {
          const tentLeft = x0;
          const tentTop = y0;
          const tentRight = x0 + Math.max(8, w);
          const tentBottom = y0 + Math.max(8, h);
          const [rl, rt, rr, rb] = snapBBox([tentLeft, tentTop, tentRight, tentBottom]);

          if ((elem.type === "image" || elem.type === "chart") && (existingObj as any).type === "image") {
            existingObj.set({
              left: rl,
              top: rt,
              scaleX: Math.max(8, rr - rl) / Math.max(1, existingObj.width || 1),
              scaleY: Math.max(8, rb - rt) / Math.max(1, existingObj.height || 1),
            });
          } else {
            existingObj.set({
              left: rl,
              top: rt,
              scaleX: 1,
              scaleY: 1,
              width: Math.max(8, rr - rl),
              height: Math.max(8, rb - rt),
            });
          }
          needsRender = true;
        }

        // Specific element property updates
        if (elem.type === "paragraph") {
          const styles = elem.styles || {};
          const familyLower = (styles.font_family || "").toLowerCase();
          const isBold = styles.font_weight === "bold" || familyLower.includes("bold");
          const isItalic = familyLower.includes("italic") || familyLower.includes("oblique");
          
          const textObj = existingObj as fabric.Textbox;
          if (textObj.text !== elem.content ||
              textObj.fontSize !== styles.font_size ||
              textObj.fontFamily !== styles.font_family ||
              textObj.fontWeight !== (isBold ? "bold" : "normal") ||
              textObj.fontStyle !== (isItalic ? "italic" : "normal") ||
              textObj.fill !== styles.color ||
              textObj.textAlign !== styles.align) {
            
            textObj.set({
              text: elem.content,
              fontSize: fittedFontSize(elem, w > 5 ? w : 100, h > 5 ? h : 14),
              fontFamily: styles.font_family || "Arial",
              fontWeight: isBold ? "bold" : "normal",
              fontStyle: isItalic ? "italic" : "normal",
              fill: styles.color || "#1e293b",
              textAlign: styles.align || "left",
            });
            needsRender = true;
          }
        } else if (elem.type === "checkbox") {
          const group = existingObj as any;
          if (group.isChecked !== elem.checked) {
            group.isChecked = elem.checked;
            group.checkmark.set("visible", elem.checked);
            needsRender = true;
          }
          if (group.labelText && group.labelText.text !== elem.label) {
            group.labelText.set("text", elem.label || "");
            needsRender = true;
          }
        } else if (elem.type === "table") {
          const group = existingObj as any;
          if (JSON.stringify(group.cellsData) !== JSON.stringify(elem.cells)) {
            canvas.remove(existingObj);
            createTableObject(canvas, elem, x0, y0, w, h);
            needsRender = true;
          }
        } else if (elem.type === "image" || elem.type === "chart") {
          const currentUrl = (existingObj as any).imageUrl;
          const currentCrop = JSON.stringify((existingObj as any).imageCrop || {});
          const nextCrop = JSON.stringify(elem.crop || {});
          if (elem.type === "image" && elem.image_url && currentUrl === elem.image_url && currentCrop !== nextCrop && (existingObj as any).type === "image") {
            applyImageCropToObject(existingObj as fabric.Image, elem);
            needsRender = true;
          } else if (elem.image_url && (currentUrl !== elem.image_url || currentCrop !== nextCrop)) {
            const wasActive = selectedElementId === elem.id;
            canvas.remove(existingObj);
            createSingleObject(canvas, elem, snapToGrid(x0), snapToGrid(y0), snapToGrid(w), snapToGrid(h));
            if (wasActive) {
              window.setTimeout(() => setSelectedElementId(elem.id), 0);
            }
            needsRender = true;
          }
        }

        if (needsRender) {
          existingObj.setCoords();
        }
      } else {
        createSingleObject(canvas, elem, snapToGrid(x0), snapToGrid(y0), snapToGrid(w), snapToGrid(h));
      }
    });

    canvas.renderAll();
    isUpdatingRef.current = false;
  }, [pageData.elements]);

  // Synchronize visual active selection outline
  useEffect(() => {
    const canvas = fabricCanvasRef.current;
    if (!canvas || !selectedElementId) return;

    const activeObj = canvas.getActiveObject();
    if (activeObj && ((activeObj as any).elemId || (activeObj as any).id) === selectedElementId) return;

    const objects = canvas.getObjects();
    const targetObj = objects.find((obj) => ((obj as any).elemId || (obj as any).id) === selectedElementId);
    if (targetObj) {
      canvas.setActiveObject(targetObj);
      canvas.renderAll();
    }
  }, [selectedElementId]);

  return <canvas ref={canvasRef} style={{ border: "1px solid #cbd5e1" }} />;
};

export default LayoutEditor;
