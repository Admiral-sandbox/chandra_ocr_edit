$resp = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/upload' -Method Post -Form @{ file = Get-Item 'C:\Users\LENOVO\.gemini\antigravity\scratch\chandra-doc-editor\backend\reconstructed_output.pdf' }
$tid = $resp.task_id
Write-Output "TASK:$tid"
for ($i=0; $i -lt 300; $i++) {
    $s = Invoke-RestMethod -Uri ("http://127.0.0.1:8000/api/status/{0}" -f $tid) -Method Get
    Write-Output ("STATUS:{0} PROG:{1} PAGES:{2}" -f $s.status, $s.progress, $s.pages)
    if ($s.status -eq 'completed' -or $s.status -eq 'failed') { break }
    Start-Sleep -Seconds 1
}
if ($s.status -eq 'completed') {
    Write-Output 'FETCHING DATA...'
    Invoke-RestMethod -Uri ("http://127.0.0.1:8000/api/orig-page-data/{0}/0" -f $tid) -Method Get | Out-File -Encoding utf8 ..\frontend\orig_page_0.json
    Invoke-RestMethod -Uri ("http://127.0.0.1:8000/api/image-cache/{0}" -f $tid) -Method Get | ConvertTo-Json -Depth 5 | Out-File -Encoding utf8 ..\frontend\image_cache.json
    $images = Get-ChildItem -Path ("C:\Users\LENOVO\\.gemini\\antigravity\\scratch\\chandra-doc-editor\\backend\\workspace\\{0}\\images" -f $tid) -Recurse -File -ErrorAction SilentlyContinue
    if ($images) { $images | Select-Object -First 5 | ForEach-Object { $_.FullName } | Out-File -Encoding utf8 ..\frontend\image_list.txt }
    foreach ($img in $images | Select-Object -First 1) {
        $dest = '..\\frontend\\downloaded_task_image.png'
        Copy-Item -Path $img.FullName -Destination $dest -Force
        Write-Output ('COPIED_IMAGE:' + $dest)
    }
} else { Write-Output 'TASK DID NOT COMPLETE' }
