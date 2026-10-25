param(
    [ValidateSet('Check','Validate')][string]$Mode='Check',
    [Parameter(Mandatory=$true)][string]$CaseId,
    [string]$Workspace='',
    [string]$SourceDir=''
)
$ErrorActionPreference='Stop'
if ($CaseId -notmatch '^[a-z0-9]+(-[a-z0-9]+)*$') { throw 'Case ID 格式错误。' }
if ($Workspace -and $SourceDir) { throw 'Workspace 与 SourceDir 只能选择一个。' }
if ($Mode -eq 'Check' -and ($Workspace -or $SourceDir)) { throw 'Check 只检查官方依赖，不接受源码参数。' }
function Convert-ToLinuxPath([string]$Value) {
    if ($Value.StartsWith('/')) { return $Value }
    $full=[IO.Path]::GetFullPath($Value)
    if ($full -notmatch '^([A-Za-z]):[\\/]') { throw '请使用本地盘符绝对路径或 Linux 绝对路径。' }
    return '/mnt/'+$Matches[1].ToLower()+'/'+$full.Substring(3).Replace('\','/')
}
$repo=Convert-ToLinuxPath (Split-Path $PSScriptRoot -Parent)
$argsList=@('-d','BuildBench-Official10-20261016','-u','root','--exec','env',"PYTHONPATH=$repo",
    'python3','-B','-m','tools.evident_eval.official','--case-id',$CaseId)
$argsList+=@($(if ($Mode -eq 'Check') {'--check'} else {'--validate'}))
if ($Workspace) {$argsList+=@('--workspace',(Convert-ToLinuxPath $Workspace))}
if ($SourceDir) {$argsList+=@('--source-dir',(Convert-ToLinuxPath $SourceDir))}
# 只启动已有独立引擎；不安装、拉取镜像或切换 Docker Desktop。
& wsl.exe -d BuildBench-Official10-20261016 -u root --exec bash /opt/buildbench-official10/start-local-engine.sh
if ($LASTEXITCODE -ne 0) { throw '官方独立引擎不可用。' }
& wsl.exe @argsList
if ($LASTEXITCODE -ne 0) { throw "官方工具未通过，退出码 $LASTEXITCODE；请查看新结果目录的日志。" }
