import sys, time, requests, os
if len(sys.argv) < 2:
    print('Usage: poll_and_fetch.py <task_id>')
    sys.exit(1)

tid = sys.argv[1]
base = 'http://127.0.0.1:8000'
print('Polling task', tid)
for i in range(300):
    r = requests.get(f'{base}/api/status/{tid}')
    if r.status_code != 200:
        print('Status fetch failed:', r.status_code, r.text)
        time.sleep(1)
        continue
    s = r.json()
    print(f"{i}: status={s.get('status')} progress={s.get('progress')} pages={s.get('pages')}")
    if s.get('status') in ('completed','failed'):
        break
    time.sleep(1)

if s.get('status') != 'completed':
    print('Task did not complete successfully')
    sys.exit(2)

# fetch orig page data
os.makedirs('../frontend', exist_ok=True)
pp = requests.get(f'{base}/api/orig-page-data/{tid}/0')
if pp.status_code == 200:
    open('../frontend/orig_page_0.json','w',encoding='utf-8').write(pp.text)
    print('Saved orig_page_0.json')
else:
    print('Failed to fetch orig page data', pp.status_code)

ic = requests.get(f'{base}/api/image-cache/{tid}')
if ic.status_code == 200:
    open('../frontend/image_cache.json','w',encoding='utf-8').write(ic.text)
    print('Saved image_cache.json')
else:
    print('No image cache', ic.status_code)

# list images dir
img_dir = os.path.join(os.path.dirname(__file__), 'workspace', tid, 'images')
if os.path.exists(img_dir):
    files = [os.path.join(img_dir,f) for f in os.listdir(img_dir)][:5]
    open('../frontend/image_list.txt','w',encoding='utf-8').write('\n'.join(files))
    print('Wrote image list with', len(files), 'files')
    if files:
        # download first image via API URL
        fname = os.path.basename(files[0])
        rimg = requests.get(f'{base}/api/task-image/{tid}/0/{fname}')
        if rimg.status_code == 200:
            open('../frontend/downloaded_task_image.png','wb').write(rimg.content)
            print('Downloaded task image to frontend/downloaded_task_image.png')
        else:
            print('Failed to download task image via API', rimg.status_code)
else:
    print('Images dir not found:', img_dir)
