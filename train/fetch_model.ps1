param([string]$Dir = "D:\models\ms\Qwen3-VL-4B-Instruct")
$ErrorActionPreference = 'Continue'
New-Item -ItemType Directory -Force -Path $Dir | Out-Null
$base = "https://modelscope.cn/models/Qwen/Qwen3-VL-4B-Instruct/resolve/master"
$files = @('config.json','configuration.json','generation_config.json','chat_template.json',
           'merges.txt','model.safetensors.index.json','preprocessor_config.json',
           'tokenizer.json','tokenizer_config.json','video_preprocessor_config.json','vocab.json')
foreach ($f in $files) {
  $out = Join-Path $Dir $f
  if ((Test-Path $out) -and (Get-Item $out).Length -gt 0) { continue }
  curl.exe -L --retry 5 --retry-delay 3 -s -o $out "$base/$f"
}
foreach ($shard in @('model-00001-of-00002.safetensors','model-00002-of-00002.safetensors')) {
  $out = Join-Path $Dir $shard
  for ($try = 1; $try -le 6; $try++) {
    if ((Test-Path $out) -and (Get-Item $out).Length -gt 100MB) { break }
    curl.exe -L --retry 3 --retry-delay 5 -C - -o $out "$base/$shard"
    Start-Sleep 2
  }
}
$total = (Get-ChildItem $Dir -Recurse -File | Measure-Object Length -Sum).Sum
"完成 {0:N2} GB" -f ($total/1GB)
