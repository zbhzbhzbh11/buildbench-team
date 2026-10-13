param(
    [Parameter(Mandatory=$true)][string]$ExperimentRoot,
    [Parameter(Mandatory=$true)][ValidateSet('prepare','pre-freeze','freeze','post-freeze','startup','smoke','deps','model','candidate','close','report')][string]$Phase,
    [ValidateRange(0,3)][int]$Case=0,
    [string]$RoundContractPath
)
$ErrorActionPreference='Stop'

# This invocation cannot select a different task, proof, service or account.
$TaskWorkspaceRoot='D:/竞赛/build-bench'
$TaskAuthorizedExperimentRoot='D:/竞赛/build-bench/tmp/formal-threecase-eval-resume-20261013-01'
$TaskHelper='D:/竞赛/build-bench/buildbench-team/tools/formal_threecase_evaluation.py'
$TaskDevelopmentLoopRoot='D:/竞赛/build-bench/tmp/agent-development-loop-20261013-01'
$TaskRoundContractNative=$null
$TaskProofDirectory='D:/竞赛/build-bench/tmp/fullfile-startup-loop-20261012T134244Z/case-preflight'
$TaskProofSHA='bd86e104b72401f2d8d0747175a9f6bb85cdb41b350b97a12111ac70f2cc9c74'
$TaskProofHelperSHA='8b45702f1ceed4b27da70a8a9b10ba1c18a1e5ed4264b8fe983afaa23145c6a5'

