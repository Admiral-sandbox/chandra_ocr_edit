import React from "react";
import { AlignLeft, AlignCenter, AlignRight, AlignJustify, Bold, Italic, Trash2, Plus, Minus, ImagePlus, RotateCcw } from "lucide-react";

interface PropertyToolbarProps {
  pageData: any;
  onChange: (newData: any) => void;
  selectedElementId: string | null;
  onDeleteElement: (id: string) => void;
  onInsertImage: (file: File, target?: "current" | "all") => void;
  canInsertImage: boolean;
}

const PropertyToolbar: React.FC<PropertyToolbarProps> = ({
  pageData,
  onChange,
  selectedElementId,
  onDeleteElement,
  onInsertImage,
  canInsertImage,
}) => {
  const elements = pageData?.elements || [];
  const selectedElem = elements.find((el: any) => el.id === selectedElementId);

  const insertImageControl = (
    <div className="property-group">
      <h3 className="property-label">Insert Image</h3>
      <label className={`btn ${canInsertImage ? "" : "btn-disabled"}`} style={{ width: "100%", cursor: canInsertImage ? "pointer" : "not-allowed", justifyContent: "center" }}>
        <ImagePlus size={15} />
        Add Image
        <input
          type="file"
          accept="image/png,image/jpeg,image/jpg,image/tiff,image/webp"
          disabled={!canInsertImage}
          style={{ display: "none" }}
          onChange={(e) => {
            const file = e.target.files?.[0];
            if (file) onInsertImage(file, "current");
            e.currentTarget.value = "";
          }}
        />
      </label>
      <label className={`btn ${canInsertImage ? "" : "btn-disabled"}`} style={{ width: "100%", cursor: canInsertImage ? "pointer" : "not-allowed", justifyContent: "center" }}>
        <ImagePlus size={15} />
        Add To All Pages
        <input
          type="file"
          accept="image/png,image/jpeg,image/jpg,image/tiff,image/webp"
          disabled={!canInsertImage}
          style={{ display: "none" }}
          onChange={(e) => {
            const file = e.target.files?.[0];
            if (file) onInsertImage(file, "all");
            e.currentTarget.value = "";
          }}
        />
      </label>
    </div>
  );

  if (!selectedElem) {
    return (
      <div className="property-panel glass-panel">
        {insertImageControl}
        <h3 className="property-label" style={{ color: "var(--text-muted)", textAlign: "center", padding: "40px 0" }}>
          Select an element to edit properties
        </h3>
      </div>
    );
  }

  // Bounding Box Update Handler
  const handleBboxChange = (idx: number, val: number) => {
    const updatedElements = elements.map((elem: any) => {
      if (elem.id !== selectedElementId) return elem;
      const newBbox = [...elem.bbox];
      newBbox[idx] = val;
      return { ...elem, bbox: newBbox };
    });
    onChange({ ...pageData, elements: updatedElements });
  };

  // Typography Styles Update Handler
  const handleStyleChange = (key: string, val: any) => {
    const updatedElements = elements.map((elem: any) => {
      if (elem.id !== selectedElementId) return elem;
      return {
        ...elem,
        styles: {
          ...(elem.styles || {}),
          [key]: val,
        },
      };
    });
    onChange({ ...pageData, elements: updatedElements });
  };

  // Checkbox Properties Handler
  const handleCheckboxChange = (key: string, val: any) => {
    const updatedElements = elements.map((elem: any) => {
      if (elem.id !== selectedElementId) return elem;
      return { ...elem, [key]: val };
    });
    onChange({ ...pageData, elements: updatedElements });
  };

  const handleImageReplace = (file: File | null) => {
    if (!file || selectedElem.type !== "image") return;
    const reader = new FileReader();
    reader.onload = () => {
      const dataUrl = String(reader.result || "");
      const img = new Image();
      img.onload = () => {
        const updatedElements = elements.map((elem: any) => {
          if (elem.id !== selectedElementId) return elem;
          return {
            ...elem,
            image_url: dataUrl,
            image_path: undefined,
            image_filename: file.name,
            image_role: elem.image_role || "replacement-image",
            natural_width: img.naturalWidth || img.width || elem.natural_width,
            natural_height: img.naturalHeight || img.height || elem.natural_height,
            crop: { left: 0, top: 0, right: 0, bottom: 0 },
          };
        });
        onChange({ ...pageData, elements: updatedElements });
      };
      img.src = dataUrl;
    };
    reader.readAsDataURL(file);
  };

  const resetImageCrop = () => {
    if (selectedElem.type !== "image") return;
    const updatedElements = elements.map((elem: any) => {
      if (elem.id !== selectedElementId) return elem;
      return { ...elem, crop: { left: 0, top: 0, right: 0, bottom: 0 } };
    });
    onChange({ ...pageData, elements: updatedElements });
  };

  // Table Structure Modifiers (Add/Remove Row/Col)
  const handleTableStructureChange = (action: "add_row" | "del_row" | "add_col" | "del_col") => {
    if (selectedElem.type !== "table") return;

    const updatedElements = elements.map((elem: any) => {
      if (elem.id !== selectedElementId) return elem;

      let { rows, cols, cells, bbox } = elem;
      const x0 = bbox[0], y0 = bbox[1], x1 = bbox[2], y1 = bbox[3];
      const w = x1 - x0, h = y1 - y0;

      if (action === "add_row") {
        rows += 1;
        const rowHeight = h / (rows - 1 || 1);
        // Add cells for the new row
        for (let c = 0; c < cols; c++) {
          const cy0 = y0 + h;
          const cy1 = cy0 + rowHeight;
          const cx0 = x0 + (c * w) / cols;
          const cx1 = cx0 + w / cols;
          cells.push({
            row: rows - 1,
            col: c,
            rowspan: 1,
            colspan: 1,
            bbox: [cx0, cy0, cx1, cy1],
            content: `New Cell`,
          });
        }
        bbox = [x0, y0, x1, y1 + rowHeight]; // Increase bounding height

      } else if (action === "del_row") {
        if (rows <= 1) return elem;
        rows -= 1;
        const rowHeight = h / (rows + 1);
        cells = cells.filter((c: any) => c.row < rows); // Filter out deleted row cells
        bbox = [x0, y0, x1, y1 - rowHeight]; // Decrease height

      } else if (action === "add_col") {
        cols += 1;
        const colWidth = w / (cols - 1 || 1);
        // Add cells for the new column in each row
        for (let r = 0; r < rows; r++) {
          const cx0 = x0 + w;
          const cx1 = cx0 + colWidth;
          const cy0 = y0 + (r * h) / rows;
          const cy1 = cy0 + h / rows;
          cells.push({
            row: r,
            col: cols - 1,
            rowspan: 1,
            colspan: 1,
            bbox: [cx0, cy0, cx1, cy1],
            content: `New Cell`,
          });
        }
        bbox = [x0, y0, x1 + colWidth, y1]; // Increase bounding width

      } else if (action === "del_col") {
        if (cols <= 1) return elem;
        cols -= 1;
        const colWidth = w / (cols + 1);
        cells = cells.filter((c: any) => c.col < cols); // Filter out deleted column cells
        bbox = [x0, y0, x1 - colWidth, y1]; // Decrease width
      }

      return {
        ...elem,
        rows,
        cols,
        cells,
        bbox,
      };
    });

    onChange({ ...pageData, elements: updatedElements });
  };

  const x0 = Math.round(selectedElem.bbox[0]);
  const y0 = Math.round(selectedElem.bbox[1]);
  const w = Math.round(selectedElem.bbox[2] - selectedElem.bbox[0]);
  const h = Math.round(selectedElem.bbox[3] - selectedElem.bbox[1]);

  return (
    <div className="property-panel glass-panel">
      {insertImageControl}

      {/* 1. Dimension Settings */}
      <div className="property-group">
        <h3 className="property-label">Geometry (px)</h3>
        <div className="property-control-grid">
          <div>
            <label className="property-label" style={{ fontSize: "9px" }}>X Coordinate</label>
            <input
              type="number"
              className="property-input"
              value={x0}
              onChange={(e) => handleBboxChange(0, parseFloat(e.target.value))}
            />
          </div>
          <div>
            <label className="property-label" style={{ fontSize: "9px" }}>Y Coordinate</label>
            <input
              type="number"
              className="property-input"
              value={y0}
              onChange={(e) => handleBboxChange(1, parseFloat(e.target.value))}
            />
          </div>
          <div>
            <label className="property-label" style={{ fontSize: "9px" }}>Width</label>
            <input
              type="number"
              className="property-input"
              value={w}
              onChange={(e) => handleBboxChange(2, x0 + parseFloat(e.target.value))}
            />
          </div>
          <div>
            <label className="property-label" style={{ fontSize: "9px" }}>Height</label>
            <input
              type="number"
              className="property-input"
              value={h}
              onChange={(e) => handleBboxChange(3, y0 + parseFloat(e.target.value))}
            />
          </div>
        </div>
      </div>

      {/* 2. Text Formatting Properties */}
      {selectedElem.type === "paragraph" && (
        <div className="property-group">
          <h3 className="property-label">Typography</h3>
          
          <div style={{ marginBottom: "12px" }}>
            <label className="property-label" style={{ fontSize: "9px" }}>Font Family</label>
            <select
              className="property-select"
              value={selectedElem.styles?.font_family || "Arial"}
              onChange={(e) => handleStyleChange("font_family", e.target.value)}
            >
              <option value="Arial">Arial (Sans-Serif)</option>
              <option value="Times New Roman">Times New Roman (Serif)</option>
              <option value="Courier New">Courier New (Monospace)</option>
              <option value="Helvetica">Helvetica</option>
              <option value="Georgia">Georgia</option>
              <option value="Verdana">Verdana</option>
            </select>
          </div>

          <div className="property-control-grid" style={{ marginBottom: "12px" }}>
            <div>
              <label className="property-label" style={{ fontSize: "9px" }}>Size</label>
              <input
                type="number"
                className="property-input"
                value={selectedElem.styles?.font_size || 11}
                onChange={(e) => handleStyleChange("font_size", parseFloat(e.target.value))}
              />
            </div>
            <div>
              <label className="property-label" style={{ fontSize: "9px" }}>Color</label>
              <input
                type="color"
                className="property-input"
                style={{ height: "36px", padding: "2px", cursor: "pointer" }}
                value={selectedElem.styles?.color || "#1e293b"}
                onChange={(e) => handleStyleChange("color", e.target.value)}
              />
            </div>
          </div>

          {/* Style Controls (Bold, Italic, Align) */}
          <div style={{ display: "flex", gap: "8px", marginBottom: "8px" }}>
            <button
              className={`btn btn-icon ${selectedElem.styles?.font_weight === "bold" ? "btn-primary" : ""}`}
              onClick={() => handleStyleChange("font_weight", selectedElem.styles?.font_weight === "bold" ? "normal" : "bold")}
            >
              <Bold size={16} />
            </button>
            <button
              className="btn btn-icon"
              style={{ fontStyle: "italic" }}
              onClick={() => handleStyleChange("font_style", "italic")}
            >
              <Italic size={16} />
            </button>
          </div>

          <div style={{ display: "flex", gap: "4px" }}>
            {(["left", "center", "right", "justify"] as const).map((align) => (
              <button
                key={align}
                className={`btn btn-icon ${selectedElem.styles?.align === align ? "btn-primary" : ""}`}
                onClick={() => handleStyleChange("align", align)}
              >
                {align === "left" && <AlignLeft size={16} />}
                {align === "center" && <AlignCenter size={16} />}
                {align === "right" && <AlignRight size={16} />}
                {align === "justify" && <AlignJustify size={16} />}
              </button>
            ))}
          </div>
        </div>
      )}

      {/* 3. Checkbox Component Formatting */}
      {selectedElem.type === "checkbox" && (
        <div className="property-group">
          <h3 className="property-label">Checkbox Settings</h3>
          
          <div style={{ display: "flex", alignItems: "center", gap: "10px", margin: "8px 0" }}>
            <input
              type="checkbox"
              id="prop-chk-checked"
              checked={selectedElem.checked || false}
              onChange={(e) => handleCheckboxChange("checked", e.target.checked)}
              style={{ cursor: "pointer", width: "16px", height: "16px" }}
            />
            <label htmlFor="prop-chk-checked" className="property-label" style={{ textTransform: "none", cursor: "pointer" }}>
              Checked State
            </label>
          </div>

          <div>
            <label className="property-label" style={{ fontSize: "9px" }}>Label Text</label>
            <textarea
              className="property-input"
              style={{ minHeight: "60px", resize: "vertical" }}
              value={selectedElem.label || ""}
              onChange={(e) => handleCheckboxChange("label", e.target.value)}
            />
          </div>
        </div>
      )}

      {/* 4. Table Grid Structure Formatting */}
      {selectedElem.type === "table" && (
        <div className="property-group">
          <h3 className="property-label">Table Grid Tools</h3>
          <div style={{ display: "flex", flexDirection: "column", gap: "8px", margin: "8px 0" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <span className="property-label" style={{ textTransform: "none" }}>Rows: {selectedElem.rows}</span>
              <div style={{ display: "flex", gap: "4px" }}>
                <button className="btn btn-icon" style={{ width: "28px", height: "28px" }} onClick={() => handleTableStructureChange("add_row")}>
                  <Plus size={12} />
                </button>
                <button className="btn btn-icon" style={{ width: "28px", height: "28px" }} onClick={() => handleTableStructureChange("del_row")}>
                  <Minus size={12} />
                </button>
              </div>
            </div>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <span className="property-label" style={{ textTransform: "none" }}>Columns: {selectedElem.cols}</span>
              <div style={{ display: "flex", gap: "4px" }}>
                <button className="btn btn-icon" style={{ width: "28px", height: "28px" }} onClick={() => handleTableStructureChange("add_col")}>
                  <Plus size={12} />
                </button>
                <button className="btn btn-icon" style={{ width: "28px", height: "28px" }} onClick={() => handleTableStructureChange("del_col")}>
                  <Minus size={12} />
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {selectedElem.type === "image" && (
        <div className="property-group">
          <h3 className="property-label">Image Block</h3>
          <div style={{ display: "flex", flexDirection: "column", gap: "10px" }}>
            {selectedElem.image_url && (
              <img
                src={selectedElem.image_url}
                alt="Selected image block"
                style={{ width: "100%", maxHeight: "120px", objectFit: "contain", border: "1px solid var(--border-light)", borderRadius: "6px", background: "#fff" }}
              />
            )}
            <label className="btn" style={{ width: "100%", cursor: "pointer", justifyContent: "center" }}>
              Replace Image
              <input
                type="file"
                accept="image/png,image/jpeg,image/jpg,image/tiff,image/webp"
                style={{ display: "none" }}
                onChange={(e) => handleImageReplace(e.target.files?.[0] || null)}
              />
            </label>
            <button className="btn" style={{ width: "100%", justifyContent: "center" }} onClick={resetImageCrop}>
              <RotateCcw size={14} />
              Reset Crop
            </button>
          </div>
        </div>
      )}

      {/* 5. Delete Action Component */}
      <div style={{ marginTop: "auto", borderTop: "1px solid var(--border-light)", paddingTop: "20px" }}>
        <button
          className="btn btn-primary"
          style={{ width: "100%", background: "linear-gradient(135deg, #ef4444 0%, #dc2626 100%)", boxShadow: "none" }}
          onClick={() => selectedElementId && onDeleteElement(selectedElementId)}
        >
          <Trash2 size={16} />
          Delete Element
        </button>
      </div>
    </div>
  );
};

export default PropertyToolbar;
