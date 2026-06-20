import requests
import os
import sys
import base64
import json

BASE = 'http://127.0.0.1:8000'
TASK_ID = sys.argv[1] if len(sys.argv) > 1 else '43841309-47d3-48c6-90b6-c58650d14767'
WORKSPACE = os.path.join(os.path.dirname(__file__), '..', 'workspace', TASK_ID)
OUTDIR = os.path.join(os.path.dirname(__file__), '..', 'exports')
os.makedirs(OUTDIR, exist_ok=True)

pages = []
for i in range(0, 100):
    r = requests.get(f"{BASE}/api/orig-page-data/{TASK_ID}/{i}")
    if r.status_code != 200:
        break
    pages.append(r.json())

if not pages:
    print('No pages found for task', TASK_ID)
    sys.exit(1)

html_lines = ["<!DOCTYPE html>", "<html>", "<head>", "<meta charset='utf-8'>", f"<title>Export with Background {TASK_ID}</title>", "<style>", "body{background:#333;padding:20px;margin:0}", ".page{position:relative;background:#fff;margin:20px auto;box-shadow:0 4px 14px rgba(0,0,0,0.6)}", ".text{position:absolute;box-sizing:border-box;color:#111}", "</style>", "</head>", "<body>"]

for idx, page in enumerate(pages):
    w = page.get('width', 595)
    h = page.get('height', 842)
    page_img_path = os.path.join(WORKSPACE, f'page_{idx}.png')
    img_data_uri = ''
    if os.path.exists(page_img_path):
        with open(page_img_path, 'rb') as f:
            b = f.read()
            img_data_uri = 'data:image/png;base64,' + base64.b64encode(b).decode('ascii')
    html_lines.append(f"<div class='page' style='width:{w}px;height:{h}px;')>")
    if img_data_uri:
        html_lines.append(f"  <img src='{img_data_uri}' style='position:absolute;left:0;top:0;width:{w}px;height:{h}px;display:block' />")
    for el in page.get('elements', []):
        bb = el.get('bbox', [0,0,0,0])
        x0,y0,x1,y1 = bb
        ew = x1 - x0
        eh = y1 - y0
        if el.get('type') == 'paragraph':
            content = (el.get('content','') or '').replace('<','&lt;').replace('>','&gt;').replace('\n','<br>')
            style = el.get('styles',{})
            fs = style.get('font_size', 12)
            ff = style.get('font_family','Arial')
            color = style.get('color','#111')
            html_lines.append(f"  <div class='text' style='left:{x0}px;top:{y0}px;width:{ew}px;height:{eh}px;font-family:{ff};font-size:{fs}px;color:{color};'>{content}</div>")
        elif el.get('type') == 'table':
            # render each cell as absolute box
            for cell in el.get('cells',[]):
                cb = cell.get('bbox',[0,0,0,0])
                cx0,cy0,cx1,cy1 = cb
                cew = cx1 - cx0
                ceh = cy1 - cy0
                ccont = (cell.get('content','') or '').replace('<','&lt;').replace('>','&gt;').replace('\n','<br>')
                html_lines.append(f"  <div class='text' style='left:{cx0}px;top:{cy0}px;width:{cew}px;height:{ceh}px;border:1px solid rgba(0,0,0,0.15);padding:4px;font-size:12px'>{ccont}</div>")
        elif el.get('type') == 'checkbox':
            label = el.get('label','')
            html_lines.append(f"  <div class='text' style='left:{x0}px;top:{y0}px;width:{ew}px;height:{eh}px;font-size:12px'>[ ] {label}</div>")
    html_lines.append('</div>')

html_lines.append('</body>\n</html>')

outpath = os.path.join(OUTDIR, f'export_{TASK_ID}_bg.html')
with open(outpath, 'w', encoding='utf-8') as f:
    f.write('\n'.join(html_lines))

print('Wrote', outpath)
