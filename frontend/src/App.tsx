import React, { useState, useEffect, useRef } from "react";
import axios from "axios";
import { 
  Upload, FileText, Cpu, Sparkles, Download, 
  ZoomIn, ZoomOut, CheckSquare, Grid, Type 
} from "lucide-react";
import DualViewer from "./components/DualViewer";
import PropertyToolbar from "./components/PropertyToolbar";

const API_BASE_URL = (import.meta as any).env?.VITE_API_BASE_URL || "http://localhost:8000";

interface TaskStatus {
  status: "pending" | "processing" | "completed" | "failed";
  pages: number;
  progress: number;
  filename: string;
}

interface HardwareStatus {
  device: string;
  device_name: string;
  vram_gb: number;
  cuda_available: boolean;
}

const App: React.FC = () => {
  // Application state
  const [taskId, setTaskId] = useState<string | null>(null);
  const [taskStatus, setTaskStatus] = useState<TaskStatus | null>(null);
  const [hardware, setHardware] = useState<HardwareStatus | null>(null);
  
  const [pagesData, setPagesData] = useState<any[]>([]);
  const [activePageIndex, setActivePageIndex] = useState<number>(0);
  const [zoom, setZoom] = useState<number>(1.0);
  const [selectedElementId, setSelectedElementId] = useState<string | null>(null);
  const [sidebarWidth, setSidebarWidth] = useState<number>(140);
  const sidebarDraggingRef = useRef<boolean>(false);
  
  // UI toggles
  const [isUploading, setIsUploading] = useState<boolean>(false);
  const [uploadProgress, setUploadProgress] = useState<number>(0);
  const [exportDropdownOpen, setExportDropdownOpen] = useState<boolean>(false);

  // Fetch local hardware stats on startup
  useEffect(() => {
    axios.get(`${API_BASE_URL}/api/hardware`)
      .then((res) => setHardware(res.data))
      .catch((err) => console.error("Hardware query failed:", err));
  }, []);

  // Debugging helper: expose current pages data to window for inspection
  useEffect(() => {
    try {
      (window as any).__APP_PAGES = pagesData;
    } catch (e) {
      /* ignore */
    }
  }, [pagesData]);

  // Debug: load a pre-processed task when ?debug_task=<id> is provided in the URL
  useEffect(() => {
    try {
      const params = new URLSearchParams(window.location.search);
      const debugTask = params.get("debug_task");
      if (debugTask) {
        axios.get(`${API_BASE_URL}/api/status/${debugTask}`)
          .then((res) => {
            const statusData: TaskStatus = res.data;
            if (statusData.status === "completed") {
              setTaskId(debugTask);
              loadDocumentPages(debugTask, statusData.pages);
            } else {
              console.warn("debug_task not completed on backend:", statusData.status);
            }
          })
          .catch(() => {
            // Fallback: try loading page 0 directly if status lookup fails
            axios.get(`${API_BASE_URL}/api/page-data/${debugTask}/0`)
              .then((r) => {
                setTaskId(debugTask);
                setPagesData([sanitizePageElements(ensureImageUrls(normalizePageCoordinates(r.data)))]);
                setActivePageIndex(0);
              })
              .catch((err) => console.error("Failed to load debug task page data:", err));
          });
      }
    } catch (e) {
      console.error(e);
    }
  }, []);
  // Load all pages JSON details
  const loadDocumentPages = async (tid: string, totalPages: number) => {
    try {
      const pagePromises = [];
         for (let p = 0; p < totalPages; p++) {
           pagePromises.push(axios.get(`${API_BASE_URL}/api/orig-page-data/${tid}/${p}`));
         }
      const responses = await Promise.all(pagePromises);
      let dataList = responses.map((res) => sanitizePageElements(ensureImageUrls(normalizePageCoordinates(res.data))));

      // Merge image cache entries (coordinates + filenames) into page elements
      try {
        const cacheResp = await axios.get(`${API_BASE_URL}/api/image-cache/${tid}`);
        const cache = cacheResp.data || {};

        dataList = dataList.map((page, pidx) => {
          const pageKey = String(pidx);
          const entries = cache[pageKey] || [];
          const elems = Array.isArray(page.elements) ? [...page.elements] : [];

          entries.forEach((ent: any) => {
            // Try to find existing element by id
            let existing = elems.find((el: any) => el.id === ent.id || el.image_filename === ent.file);
            const bbox_pts = ent.bbox_pts || null;

            if (existing) {
              // update bbox if provided
              if (bbox_pts && Array.isArray(bbox_pts) && bbox_pts.length === 4) {
                existing.bbox = bbox_pts;
              }
              existing.image_filename = ent.file;
              existing.image_url = `${API_BASE_URL}/api/task-image/${tid}/${pidx}/${ent.file}`;
            } else {
              // create a new image element entry
              const newEl: any = {
                id: ent.id || `image_${Math.random().toString(36).slice(2,9)}`,
                type: 'image',
                bbox: bbox_pts || ent.bbox_px || [0,0,0,0],
                image_filename: ent.file,
                image_url: `${API_BASE_URL}/api/task-image/${tid}/${pidx}/${ent.file}`
              };
              elems.push(newEl);
            }
          });

          return sanitizePageElements({ ...page, elements: elems });
        });
      } catch (err) {
        // ignore cache merge failures, continue with original pages
        console.warn("Failed to fetch/merge image cache:", err);
      }

      setPagesData(dataList);
      setActivePageIndex(0);
      setIsUploading(false);
    } catch (err) {
      console.error("Error loading document page details:", err);
      alert("Failed to retrieve parsed document details.");
      setIsUploading(false);
    }
  };

  // Normalize page coordinate system so very-small widths (likely inches) are scaled
  const normalizePageCoordinates = (page: any) => {
    if (!page) return page;
    const w = page.width || 0;
    if (w > 0 && w < 50) {
      const factor = 72; // convert inches/units to points/pixels approx
      const scaleBBox = (bbox: any) => bbox && bbox.length === 4 ? [bbox[0] * factor, bbox[1] * factor, bbox[2] * factor, bbox[3] * factor] : bbox;
      const np: any = { ...page, width: (page.width || 0) * factor, height: (page.height || 0) * factor };
      np.elements = (page.elements || []).map((el: any) => {
        const ne = { ...el };
        ne.bbox = scaleBBox(el.bbox);
        // Ensure any image element URLs point to the backend API host
        if (ne.type === 'image' && ne.image_url && typeof ne.image_url === 'string') {
          if (ne.image_url.startsWith('/api/')) {
            ne.image_url = `${API_BASE_URL}${ne.image_url}`;
          }
        }
        if (el.type === 'table' && Array.isArray(el.cells)) {
          ne.cells = el.cells.map((c: any) => ({ ...c, bbox: scaleBBox(c.bbox) }));
        }
        return ne;
      });
      return np;
    }
    return page;
  };

  // Ensure image URLs are absolute to the backend for pages that don't need scaling
  const ensureImageUrls = (page: any) => {
    if (!page || !Array.isArray(page.elements)) return page;
    const elems = page.elements.map((el: any) => {
      if (el && el.type === 'image' && el.image_url && typeof el.image_url === 'string' && el.image_url.startsWith('/api/')) {
        return { ...el, image_url: `${API_BASE_URL}${el.image_url}` };
      }
      return el;
    });
    return { ...page, elements: elems };
  };

  const sanitizePageElements = (page: any) => {
    if (!page || !Array.isArray(page.elements)) return page;

    const elements = page.elements.filter((el: any) => {
      const isPlaceholderImage =
        el?.type === "image" &&
        typeof el.image_url === "string" &&
        el.image_url.includes("/api/placeholder-img/");
      if (isPlaceholderImage) return false;

      const isEmptyAutoCheckbox =
        el?.type === "checkbox" &&
        String(el.label || "").trim() === "" &&
        String(el.id || "").startsWith("check_");
      if (isEmptyAutoCheckbox) return false;

      const isEmptyAutoTable =
        el?.type === "table" &&
        el.detection === "ruling-lines" &&
        !(el.cells || []).some((cell: any) => String(cell.content || "").trim());
      if (isEmptyAutoTable) return false;

      return true;
    });

    return { ...page, elements };
  };

  // Poll task status while processing
  useEffect(() => {
    if (!taskId) return;

    const interval = setInterval(() => {
      axios.get(`${API_BASE_URL}/api/status/${taskId}`)
        .then((res) => {
          const statusData: TaskStatus = res.data;
          setTaskStatus(statusData);

          if (statusData.status === "completed") {
            clearInterval(interval);
            loadDocumentPages(taskId, statusData.pages);
          } else if (statusData.status === "failed") {
            clearInterval(interval);
            alert("Local OCR processing failed. Check backend logs.");
            setIsUploading(false);
          }
        })
        .catch((err) => {
          console.error("Polling status error:", err);
          clearInterval(interval);
        });
    }, 1500);

    return () => clearInterval(interval);
  }, [taskId]);

  // Upload file handler
  const handleFileUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const fileList = e.target.files;
    if (!fileList || fileList.length === 0) return;
    
    const file = fileList[0];
    const formData = new FormData();
    formData.append("file", file);

    setIsUploading(true);
    setTaskId(null);
    setTaskStatus(null);
    setPagesData([]);
    setUploadProgress(10); // initial start

    try {
      const res = await axios.post(`${API_BASE_URL}/api/upload`, formData, {
        headers: { "Content-Type": "multipart/form-data" }
      });
      setTaskId(res.data.task_id);
    } catch (err) {
      console.error("File upload error:", err);
      alert("Failed to connect to local server or send file.");
      setIsUploading(false);
    }
  };

  // Page level elements change handler
  const handlePageChange = (updatedPageData: any) => {
    setPagesData((prevPages) => {
      const updatedPages = [...prevPages];
      updatedPages[activePageIndex] = updatedPageData;
      return updatedPages;
    });
  };

  // Element Deletion handler
  const handleDeleteElement = (elemId: string) => {
    const currentPage = pagesData[activePageIndex];
    if (!currentPage) return;

    const filteredElements = (currentPage.elements || []).filter((el: any) => el.id !== elemId);
    handlePageChange({
      ...currentPage,
      elements: filteredElements,
    });
    setSelectedElementId(null);
  };

  const readImageFile = (file: File) => {
    return new Promise<{ dataUrl: string; width: number; height: number }>((resolve, reject) => {
      const reader = new FileReader();
      reader.onerror = () => reject(new Error("Unable to read image file."));
      reader.onload = () => {
        const dataUrl = String(reader.result || "");
        const img = new Image();
        img.onload = () => resolve({
          dataUrl,
          width: img.naturalWidth || img.width || 1,
          height: img.naturalHeight || img.height || 1,
        });
        img.onerror = () => reject(new Error("Unable to load image file."));
        img.src = dataUrl;
      };
      reader.readAsDataURL(file);
    });
  };

  const createInsertedImageElement = (
    file: File,
    imageData: { dataUrl: string; width: number; height: number },
    page: any,
    pageIndex: number
  ) => {
    const pw = page.width || 595.0;
    const ph = page.height || 842.0;
    const maxW = pw * 0.5;
    const maxH = ph * 0.35;
    const imageRatio = imageData.width / Math.max(1, imageData.height);
    let width = maxW;
    let height = width / imageRatio;

    if (height > maxH) {
      height = maxH;
      width = height * imageRatio;
    }

    width = Math.max(80, Math.min(width, pw - 48));
    height = Math.max(80, Math.min(height, ph - 48));

    const left = Math.max(24, (pw - width) / 2);
    const top = Math.max(24, (ph - height) / 2);

    return {
      id: `image_${Date.now()}_${pageIndex}_${Math.random().toString(36).slice(2, 7)}`,
      type: "image",
      bbox: [left, top, left + width, top + height],
      image_url: imageData.dataUrl,
      image_filename: file.name,
      image_role: "inserted-image",
      natural_width: imageData.width,
      natural_height: imageData.height,
      crop: { left: 0, top: 0, right: 0, bottom: 0 },
      fit: "stretch",
    };
  };

  const handleInsertImage = async (file: File, target: "current" | "all" = "current") => {
    if (!file || pagesData.length === 0) return;

    try {
      const imageData = await readImageFile(file);
      let firstInsertedId: string | null = null;

      setPagesData((prevPages) => prevPages.map((page, idx) => {
        if (target === "current" && idx !== activePageIndex) return page;
        const newElement = createInsertedImageElement(file, imageData, page, idx);
        if (!firstInsertedId && idx === activePageIndex) firstInsertedId = newElement.id;
        return {
          ...page,
          elements: [...(page.elements || []), newElement],
        };
      }));

      if (target === "current") {
        window.setTimeout(() => setSelectedElementId(firstInsertedId), 0);
      } else {
        window.setTimeout(() => setSelectedElementId(firstInsertedId), 0);
      }
    } catch (err) {
      console.error("Image insert error:", err);
      alert("Failed to insert image.");
    }
  };

  // Insert elements handlers
  const handleAddElement = (type: "paragraph" | "checkbox" | "table") => {
    const currentPage = pagesData[activePageIndex];
    if (!currentPage) return;

    const id = `${type}_${Math.random().toString(36).substr(2, 6)}`;
    let newElement: any;
    // Use page coordinate system (currentPage.width/height) so new elements align correctly
    const pw = currentPage.width || 595.0;
    const ph = currentPage.height || 842.0;

    if (type === "paragraph") {
      const x0 = pw * 0.08;
      const y0 = ph * 0.08;
      const x1 = pw * 0.72;
      const y1 = ph * 0.18;
      newElement = {
        id,
        type: "paragraph",
        bbox: [x0, y0, x1, y1],
        content: "Double-click this block to type text...",
        styles: {
          font_family: "Arial",
          font_size: 12.0,
          font_weight: "normal",
          color: "#1e293b",
          align: "left",
          line_height: 1.2
        }
      };
    } else if (type === "checkbox") {
      const x0 = pw * 0.08;
      const y0 = ph * 0.22;
      const x1 = pw * 0.22;
      const y1 = ph * 0.26;
      newElement = {
        id,
        type: "checkbox",
        bbox: [x0, y0, x1, y1],
        checked: false,
        label: "Editable Checkbox Item"
      };
    } else if (type === "table") {
      const x0 = pw * 0.08;
      const y0 = ph * 0.28;
      const x1 = pw * 0.72;
      const y1 = ph * 0.5;
      const midX = (x0 + x1) / 2;
      const midY = (y0 + y1) / 2;
      newElement = {
        id,
        type: "table",
        bbox: [x0, y0, x1, y1],
        rows: 2,
        cols: 2,
        cells: [
          { row: 0, col: 0, rowspan: 1, colspan: 1, bbox: [x0, y0, midX, midY], content: "Cell A" },
          { row: 0, col: 1, rowspan: 1, colspan: 1, bbox: [midX, y0, x1, midY], content: "Cell B" },
          { row: 1, col: 0, rowspan: 1, colspan: 1, bbox: [x0, midY, midX, y1], content: "Cell C" },
          { row: 1, col: 1, rowspan: 1, colspan: 1, bbox: [midX, midY, x1, y1], content: "Cell D" },
        ]
      };
    }

    handlePageChange({
      ...currentPage,
      elements: [...(currentPage.elements || []), newElement]
    });
  };

  // Run AI layout repair handler
  const handleLayoutRepair = async () => {
    const currentPage = pagesData[activePageIndex];
    if (!currentPage) return;

    try {
      const res = await axios.post(`${API_BASE_URL}/api/repair`, {
        elements: currentPage.elements,
        width: currentPage.width,
        height: currentPage.height
      });
      handlePageChange({
        ...currentPage,
        elements: res.data.elements
      });
      alert("AI Layout Repair completed locally!");
    } catch (err) {
      console.error("Layout repair error:", err);
      alert("Failed to repair layout.");
    }
  };

  // Export document handler
  const handleExport = async (format: "pdf" | "docx" | "html" | "json") => {
    if (pagesData.length === 0) return;
    setExportDropdownOpen(false);

    try {
      const res = await axios.post(
        `${API_BASE_URL}/api/export`,
        { format, pages: pagesData.map(sanitizePageElements), task_id: taskId },
        { responseType: "blob" }
      );
      
      // Trigger browser download stream
      const blob = new Blob([res.data]);
      const url = window.URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.setAttribute("download", `reconstructed_document.${format}`);
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
    } catch (err) {
      console.error("Export failed:", err);
      alert("Local compilation export failed.");
    }
  };

  const currentOriginalImage = taskId 
    ? `${API_BASE_URL}/api/page-image/${taskId}/${activePageIndex}` 
    : null;

  // Sidebar resize handlers
  const startSidebarDrag = (e: React.MouseEvent) => {
    sidebarDraggingRef.current = true;
    e.preventDefault();
  };

  useEffect(() => {
    const onMove = (e: MouseEvent) => {
      if (!sidebarDraggingRef.current) return;
      const container = document.querySelector(".workspace-grid") as HTMLElement | null;
      if (!container) return;
      const rect = container.getBoundingClientRect();
      const x = e.clientX - rect.left;
      const clamped = Math.max(80, Math.min(360, x));
      setSidebarWidth(clamped);
    };
    const onUp = () => { sidebarDraggingRef.current = false; };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
    return () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
  }, []);

  return (
    <div className="app-container">
      {/* Top Header Navbar */}
      <header className="app-header glass-panel">
        <div className="logo-section">
          <div className="logo-icon">
            <Sparkles size={18} color="#fff" />
          </div>
          <span className="logo-text">Chandra OCR Editor</span>
        </div>

        {/* Toolbar Controls */}
        <div className="toolbar-actions">
          {/* Zoom controls */}
          <div style={{ display: "flex", alignItems: "center", gap: "4px", marginRight: "16px" }}>
            <button className="btn btn-icon" style={{ width: "32px", height: "32px" }} onClick={() => setZoom(Math.max(0.5, zoom - 0.1))}>
              <ZoomOut size={14} />
            </button>
            <span style={{ fontSize: "12px", width: "40px", textAlign: "center", color: "var(--text-secondary)" }}>
              {Math.round(zoom * 100)}%
            </span>
            <button className="btn btn-icon" style={{ width: "32px", height: "32px" }} onClick={() => setZoom(Math.min(2.0, zoom + 0.1))}>
              <ZoomIn size={14} />
            </button>
          </div>

          {/* Add elements */}
          {pagesData.length > 0 && (
            <div style={{ display: "flex", gap: "6px", marginRight: "16px" }}>
              <button className="btn" onClick={() => handleAddElement("paragraph")}>
                <Type size={14} /> Add Text
              </button>
              <button className="btn" onClick={() => handleAddElement("checkbox")}>
                <CheckSquare size={14} /> Add Checkbox
              </button>
              <button className="btn" onClick={() => handleAddElement("table")}>
                <Grid size={14} /> Add Table
              </button>
            </div>
          )}

          {/* AI Layout Repair */}
          {pagesData.length > 0 && (
            <button className="btn btn-primary" onClick={handleLayoutRepair}>
              <Cpu size={14} />
              AI Repair
            </button>
          )}

          {/* Export Dropdown */}
          {pagesData.length > 0 && (
            <div style={{ position: "relative" }}>
              <button className="btn" onClick={() => setExportDropdownOpen(!exportDropdownOpen)}>
                <Download size={14} />
                Export As
              </button>
              {exportDropdownOpen && (
                <div 
                  className="glass-panel" 
                  style={{
                    position: "absolute",
                    right: 0,
                    top: "42px",
                    borderRadius: "var(--radius-md)",
                    padding: "6px",
                    display: "flex",
                    flexDirection: "column",
                    gap: "4px",
                    minWidth: "130px",
                    zIndex: 200
                  }}
                >
                  <button className="btn" style={{ width: "100%", justifyContent: "flex-start", border: "none" }} onClick={() => handleExport("pdf")}>PDF Document</button>
                  <button className="btn" style={{ width: "100%", justifyContent: "flex-start", border: "none" }} onClick={() => handleExport("docx")}>Word (DOCX)</button>
                  <button className="btn" style={{ width: "100%", justifyContent: "flex-start", border: "none" }} onClick={() => handleExport("html")}>HTML Page</button>
                  <button className="btn" style={{ width: "100%", justifyContent: "flex-start", border: "none" }} onClick={() => handleExport("json")}>Raw JSON</button>
                </div>
              )}
            </div>
          )}

          {/* Hardware Diagnostic indicator */}
          <div 
            style={{ 
              display: "flex", 
              alignItems: "center", 
              gap: "6px", 
              padding: "6px 12px", 
              borderRadius: "20px", 
              background: "rgba(255,255,255,0.04)",
              fontSize: "11px",
              color: hardware?.cuda_available ? "#10b981" : "var(--text-secondary)"
            }}
          >
            <Cpu size={12} />
            <span>{hardware?.device_name || "CPU Node"}</span>
          </div>
        </div>
      </header>

      {/* Main Workspace Workspace */}
      <div className="workspace-grid">
        {/* Left Side: Document Navigation Sidebar */}
        <aside className="sidebar-panel glass-panel" style={{ width: sidebarWidth }}>
          <div className="sidebar-header">Document Navigation</div>
          
          <div className="page-list-container">
            {pagesData.length > 0 ? (
              pagesData.map((_, idx) => (
                <div 
                  key={idx} 
                  className={`page-thumbnail-item ${activePageIndex === idx ? "active" : ""}`}
                  onClick={() => {
                    setActivePageIndex(idx);
                    setSelectedElementId(null);
                  }}
                >
                  {/* Serves small preview page image */}
                  <img 
                    src={`${API_BASE_URL}/api/page-image/${taskId}/${idx}`} 
                    alt={`Page ${idx + 1}`} 
                    style={{ width: "100%", height: "100%", objectFit: "contain" }}
                  />
                  <span className="page-badge">Page {idx + 1}</span>
                </div>
              ))
            ) : (
              <div 
                style={{ 
                  display: "flex", 
                  flexDirection: "column", 
                  alignItems: "center", 
                  gap: "12px", 
                  padding: "40px 0",
                  textAlign: "center",
                  color: "var(--text-muted)",
                  fontSize: "12px"
                }}
              >
                <FileText size={24} />
                <span>No active document pages loaded</span>
              </div>
            )}
          </div>
          
          <div style={{ padding: "16px", marginTop: "auto", borderTop: "1px solid var(--border-light)" }}>
            <label className="btn btn-primary" style={{ width: "100%", cursor: "pointer" }}>
              <Upload size={14} />
              Upload Document
              <input type="file" accept="application/pdf,image/*" style={{ display: "none" }} onChange={handleFileUpload} />
            </label>
          </div>
        </aside>

        {/* Sidebar resize handle */}
        <div onMouseDown={startSidebarDrag} role="separator" style={{ width: 6, cursor: "col-resize", background: "transparent" }} />

        {/* Center: Dual comparison panels scroll area */}
        <div style={{ flex: 1, display: "flex", minWidth: 0 }}>
          <DualViewer
            originalImageUrl={currentOriginalImage}
            pageData={pagesData[activePageIndex]}
            zoom={zoom}
            onPageDataChange={handlePageChange}
            selectedElementId={selectedElementId}
            setSelectedElementId={setSelectedElementId}
          />
        </div>

        {/* Right Side: Context formatting properties panel */}
        <PropertyToolbar
          pageData={pagesData[activePageIndex]}
          onChange={handlePageChange}
          selectedElementId={selectedElementId}
          onDeleteElement={handleDeleteElement}
          onInsertImage={handleInsertImage}
          canInsertImage={pagesData.length > 0}
        />
      </div>

      {/* Upload & Progress Modal Dialog Overlay */}
      {(isUploading || pagesData.length === 0) && (
        <div className="modal-overlay">
          <div className="modal-content glass-panel">
            <h2 style={{ fontSize: "18px", fontWeight: "600" }}>Document OCR Reconstruction</h2>
            
            {isUploading ? (
              <div className="loader-container">
                <div className="spinner"></div>
                <div style={{ textAlign: "center" }}>
                  <p style={{ fontSize: "14px", fontWeight: "500" }}>
                    {taskStatus?.status === "processing" ? "Analyzing Layout..." : "Uploading File..."}
                  </p>
                  <p style={{ fontSize: "11px", color: "var(--text-muted)", marginTop: "4px" }}>
                    {taskStatus?.filename || "Preparing local pipeline"}
                  </p>
                </div>
                
                <div className="progress-bar-bg">
                  <div 
                    className="progress-bar-fill" 
                    style={{ width: `${taskStatus?.progress || uploadProgress}%` }}
                  ></div>
                </div>
                
                <span style={{ fontSize: "11px", color: "var(--text-secondary)" }}>
                  {taskStatus?.progress || uploadProgress}% completed offline
                </span>
              </div>
            ) : (
              <label className="dropzone">
                <Upload size={32} style={{ color: "#6366f1", marginBottom: "12px", display: "inline-block" }} />
                <p style={{ fontSize: "13px", fontWeight: "500" }}>Drag & drop your document here, or click to browse</p>
                <p style={{ fontSize: "10px", color: "var(--text-muted)", marginTop: "6px" }}>Supports PDF, JPG, PNG, TIFF files (processed 100% locally)</p>
                <input type="file" accept="application/pdf,image/*" style={{ display: "none" }} onChange={handleFileUpload} />
              </label>
            )}
          </div>
        </div>
      )}
    </div>
  );
};

export default App;
