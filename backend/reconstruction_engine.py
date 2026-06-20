import logging

logger = logging.getLogger("ReconstructionEngine")

def repair_layout(elements: list, page_width: float, page_height: float) -> list:
    """
    Cleans up element placement: resolves overlaps, aligns left margins,
    and normalizes line/paragraph spacing.
    """
    logger.info("Running AI Layout Repair on page layout elements")
    if not elements:
        return []

    # Copy list to avoid mutating in place abruptly
    repaired = [dict(el) for el in elements]
    
    # Sort elements primarily by top bounding box coordinate
    repaired = sorted(repaired, key=lambda el: el["bbox"][1])
    
    # Standard margins
    LEFT_MARGIN = 50.0
    RIGHT_MARGIN = page_width - 50.0
    ALIGNMENT_THRESHOLD = 15.0 # pixels to snap to column
    GAP_SPACING = 10.0 # spacing between shifted elements

    # 1. Align Left Margins (Column Snapping)
    # Group elements by visual column alignment
    columns = []
    for el in repaired:
        eb = el["bbox"]
        x0 = eb[0]
        
        # Check if it aligns with any existing column
        aligned = False
        for col_val in columns:
            if abs(x0 - col_val) < ALIGNMENT_THRESHOLD:
                # Snap to this column value
                eb[0] = col_val
                # Re-calculate width if right margin was also set
                width = eb[2] - x0
                eb[2] = col_val + width
                aligned = True
                break
        if not aligned:
            columns.append(x0)

    # 2. Stretch wide paragraphs to page boundaries
    for el in repaired:
        eb = el["bbox"]
        x0, y0, x1, y1 = eb
        width = x1 - x0
        
        # If paragraph spans more than 75% of page, snap it to standard margins
        if el["type"] == "paragraph" and width > (page_width * 0.7):
            eb[0] = LEFT_MARGIN
            eb[2] = RIGHT_MARGIN

    # 3. Resolve Overlaps (Vertical Flow Repair)
    for i in range(len(repaired)):
        for j in range(i):
            el_a = repaired[j]
            el_b = repaired[i]
            
            bbox_a = el_a["bbox"]
            bbox_b = el_b["bbox"]
            
            x0_a, y0_a, x1_a, y1_a = bbox_a
            x0_b, y0_b, x1_b, y1_b = bbox_b
            
            # Check horizontal and vertical overlap
            horiz_overlap = min(x1_a, x1_b) > max(x0_a, x0_b)
            vert_overlap = min(y1_a, y1_b) > max(y0_a, y0_b)
            
            if horiz_overlap and vert_overlap:
                # Resolve by shifting element b down below element a
                height_b = y1_b - y0_b
                new_y0_b = y1_a + GAP_SPACING
                new_y1_b = new_y0_b + height_b
                
                # Update bounding box for element b
                bbox_b[1] = new_y0_b
                bbox_b[3] = new_y1_b
                
                # If table, update its internal cell boxes
                if el_b["type"] == "table" and "cells" in el_b:
                    dy = new_y0_b - y0_b
                    for cell in el_b["cells"]:
                        cell["bbox"][1] += dy
                        cell["bbox"][3] += dy
                        
                logger.info(f"Resolved overlap: shifted {el_b['id']} below {el_a['id']} by {dy:.2f}px")

    # 4. Limit items within page heights
    for el in repaired:
        eb = el["bbox"]
        if eb[3] > page_height - 20.0:
            # Shift elements if they fall off page (or adjust height)
            overflow = eb[3] - (page_height - 20.0)
            eb[1] = max(20.0, eb[1] - overflow)
            eb[3] = page_height - 20.0
            
    return repaired