function Assert-NoReparseAncestor {
    param([string]$Path)
    $taskCursor=[IO.Path]::GetFullPath($Path)
    while ($taskCursor) {
        if (Test-Path -LiteralPath $taskCursor) {
            $taskItem=Get-Item -LiteralPath $taskCursor -Force
            if (($taskItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {throw 'Reparse path cannot bind this task.'}
        }
        $taskParent=[IO.Directory]::GetParent($taskCursor)
        $taskCursor=if($null -eq $taskParent){$null}else{$taskParent.FullName}
    }
}

function ConvertTo-WSLExperimentPath {
    param([string]$Path)
    if ($Path -notmatch '^[Dd]:[\\/]') {throw 'Absolute D: experiment path required.'}
    $taskFull=[IO.Path]::GetFullPath($Path).TrimEnd([char[]]'\/')
    $taskAuthorized=[IO.Path]::GetFullPath($TaskAuthorizedExperimentRoot).TrimEnd([char[]]'\/')
    $taskWorkspace=[IO.Path]::GetFullPath($TaskWorkspaceRoot).TrimEnd([char[]]'\/')+[IO.Path]::DirectorySeparatorChar
    if (-not $taskFull.StartsWith($taskWorkspace,[StringComparison]::OrdinalIgnoreCase) -or
        -not $taskFull.Equals($taskAuthorized,[StringComparison]::OrdinalIgnoreCase)) {throw 'Experiment path is outside the authorized task.'}
    Assert-NoReparseAncestor $taskFull
    return '/mnt/d'+$taskFull.Substring(2).Replace('\','/')
}

function Bind-DevelopmentRound {
    param([string]$ContractPath,[string]$ExperimentPath)
    $taskLoop=[IO.Path]::GetFullPath($TaskDevelopmentLoopRoot).TrimEnd([char[]]'\/')
    $taskContract=[IO.Path]::GetFullPath($ContractPath)
    $taskExperiment=[IO.Path]::GetFullPath($ExperimentPath).TrimEnd([char[]]'\/')
    foreach($taskPath in @($taskLoop,$taskContract,$taskExperiment)){Assert-NoReparseAncestor $taskPath}
    $taskData=Get-Content -LiteralPath $taskContract -Raw -Encoding UTF8|ConvertFrom-Json
    if($taskData.schema_version -ne 'agent-development-round.1' -or $taskData.round_id -notmatch '^round-[0-9]{4}$'){
        throw 'Explicit authorized development round is required.'
    }
    $taskExpected=Join-Path (Join-Path $taskLoop 'rounds') $taskData.round_id
    if(-not $taskExperiment.Equals($taskExpected,[StringComparison]::OrdinalIgnoreCase) -or
        -not $taskContract.Equals((Join-Path $taskExpected 'contract.json'),[StringComparison]::OrdinalIgnoreCase)){
        throw 'Development round path cannot move or select another task.'
    }
    $taskNativeLoop='/mnt/d'+$taskLoop.Substring(2).Replace('\','/')
    $taskNativeRoot=$taskNativeLoop+'/rounds/'+$taskData.round_id
    $taskAuthorityPath=Join-Path $taskLoop 'authorization.json'
    Assert-NoReparseAncestor $taskAuthorityPath
    $taskAuthority=Get-Content -LiteralPath $taskAuthorityPath -Raw -Encoding UTF8|ConvertFrom-Json
    $taskAuthoritySHA=(Get-FileHash -LiteralPath $taskAuthorityPath -Algorithm SHA256).Hash.ToLowerInvariant()
    $taskRoundLimits=@{smoke_http=6;smoke_cny='3';case_http=36;case_cny='3';per_case_http=12;per_case_cny='1';
        token_limit=80000;seconds=600;max_output=4096}
    $taskEffectiveLimits=$taskRoundLimits.Clone()
    if($null -ne $taskData.http_amendment){
        $taskAmendmentPath=Join-Path $taskLoop 'http-unlimited-amendment.json'
        Assert-NoReparseAncestor $taskAmendmentPath
        $taskAmendment=Get-Content -LiteralPath $taskAmendmentPath -Raw -Encoding UTF8|ConvertFrom-Json
        $taskAmendmentSHA=(Get-FileHash -LiteralPath $taskAmendmentPath -Algorithm SHA256).Hash.ToLowerInvariant()
        if(@($taskData.http_amendment.PSObject.Properties).Count -ne 2 -or
            $taskData.http_amendment.path -cne ($taskNativeLoop+'/http-unlimited-amendment.json') -or
            $taskData.http_amendment.sha256 -cne $taskAmendmentSHA -or
            $taskAmendment.schema_version -cne 'agent-development-http-amendment.1' -or
            $taskAmendment.authorization_quote -cne '放宽限制，http不做限制，主要控制费用预算不耗尽就行了' -or
            $taskAmendment.loop_id -cne $taskAuthority.loop_id -or
            $taskAmendment.loop_authority_path -cne ($taskNativeLoop+'/authorization.json') -or
            $taskAmendment.loop_authority_sha256 -cne $taskAuthoritySHA -or
            $taskAmendment.total_budget_path -cne ($taskNativeLoop+'/total-budget.json') -or
            $taskAmendment.total_budget_nonce -cnotmatch '^[0-9a-f]{32}$' -or
            $taskAmendment.preactivation_total_sha256 -cnotmatch '^[0-9a-f]{64}$' -or
            $taskAmendment.preactivation_records_sha256 -cnotmatch '^[0-9a-f]{64}$' -or
            ($taskAmendment.preactivation_records_count -isnot [int] -and $taskAmendment.preactivation_records_count -isnot [long]) -or
            $taskAmendment.preactivation_records_count -lt 0 -or
            @($taskAmendment.limits.PSObject.Properties).Count -ne 3 -or
            $null -ne $taskAmendment.limits.max_http -or $taskAmendment.limits.max_cny -cne '30' -or
            $taskAmendment.limits.max_candidate_builds -ne 6){throw 'Immutable HTTP amendment binding changed.'}
        foreach($taskKey in @('smoke_http','case_http','per_case_http')){$taskEffectiveLimits[$taskKey]=$null}
    }
    $taskLimitPairs=@(@{actual=$taskAuthority.round_limits;expected=$taskRoundLimits},
        @{actual=$taskData.round_limits;expected=$taskEffectiveLimits})
    if($null -ne $taskData.http_amendment){$taskLimitPairs+=@{actual=$taskAmendment.round_limits;expected=$taskEffectiveLimits}}
    foreach($taskPair in $taskLimitPairs){
        $taskLimits=$taskPair.actual;$taskExpectedLimits=$taskPair.expected
        if($null -eq $taskLimits -or @($taskLimits.PSObject.Properties).Count -ne $taskExpectedLimits.Count){throw 'Exact round limits required.'}
        foreach($taskKey in $taskExpectedLimits.Keys){
            $taskActual=$taskLimits.$taskKey;$taskExpectedLimit=$taskExpectedLimits[$taskKey]
            if($taskExpectedLimit -is [string]){
                if($taskActual -isnot [string] -or $taskActual -cne $taskExpectedLimit){throw 'Round cost limit changed.'}
            }elseif($null -eq $taskExpectedLimit){
                if($null -ne $taskActual){throw 'Authorized HTTP limit must be null.'}
            }elseif(($taskActual -isnot [int] -and $taskActual -isnot [long]) -or $taskActual -ne $taskExpectedLimit){throw 'Round numeric limit changed.'}
        }
    }
    if($taskData.root -cne $taskNativeRoot -or $taskData.result_path -cne ($taskNativeRoot+'/round-result.json') -or
        $taskData.loop_authority_path -cne ($taskNativeLoop+'/authorization.json') -or
        $taskData.loop_authority_sha256 -cne $taskAuthoritySHA -or
        $taskAuthority.schema_version -ne 'agent-development-loop-authority.1' -or
        $taskAuthority.loop_id -cne 'agent-development-loop-20261013-01' -or $taskAuthority.loop_root -cne $taskNativeLoop -or
        $taskAuthority.limits.max_http -ne 60 -or $taskAuthority.limits.max_cny -cne '30' -or
        $taskAuthority.limits.max_candidate_builds -ne 6 -or
        $taskAuthority.success_gate.completed_cases -ne 3 -or $taskAuthority.success_gate.minimum_verified_fixes -ne 2){
        throw 'Development authority or immutable round binding changed.'
    }
    # The native loader verifies the complete schema, all evidence references,
    # canonical partitions, source/package identity and the durable total ledger.
    $script:TaskAuthorizedExperimentRoot=$taskExperiment
    $script:TaskRoundContractNative=$taskNativeRoot+'/contract.json'
    return @{path=$script:TaskRoundContractNative;sha256=(Get-FileHash -LiteralPath $taskContract -Algorithm SHA256).Hash.ToLowerInvariant();
        round_id=$taskData.round_id;authority_sha256=$taskAuthoritySHA}
}

function Assert-PhaseCase {
    param([string]$Phase,[int]$Case)
    if ($Phase -in @('deps','model','candidate','close')) {
        if ($Case -notin @(1,2,3)) {throw 'A fixed Case index1..3 is required.'}
    } elseif ($Case -ne 0) {throw 'This phase has no Case index.'}
}

function Get-PhaseDeadlineSeconds {
    param([string]$Phase)
    switch ($Phase) {
        'pre-freeze' {return 480}
        'post-freeze' {return 480}
        'model' {return 660}
        'smoke' {return 660}
        'deps' {return 2280}
        # Includes bounded clean replay, source roundtrip and target validation.
        # Target build1800s and formal Agent600s remain unchanged in the host.
        'candidate' {return 3000}
        default {return 1080}
    }
}

function Get-ThreeCaseProcessInfo {
    param([string]$NativeExperiment,[string]$Phase,[int]$Case)
    $taskInfo=[Diagnostics.ProcessStartInfo]::new()
    $taskInfo.FileName='wsl.exe';$taskInfo.UseShellExecute=$false;$taskInfo.CreateNoWindow=$true
    $taskInfo.RedirectStandardOutput=$true;$taskInfo.RedirectStandardError=$true
    $taskInfo.StandardOutputEncoding=[Text.Encoding]::UTF8;$taskInfo.StandardErrorEncoding=[Text.Encoding]::UTF8
    $taskNativeHelper='/mnt/d'+$TaskHelper.Substring(2).Replace('\','/')
    foreach($taskArgument in @('-d','Ubuntu-24.04','-u','han','--exec','python3','-B',$taskNativeHelper,'--experiment',$NativeExperiment,$Phase)) {
        $taskInfo.ArgumentList.Add($taskArgument)
    }
    if($Case -ne 0){$taskInfo.ArgumentList.Add('--case');$taskInfo.ArgumentList.Add([string]$Case)}
    if($TaskRoundContractNative){$taskInfo.ArgumentList.Add('--round-contract');$taskInfo.ArgumentList.Add($TaskRoundContractNative)}
    return $taskInfo
}

function Get-ActualWindowsClockInfo {
    return @{selected='Stopwatch.GetTimestamp';implementation='QueryPerformanceCounter via System.Diagnostics.Stopwatch';
        read_order='DateTimeOffset.UtcNow then Stopwatch.GetTimestamp';is_high_resolution=[Diagnostics.Stopwatch]::IsHighResolution;
        frequency=[Diagnostics.Stopwatch]::Frequency;resolution=1.0/[Diagnostics.Stopwatch]::Frequency;monotonic=$true;adjustable=$false}
}

function Get-WindowsClockSample {
    $taskWall=[DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()/1000.0
    $taskMono=[Diagnostics.Stopwatch]::GetTimestamp()/[double][Diagnostics.Stopwatch]::Frequency
    return @{wall=$taskWall;mono=$taskMono}
}

function Measure-CompleteClock {
    param([object[]]$Samples)
    $taskMaximum=0.0;$taskPassed=$Samples.Count -ge 2;$taskInvalid=$false
    for($taskIndex=1;$taskIndex -lt $Samples.Count;$taskIndex++) {
        $taskBefore=$Samples[$taskIndex-1];$taskAfter=$Samples[$taskIndex]
        $taskIntervalValid=$true
        foreach($taskValue in @($taskBefore.wall,$taskBefore.mono,$taskAfter.wall,$taskAfter.mono)) {
            $taskNumeric=$false
            if($null -ne $taskValue){
                $taskTypeCode=[int][Type]::GetTypeCode($taskValue.GetType())
                $taskNumeric=$taskTypeCode -ge 5 -and $taskTypeCode -le 15
            }
            if(-not $taskNumeric -or [double]::IsNaN([double]$taskValue) -or [double]::IsInfinity([double]$taskValue)) {
                $taskInvalid=$true;$taskPassed=$false;$taskIntervalValid=$false
            }
        }
        # Invalid raw rows are retained and fail the whole record. There is no
        # numerical score for these rows and they cannot be silently discarded.
        if(-not $taskIntervalValid){continue}
        if($taskAfter.mono -le $taskBefore.mono){$taskPassed=$false}
        $taskStep=[Math]::Abs(($taskAfter.wall-$taskBefore.wall)-($taskAfter.mono-$taskBefore.mono))
        if($taskStep -gt $taskMaximum){$taskMaximum=$taskStep}
    }
    if($taskMaximum -gt .1){$taskPassed=$false}
    return @{passed=$taskPassed;threshold_seconds=.1;max_wall_monotonic_step_seconds=$taskMaximum;
        sample_count=$Samples.Count;interval_count=[Math]::Max(0,$Samples.Count-1);invalid_values=$taskInvalid;
        scope='all raw adjacent intervals, including first and last; no settling exclusion or retry'}
}

function Write-ClockJsonExclusive {
    param([string]$Path,[object]$Value)
    $taskStream=[IO.File]::Open($Path,[IO.FileMode]::CreateNew)
    try {
        $taskBytes=[Text.Encoding]::UTF8.GetBytes(($Value|ConvertTo-Json -Depth 18)+[Environment]::NewLine)
        $taskStream.Write($taskBytes);$taskStream.Flush($true)
    } finally {$taskStream.Dispose()}
}

function Reserve-PhaseFiles {
    param([string]$Directory,[string]$Phase,[int]$Case,[hashtable]$Binding)
    [IO.Directory]::CreateDirectory($Directory)|Out-Null
    $taskSuffix=if($Case -eq 0){''}else{'-case'+$Case}
    $taskPaths=@{record=(Join-Path $Directory ('windows-'+$Phase+$taskSuffix+'.json'));
        marker=(Join-Path $Directory ('windows-'+$Phase+$taskSuffix+'.attempted.json'));
        output=(Join-Path $Directory ('launch-'+$Phase+$taskSuffix+'.log'));
        error=(Join-Path $Directory ('launch-'+$Phase+$taskSuffix+'.stderr.log'));
        lock_path=(Join-Path $Directory 'active-windows-phase.lock')}
    foreach($taskName in @('record','marker','output','error')) {
        if(Test-Path -LiteralPath $taskPaths[$taskName]){throw 'Phase was already attempted; prior evidence is retained and cannot be retried.'}
    }
    $taskLock=[IO.File]::Open($taskPaths.lock_path,[IO.FileMode]::CreateNew,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None)
    try {
        $taskMarker=@{schema_version='formal-threecase-windows-attempt.1';phase=$Phase;case_index=$Case;once=$true;binding=$Binding}
        Write-ClockJsonExclusive $taskPaths.marker $taskMarker
        $taskPaths.lock=$taskLock
        return $taskPaths
    } catch {
        $taskLock.Dispose();Remove-Item -LiteralPath $taskPaths.lock_path
        throw
    }
}

function New-PhaseProcess {return [Diagnostics.Process]::new()}
function New-PhaseTimer {return [Diagnostics.Stopwatch]::StartNew()}

function Get-ClockProofBinding {
    $taskProof=Join-Path $TaskProofDirectory 'clock-stability-proof.json'
    $taskHelper=Join-Path $TaskProofDirectory 'clock_stability_proof.py'
    foreach($taskPath in @($taskProof,$taskHelper)){Assert-NoReparseAncestor $taskPath}
    if((Get-FileHash -LiteralPath $taskProof -Algorithm SHA256).Hash.ToLowerInvariant() -ne $TaskProofSHA -or
        (Get-FileHash -LiteralPath $taskHelper -Algorithm SHA256).Hash.ToLowerInvariant() -ne $TaskProofHelperSHA){throw 'Pinned closed stability proof or reader changed.'}
    return @{proof=$taskProof;reader=$taskHelper;proof_sha256=$TaskProofSHA;reader_sha256=$TaskProofHelperSHA;identity_checked=$true}
}

function Invoke-ReadonlyClockProof {
    param([Collections.Generic.List[object]]$Samples,[Diagnostics.Stopwatch]$Timer,[double]$PhaseDeadline)
    $taskBinding=Get-ClockProofBinding;$taskProof=$taskBinding.proof;$taskHelper=$taskBinding.reader
    $taskInfo=[Diagnostics.ProcessStartInfo]::new()
    $taskInfo.FileName=(Get-Command python -ErrorAction Stop).Source
    $taskInfo.UseShellExecute=$false;$taskInfo.CreateNoWindow=$true
    $taskInfo.RedirectStandardOutput=$true;$taskInfo.RedirectStandardError=$true
    $taskInfo.StandardOutputEncoding=[Text.Encoding]::UTF8;$taskInfo.StandardErrorEncoding=[Text.Encoding]::UTF8
    foreach($taskArgument in @('-X','utf8','-B',$taskHelper,'verify','--proof',$taskProof)){$taskInfo.ArgumentList.Add($taskArgument)}
    $taskProcess=New-PhaseProcess;$taskProcess.StartInfo=$taskInfo;$taskStarted=$false;$taskInterrupted=$false;$taskError=$null
    $taskOut=$null;$taskErr=$null
    try {
        if(-not $taskProcess.Start()){throw 'Readonly proof child failed to start.'};$taskStarted=$true
        $taskOut=$taskProcess.StandardOutput.ReadToEndAsync();$taskErr=$taskProcess.StandardError.ReadToEndAsync()
        $taskProofTimer=[Diagnostics.Stopwatch]::StartNew()
        $taskFinished=$false
        for($taskIteration=0;$taskIteration -lt 3602;$taskIteration++){
            $Samples.Add((Get-WindowsClockSample))
            if($taskProcess.HasExited){$taskFinished=$true;break}
            if($taskProofTimer.Elapsed.TotalSeconds -ge 180 -or $Timer.Elapsed.TotalSeconds -ge $PhaseDeadline){throw 'Readonly proof deadline exceeded.'}
            Start-Sleep -Milliseconds 50
        }
        if(-not $taskFinished){throw 'Readonly proof bounded sampling exhausted.'}
        if(-not $taskOut.Wait(5000) -or -not $taskErr.Wait(5000)){throw 'Readonly proof output closure unresolved.'}
        if($taskProcess.ExitCode -ne 0){throw ('Closed stability proof rejected: '+$taskErr.Result)}
    } catch {$taskError=$_.Exception.Message}
    finally {
        if($taskStarted){
            try{
                if(-not $taskProcess.HasExited){$taskInterrupted=$true;$taskProcess.Kill($true)}
                if(-not $taskProcess.WaitForExit(5000)){$taskError='Readonly proof Windows proxy exit unresolved.'}
            }catch{$taskError='Readonly proof cleanup unresolved: '+$_.Exception.Message}
        }
        try{$taskProcess.Dispose()}catch{$taskError='Readonly proof proxy dispose failed: '+$_.Exception.Message}
        $Samples.Add((Get-WindowsClockSample))
    }
    if($taskError -or $taskInterrupted){throw ($taskError+' No phase launch or retry.')}
    return @{proof_sha256=$TaskProofSHA;reader_sha256=$TaskProofHelperSHA;passed=$true;source=$taskProof;
        scope='Read-only replay of sealed clock evidence, not a new clock window or permanent stability claim'}
}

function Invoke-BoundedClockChild {
    param([Diagnostics.ProcessStartInfo]$ProcessInfo,[double]$DeadlineSeconds,[hashtable]$Paths,[hashtable]$RecordBase,[object]$FirstSample)
    if([double]::IsNaN($DeadlineSeconds) -or [double]::IsInfinity($DeadlineSeconds) -or $DeadlineSeconds -le 0){throw 'Finite positive outer deadline required.'}
    $taskErrors=[Collections.Generic.List[string]]::new();$taskSamples=[Collections.Generic.List[object]]::new()
    $taskClockInfo=Get-ActualWindowsClockInfo;$taskTimer=New-PhaseTimer
    $taskSamples.Add($(if($null -eq $FirstSample){Get-WindowsClockSample}else{$FirstSample}))
    $taskProcess=New-PhaseProcess;$taskProcess.StartInfo=$ProcessInfo
    $taskStarted=$false;$taskInterrupted=$false;$taskTimedOut=$false;$taskExit=$null;$taskConfirmed=$false
    $taskOut=$null;$taskErr=$null;$taskLogs=@{};$taskOwnedLogs=@{};$taskProof=$null;$taskLockClosed=$false
    try {
        if(-not $taskClockInfo.is_high_resolution){throw 'Actual Windows QPC unavailable.'}
        foreach($taskPath in @($Paths.output,$Paths.error)){
            $taskStream=[IO.File]::Open($taskPath,[IO.FileMode]::CreateNew);$taskOwnedLogs[$taskPath]=$true;$taskStream.Dispose()
        }
        $taskProof=Invoke-ReadonlyClockProof -Samples $taskSamples -Timer $taskTimer -PhaseDeadline $DeadlineSeconds
        if(-not (Measure-CompleteClock $taskSamples.ToArray()).passed){throw 'Complete prelaunch clock failed; no phase launch.'}
        if($taskTimer.Elapsed.TotalSeconds -ge $DeadlineSeconds){$taskTimedOut=$true;throw 'Outer deadline exceeded before phase launch.'}
        if(-not $taskProcess.Start()){throw 'Windows phase proxy failed to start.'};$taskStarted=$true
        $taskOut=$taskProcess.StandardOutput.ReadToEndAsync();$taskErr=$taskProcess.StandardError.ReadToEndAsync()
        $taskFinished=$false;$taskLimit=[Math]::Ceiling($DeadlineSeconds/.05)+2
        for($taskIteration=0;$taskIteration -lt $taskLimit;$taskIteration++){
            $taskSamples.Add((Get-WindowsClockSample))
            if($taskProcess.HasExited){$taskFinished=$true;break}
            if($taskTimer.Elapsed.TotalSeconds -ge $DeadlineSeconds){$taskTimedOut=$true;throw 'Fixed finite outer phase deadline exceeded.'}
            Start-Sleep -Milliseconds 50
        }
        if(-not $taskFinished){$taskTimedOut=$true;throw 'Finite phase sampling loop exhausted.'}
    } catch {$taskErrors.Add($_.Exception.Message)}
    finally {
        if($taskStarted){
            try{
                if(-not $taskProcess.HasExited){$taskInterrupted=$true;$taskProcess.Kill($true)}
                $taskConfirmed=$taskProcess.WaitForExit(5000)
                if($taskConfirmed){$taskExit=$taskProcess.ExitCode}else{$taskErrors.Add('Windows phase proxy exit unresolved after bounded wait.')}
            }catch{$taskErrors.Add('Windows phase proxy cleanup failed: '+$_.Exception.Message)}
        }
        foreach($taskSpec in @(@{name='stdout';task=$taskOut;path=$Paths.output},@{name='stderr';task=$taskErr;path=$Paths.error})){
            try{
                if($taskOwnedLogs[$taskSpec.path] -ne $true){throw 'Log belongs to a previous invocation; retained unchanged.'}
                $taskText=''
                if($null -ne $taskSpec.task){
                    if(-not $taskSpec.task.Wait(5000)){throw 'Redirected output did not close in bounded wait.'}
                    $taskText=$taskSpec.task.Result
                }
                [IO.File]::WriteAllText($taskSpec.path,$taskText,[Text.UTF8Encoding]::new($false))
                $taskLogs[$taskSpec.name]=@{saved=$true;sha256=(Get-FileHash -LiteralPath $taskSpec.path -Algorithm SHA256).Hash.ToLowerInvariant()}
            }catch{$taskLogs[$taskSpec.name]=@{saved=$false;error=$_.Exception.Message};$taskErrors.Add($taskSpec.name+' closure/save failed: '+$_.Exception.Message)}
        }
        try{$taskProcess.Dispose()}catch{$taskErrors.Add('Windows phase proxy dispose failed: '+$_.Exception.Message)}
        try{
            $Paths.lock.Dispose();Remove-Item -LiteralPath $Paths.lock_path;$taskLockClosed=$true
        }catch{$taskErrors.Add('Parent serial lock cleanup unresolved: '+$_.Exception.Message)}
        try{$taskSamples.Add((Get-WindowsClockSample))}catch{$taskErrors.Add('Final raw Windows clock sample missing: '+$_.Exception.Message)}
    }
    $taskScore=Measure-CompleteClock $taskSamples.ToArray()
    if(-not $taskScore.passed){$taskErrors.Add('All-interval Windows clock failed, including first and last.')}
    $taskRecord=@{};foreach($taskPair in $RecordBase.GetEnumerator()){$taskRecord[$taskPair.Key]=$taskPair.Value}
    foreach($taskPair in $taskScore.GetEnumerator()){$taskRecord[$taskPair.Key]=$taskPair.Value}
    $taskRecord.samples=$taskSamples.ToArray();$taskRecord.clock_info=$taskClockInfo;$taskRecord.errors=$taskErrors.ToArray()
    $taskRecord.exit_code=$taskExit;$taskRecord.started=$taskStarted;$taskRecord.timed_out=$taskTimedOut
    $taskRecord.elapsed_seconds=$taskTimer.Elapsed.TotalSeconds;$taskRecord.deadline_seconds=$DeadlineSeconds
    $taskRecord.logs=$taskLogs;$taskRecord.command=@($ProcessInfo.FileName)+@($ProcessInfo.ArgumentList)
    $taskRecord.clock_stability_proof=$taskProof;$taskRecord.verdict_saved=$true
    $taskRecord.cleanup=@{windows_proxy_exit_confirmed=$taskConfirmed;interrupted=$taskInterrupted;parent_serial_lock_closed=$taskLockClosed;
        linux_cleanup_confirmed=$false;docker_cleanup_confirmed=$false;
        scope='Parent Windows proxy only; native host and build receipts must independently prove Linux/Docker cleanup.'}
    $taskRecord.passed=$taskScore.passed -and $taskErrors.Count -eq 0 -and $taskStarted -and $taskConfirmed -and $taskLockClosed -and
        -not $taskInterrupted -and -not $taskTimedOut -and $taskExit -eq 0
    $taskRecord.scope='Complete parent operation from prelaunch through proof replay, child execution, bounded cleanup and log saving; ordinary Case outcomes are judged separately.'
    try{Write-ClockJsonExclusive $Paths.record $taskRecord}
    catch{
        $taskRecord.passed=$false;$taskRecord.verdict_saved=$false
        $taskRecord.errors=@($taskRecord.errors)+@('Exclusive receipt save failed: '+$_.Exception.Message)
    }
    return $taskRecord
}

$taskFirstSample=Get-WindowsClockSample
Assert-PhaseCase $Phase $Case
$taskRoundBinding=if($RoundContractPath){Bind-DevelopmentRound $RoundContractPath $ExperimentRoot}else{$null}
$taskNativeExperiment=ConvertTo-WSLExperimentPath $ExperimentRoot
Assert-NoReparseAncestor $TaskHelper
if(-not (Test-Path -LiteralPath $TaskHelper -PathType Leaf)){throw 'Real production host CLI is missing.'}
$taskPaths=Reserve-PhaseFiles (Join-Path $ExperimentRoot 'evidence') $Phase $Case @{
    experiment=$taskNativeExperiment;wrapper_sha256=(Get-FileHash -LiteralPath $PSCommandPath -Algorithm SHA256).Hash.ToLowerInvariant();
    host_sha256=(Get-FileHash -LiteralPath $TaskHelper -Algorithm SHA256).Hash.ToLowerInvariant();
    proof_sha256=$TaskProofSHA;proof_reader_sha256=$TaskProofHelperSHA;round_contract=$taskRoundBinding}
$taskProcessInfo=Get-ThreeCaseProcessInfo $taskNativeExperiment $Phase $Case
$taskData=Invoke-BoundedClockChild $taskProcessInfo (Get-PhaseDeadlineSeconds $Phase) $taskPaths @{
    schema_version='formal-threecase-windows-clock.1';phase=$Phase;case_index=$Case;experiment=$taskNativeExperiment;
    clock_stability_proof_sha256=$TaskProofSHA;deadline_scope='Fixed outer bound; native Agent and target timeout limits remain unchanged.'} $taskFirstSample
[Console]::Out.WriteLine(($taskData|ConvertTo-Json -Depth 18 -Compress))
if(-not $taskData.passed){exit 2}
exit 0
