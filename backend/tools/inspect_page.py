import json
import io
p = 'backend/tools/page0.json'
with io.open(p, 'r', encoding='utf-16') as f:
    data = json.load(f)
print('page width,height=', data.get('width'), data.get('height'))
els = data.get('elements', [])
print('elements_count=', len(els))
for i, e in enumerate(els[:40]):
    bbox = e.get('bbox', [0,0,0,0])
    w = bbox[2]-bbox[0]
    h = bbox[3]-bbox[1]
    styles = e.get('styles', {})
    content = e.get('content','')
    print(i, e.get('id'), e.get('type'), 'w=', int(w), 'h=',int(h), 'font_size=', styles.get('font_size'), 'font_family=', styles.get('font_family'))
    if len(content)>120:
        print('  content_preview=', content[:120].replace('\n',' '))
