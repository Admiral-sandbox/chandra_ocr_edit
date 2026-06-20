import React, { useRef, useEffect, useState } from "react";
import LayoutEditor from "./LayoutEditor";

interface DualViewerProps {
  originalImageUrl: string | null;
  pageData: any;
  zoom: number;
  onPageDataChange: (newData: any) => void;
  selectedElementId: string | null;
  setSelectedElementId: (id: string | null) => void;
}

const DualViewer: React.FC<DualViewerProps> = ({
  originalImageUrl,
  pageData,
  zoom,
  onPageDataChange,
  selectedElementId,
  setSelectedElementId,
}) => {
  const [leftWidthPct, setLeftWidthPct] = useState<number>(50);
  const leftScrollRef = useRef<HTMLDivElement>(null);
  const rightScrollRef = useRef<HTMLDivElement>(null);
  const activeScrollerRef = useRef<"left" | "right" | null>(null);
  const draggingRef = useRef<boolean>(false);

  // Synchronized Scrolling Logic
  useEffect(() => {
    const leftDiv = leftScrollRef.current;
    const rightDiv = rightScrollRef.current;

    if (!leftDiv || !rightDiv) return;

    const handleLeftScroll = () => {
      if (activeScrollerRef.current !== "left") return;
      rightDiv.scrollTop = leftDiv.scrollTop;
      rightDiv.scrollLeft = leftDiv.scrollLeft;
    };

    const handleRightScroll = () => {
      if (activeScrollerRef.current !== "right") return;
      leftDiv.scrollTop = rightDiv.scrollTop;
      leftDiv.scrollLeft = rightDiv.scrollLeft;
    };

    leftDiv.addEventListener("scroll", handleLeftScroll, { passive: true });
    rightDiv.addEventListener("scroll", handleRightScroll, { passive: true });

    return () => {
      leftDiv.removeEventListener("scroll", handleLeftScroll);
      rightDiv.removeEventListener("scroll", handleRightScroll);
    };
  }, []);

  // Determine which side is scrolling based on mouse pointer hover
  const handleMouseEnter = (side: "left" | "right") => {
    activeScrollerRef.current = side;
  };

  const handleMouseLeave = () => {
    activeScrollerRef.current = null;
  };

  const startDrag = (e: React.MouseEvent) => {
    draggingRef.current = true;
    e.preventDefault();
  };

  useEffect(() => {
    const onMove = (e: MouseEvent) => {
      if (!draggingRef.current) return;
      const container = document.querySelector(".dual-viewer-container") as HTMLElement | null;
      if (!container) return;
      const rect = container.getBoundingClientRect();
      const x = e.clientX - rect.left;
      const pct = Math.round((x / rect.width) * 100);
      if (pct < 20) return setLeftWidthPct(20);
      if (pct > 80) return setLeftWidthPct(80);
      setLeftWidthPct(pct);
    };

    const onUp = () => {
      draggingRef.current = false;
    };

    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
    return () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
  }, []);

  const adjustLeft = (delta: number) => {
    setLeftWidthPct((p) => Math.max(20, Math.min(80, p + delta)));
  };

  const pageWidth = pageData?.width || 595.0;
  const pageHeight = pageData?.height || 842.0;

  useEffect(() => {
    activeScrollerRef.current = null;
    const centerScroll = (panel: HTMLDivElement) => {
      panel.scrollTop = 0;
      panel.scrollLeft = Math.max(0, (panel.scrollWidth - panel.clientWidth) / 2);
    };

    const resetScroll = () => {
      if (leftScrollRef.current) {
        centerScroll(leftScrollRef.current);
      }
      if (rightScrollRef.current) {
        centerScroll(rightScrollRef.current);
      }
    };

    resetScroll();
    window.requestAnimationFrame(resetScroll);
    window.setTimeout(resetScroll, 50);
  }, [originalImageUrl, pageWidth, pageHeight]);

  return (
    <div className="dual-viewer-container" style={{ display: "flex", gap: "8px", alignItems: "stretch" }}>
      {/* Left Panel: Original Document */}
      <div className="viewer-panel" style={{ flexBasis: `${leftWidthPct}%`, flexGrow: 0, display: "flex", flexDirection: "column" }}>
        <div className="panel-header" style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
            <span>Original Document</span>
            <button onClick={() => adjustLeft(-10)} style={{ padding: "2px 6px" }} aria-label="shrink-left">-</button>
            <button onClick={() => adjustLeft(10)} style={{ padding: "2px 6px" }} aria-label="grow-left">+</button>
          </div>
          <span className="page-badge">Static View</span>
        </div>
        <div
          className="panel-scroll-area"
          ref={leftScrollRef}
          onMouseEnter={() => handleMouseEnter("left")}
          onMouseLeave={handleMouseLeave}
          style={{ overflow: "auto", flex: 1 }}
        >
          {originalImageUrl ? (
            <div
              className="original-image-view"
              style={{
                width: `${pageWidth}px`,
                height: `${pageHeight}px`,
                transform: `scale(${zoom})`,
                flexShrink: 0,
              }}
            >
              <img
                src={originalImageUrl}
                alt="Original document page"
                draggable={false}
                style={{
                  width: "100%",
                  height: "100%",
                  display: "block",
                  objectFit: "contain",
                  background: "#ffffff",
                }}
              />
            </div>
          ) : (
            <div style={{ color: "var(--text-muted)", fontSize: "13px" }}>
              Upload a document to view
            </div>
          )}
        </div>
      </div>
      {/* Splitter */}
      <div
        role="separator"
        onMouseDown={startDrag}
        style={{ width: "8px", cursor: "col-resize", display: "flex", alignItems: "stretch" }}
      >
        <div style={{ width: "2px", background: "#e2e8f0", margin: "auto 3px" }} />
      </div>

      {/* Right Panel: Reconstructed & Editable Document */}
      <div className="viewer-panel" style={{ flexBasis: `${100 - leftWidthPct}%`, flexGrow: 0, display: "flex", flexDirection: "column" }}>
        <div className="panel-header" style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
            <span>Reconstructed Editable Copy</span>
            <button onClick={() => adjustLeft(-10)} style={{ padding: "2px 6px" }} aria-label="shrink-right">-</button>
            <button onClick={() => adjustLeft(10)} style={{ padding: "2px 6px" }} aria-label="grow-right">+</button>
          </div>
          <span className="page-badge" style={{ background: "#4f46e5" }}>
            Local Edit Mode
          </span>
        </div>
        <div
          className="panel-scroll-area"
          ref={rightScrollRef}
          onMouseEnter={() => handleMouseEnter("right")}
          onMouseLeave={handleMouseLeave}
          style={{ overflow: "auto", flex: 1 }}
        >
          {pageData ? (
            <div
              className="editor-canvas-wrapper"
              style={{
                width: `${pageWidth}px`,
                height: `${pageHeight}px`,
                transform: `scale(${zoom})`,
                flexShrink: 0,
              }}
            >
              <LayoutEditor
                pageData={pageData}
                onChange={onPageDataChange}
                selectedElementId={selectedElementId}
                setSelectedElementId={setSelectedElementId}
              />
            </div>
          ) : (
            <div style={{ color: "var(--text-muted)", fontSize: "13px" }}>
              Awaiting document data processing
            </div>
          )}
        </div>
      </div>
    </div>
  );
};

export default DualViewer;
