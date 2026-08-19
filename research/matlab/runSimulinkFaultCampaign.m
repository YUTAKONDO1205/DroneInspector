function summary = runSimulinkFaultCampaign(resultsDir, trialsPerFault, horizon)
%RUNSIMULINKFAULTCAMPAIGN Execute the complete fault campaign through .slx.
%   Trials are concatenated into one fixed-step simulation with an explicit
%   reset sample before every trial.  Public CSV/JSON aggregates are computed
%   only from inspection_mil root outports in SimulationOutput.yout.
%   +isr/policyStep and +isr/queueStep generate expected traces solely for
%   all-signal, all-step parity assertions; their outputs are never aggregated.

arguments
    resultsDir (1,1) string = ""
    trialsPerFault (1,1) double {mustBeInteger, mustBeGreaterThanOrEqual(trialsPerFault, 1)} = 120
    horizon (1,1) double {mustBeInteger, mustBeGreaterThanOrEqual(horizon, 3)} = 80
end

matlabDir = fileparts(mfilename("fullpath"));
if strlength(resultsDir) == 0
    resultsDir = fullfile(matlabDir, "results");
end
if ~isfolder(resultsDir), mkdir(resultsDir); end
addpath(matlabDir);

[joint, sourceInfo] = isr.loadJointTable();
calibrationPath = fullfile(fileparts(sourceInfo.path), "quality_calibration.json");
calibration = jsondecode(fileread(calibrationPath));
qReference = calibration.normalization_reference;
[qCircuitAll,~] = isr.qualityScore(joint.lap_var,joint.rms_contrast, ...
    joint.clip_frac,qReference);
qualityGateMismatches = sum((qCircuitAll<0.98) ~= (joint.q_image<0.98));
assert(qualityGateMismatches==0, ...
    "stored and circuit-recomputed q_image disagree at q_min=0.98");

parityPath = fullfile(resultsDir, "parity.csv");
if ~isfile(parityPath), runParity(resultsDir); end
parity = readtable(parityPath);
configurations = struct( ...
    "name", {"delta_030", "delta_050"}, ...
    "delta", {0.30, 0.50}, ...
    "marginMin", {0.298584, 0.498244}, ...
    "seedOffset", {0, 0});
for c = 1:numel(configurations)
    p = parity(abs(parity.delta-configurations(c).delta)<1e-12,:);
    assert(height(p)==1, "parity row missing for delta %.2f", configurations(c).delta);
    assert(abs(p.margin_min-configurations(c).marginMin)<5e-7, ...
        "frozen margin differs from parity for delta %.2f", configurations(c).delta);
end
faults = ["capture", "storage", "metadata", "link_outage", "queue_overflow"];

outputNames = modelOutputNames();
[inputData, expected, rowMeta, trialDefs, inputAudit] = generateCampaignInput( ...
    joint, qReference, configurations, faults, trialsPerFault, horizon, outputNames);

modelPath = fullfile(matlabDir, "models", "inspection_mil.slx");
% Always regenerate: a same-named but stale .slx must never be used by a
% direct runFaultCampaign invocation.
buildInspectionMIL(modelPath);
load_system(modelPath);
modelCleanup = onCleanup(@() closeModel("inspection_mil"));
set_param("inspection_mil", "SimulationCommand", "update");

% Required extraction smoke: include one reset plus a bounded live prefix.
firstTrialRows = trialDefs(1).reset_row:(trialDefs(1).start_row + ...
    min(trialDefs(1).row_count, 12) - 1);
smokeOutput = simulateModel("inspection_mil", inputData(firstTrialRows,:), outputNames);
assert(size(smokeOutput,1)==numel(firstTrialRows), ...
    "small Simulink logging smoke returned an unexpected row count");
smokeParity = compareTrace(smokeOutput, expected(firstTrialRows,:), outputNames);
assert(smokeParity.totalMismatches==0, ...
    "small Simulink logging smoke failed stepwise parity");
fprintf("[fault] Simulink logging smoke PASS: %d rows x %d outports\n", ...
    size(smokeOutput,1), size(smokeOutput,2));

% One full concatenated simulation.  Every public aggregate below is sliced
% from this matrix, which is copied only from SimulationOutput.yout.
modelOutput = simulateModel("inspection_mil", inputData, outputNames);
assert(size(modelOutput,1)==size(inputData,1), ...
    "full Simulink output included missing or extra terminal samples");
traceParity = compareTrace(modelOutput, expected, outputNames);
if traceParity.totalMismatches ~= 0
    bad = string(fieldnames(traceParity.mismatchBySignal));
    bad = bad(struct2array(traceParity.mismatchBySignal)>0);
    error("isr:runSimulinkFaultCampaign:TraceMismatch", ...
        "%d model/oracle mismatches in: %s", ...
        traceParity.totalMismatches, strjoin(bad, ", "));
end

resetRows = find(rowMeta.is_reset);
liveRows = find(~rowMeta.is_reset);
assert(all(modelOutput(resetRows, outputColumn(outputNames,"consume"))==0));
assert(all(modelOutput(resetRows, outputColumn(outputNames,"queue_len"))==0));
assert(all(modelOutput(resetRows, outputColumn(outputNames,"queue_sent_count"))==0));
assert(all(modelOutput(resetRows, outputColumn(outputNames,"safe_termination"))==0));
assert(all(modelOutput(resetRows, outputColumn(outputNames,"active_family_id"))==0));

[trialTable, summaryTable, configurationTable, transitionTable, aggregateChecks] = ...
    aggregateModelOutputs(modelOutput, outputNames, trialDefs, configurations, ...
        faults, trialsPerFault, inputAudit);

writetable(trialTable, fullfile(resultsDir, "fault_trials.csv"));
writetable(summaryTable, fullfile(resultsDir, "fault_summary.csv"));
writetable(configurationTable, fullfile(resultsDir, "fault_configuration_summary.csv"));
writetable(transitionTable, fullfile(resultsDir, "transition_counts.csv"));
evidence = writeModelEvidence(resultsDir,inputData,modelOutput,rowMeta, ...
    trialDefs,outputNames);
aggregateChecks.global.stepwiseOracleParity = traceParity.totalMismatches==0;
aggregateChecks.global.smokeLoggingParity = smokeParity.totalMismatches==0;
aggregateChecks.global.resetRowsEqualTrials = numel(resetRows)==height(trialTable);
aggregateChecks.global.modelRowsExactlyResetPlusLive = ...
    size(modelOutput,1)==height(trialTable)+sum(trialTable.steps);
aggregateChecks.global.qualityGateJoinParity = qualityGateMismatches==0;
aggregateChecks.global.modelFamilyAuditZero = sum(modelOutput(liveRows, ...
    outputColumn(outputNames,"family_violation")))==0;
aggregateChecks.global.modelDuplicateTupleAuditZero = sum(modelOutput(liveRows, ...
    outputColumn(outputNames,"duplicate_tuple_violation")))==0;
if ~all(cell2mat(struct2cell(aggregateChecks.global)))
    error("isr:runSimulinkFaultCampaign:FinalChecks", ...
        "One or more final Simulink execution checks failed.");
end

modelHash = fileSha256(modelPath);
summary = struct();
summary.schemaVersion = "3.0";
summary.generatedUtc = char(datetime("now", "TimeZone", "UTC", ...
    "Format", "yyyy-MM-dd'T'HH:mm:ss'Z'"));
summary.execution_engine = "Simulink";
summary.model = string(modelPath);
summary.model_sha256 = modelHash;
summary.model_simulation_count = 2;
summary.model_output_rows = size(modelOutput,1);
summary.model_live_output_rows = numel(liveRows);
summary.model_reset_rows = numel(resetRows);
summary.model_outport_count = numel(outputNames);
summary.model_outports = outputNames;
summary.model_output_origin = ...
    "SimulationOutput.yout root outports; standalone oracle values are assertion-only";
summary.stepwise_oracle_mismatches = traceParity.totalMismatches;
summary.stepwise_oracle_max_abs_error = traceParity.maxAbsBySignal;
summary.stepwise_oracle_mismatches_by_signal = traceParity.mismatchBySignal;
summary.smoke_stepwise_oracle_mismatches = smokeParity.totalMismatches;
summary.same_uid_retry_violations = sum(modelOutput(liveRows, ...
    outputColumn(outputNames,"family_violation")));
summary.duplicate_tuple_mismatches = sum(modelOutput(liveRows, ...
    outputColumn(outputNames,"duplicate_tuple_violation")));
summary.input_same_uid_retry_violations = inputAudit.same_uid_retry_violations;
summary.input_duplicate_tuple_mismatches = inputAudit.duplicate_tuple_mismatches;
summary.input = struct( ...
    "rows", size(inputData,1), "width", size(inputData,2), ...
    "resetBoundaryPerTrial", true, ...
    "scoreAndMetricJoin", "components_1000.csv INNER JOIN joint_table.csv ON uid+condition", ...
    "storedVsCircuitQMaxAbs", sourceInfo.maxStoredVsRecomputedQ, ...
    "storedVsCircuitQGateMismatches", qualityGateMismatches, ...
    "familySemantics", [ ...
        "A new event selects a dataset patch UID and receives a new trial-local episode ID. " ...
        "REOBSERVE, CAPTURE_RETRY, and STORAGE_RETRY resample an actual condition tuple " ...
        "only within that dataset patch UID family. " ...
        "ACCEPT or ESCALATE closes the family. Exact duplicates replay the immediately " ...
        "preceding frame ID, UID, condition, V, C, clip fraction, and score."], ...
    "columns", inputColumnDescription());
summary.definitions = struct( ...
    "audit_attempt", "model consume/audit outport asserted for a unique frame ID", ...
    "image_retained", ["modeled storage-success outcome flag; no image payload " ...
        "or filesystem write is exercised"], ...
    "complete_retained", ["modeled storage-and-metadata-success outcome flag; " ...
        "no record payload or filesystem write is exercised"]);
summary.evidence = evidence;
summary.source = sourceInfo;
summary.checks = aggregateChecks.global;
summary.checksByConfiguration = table2struct(aggregateChecks.byConfiguration);
summary.configurations = table2struct(configurationTable);
summary.rows = table2struct(summaryTable);
summary.transitions = table2struct(transitionTable);
writeJson(fullfile(resultsDir, "fault_summary.json"), summary);

fprintf("[fault] Simulink full campaign: %d trials, %d reset + %d live rows, %d outports\n", ...
    height(trialTable), numel(resetRows), numel(liveRows), numel(outputNames));
fprintf("[fault] yout-only aggregate; oracle mismatches=%d, family violations=%d, duplicate tuple mismatches=%d\n", ...
    summary.stepwise_oracle_mismatches, summary.same_uid_retry_violations, ...
    summary.duplicate_tuple_mismatches);
disp(configurationTable);
clear modelCleanup
closeModel("inspection_mil");
end

function [inputData, expected, meta, trialDefs, audit] = generateCampaignInput( ...
        joint, qReference, configurations, faults, trialsPerFault, horizon, outputNames)
baseSeed = 20260808;
maxRows = numel(configurations)*numel(faults)*trialsPerFault*(horizon+1);
inputData = zeros(maxRows,18);
expected = zeros(maxRows,numel(outputNames));
meta = struct( ...
    "is_reset", false(maxRows,1), ...
    "is_duplicate", false(maxRows,1), ...
    "continuation_required", false(maxRows,1), ...
    "trial_index", zeros(maxRows,1), ...
    "trial_step", zeros(maxRows,1), ...
    "configuration", strings(maxRows,1), ...
    "fault", strings(maxRows,1), ...
    "trial", zeros(maxRows,1), ...
    "family_id", zeros(maxRows,1), ...
    "uid", strings(maxRows,1), ...
    "condition", strings(maxRows,1));
nTrials = numel(configurations)*numel(faults)*trialsPerFault;
trialDefs = repmat(emptyTrialDefinition(),nTrials,1);

keys = joint.uid + "|" + joint.condition;
keyToRow = containers.Map(cellstr(keys),num2cell(1:height(joint)));

row = 0;
trialIndex = 0;
sameUidViolations = 0;
duplicateTupleMismatches = 0;
for c = 1:numel(configurations)
    cfgPoint = configurations(c);
    for f = 1:numel(faults)
        fault = faults(f);
        for trial = 1:trialsPerFault
            trialIndex = trialIndex + 1;
            seed = baseSeed + cfgPoint.seedOffset + 100000*f + trial;
            stream = RandStream("mt19937ar","Seed",seed);
            policyCfg = struct("qMin",0.98,"delta",cfgPoint.delta, ...
                "marginMin",cfgPoint.marginMin,"legacyTau",0.998244, ...
                "NMax",uint16(2),"CMax",uint16(3),"SMax",uint16(3));
            queueMax = 16;
            if fault=="queue_overflow", queueMax=8; end
            queueCfg = struct("QMax",uint16(queueMax),"AMax",uint16(3));
            if fault=="link_outage"
                pGB=0.08; pBG=0.15;
            elseif fault=="queue_overflow"
                pGB=1.0; pBG=0.0;
            else
                pGB=0.01; pBG=0.60;
            end

            row = row + 1;
            resetRow = row;
            inputData(row,[6 7 14 15 16 17]) = ...
                [cfgPoint.delta cfgPoint.marginMin queueMax pGB pBG 1];
            expected(row,:) = resetExpected(inputData(row,:),qReference,outputNames);
            meta.is_reset(row)=true;
            meta.condition(row)="RESET";
            meta.trial_index(row)=trialIndex;
            meta.configuration(row)=string(cfgPoint.name);
            meta.fault(row)=fault;
            meta.trial(row)=trial;

            policyState=[]; queueState=[]; badLink=false;
            familyOpen=false; activeUid=""; activeFamilyId=0;
            familySequence=0;
            modelActiveFamily=0;
            lastJointRow=0; lastMetadataOk=true;
            captureBurstStart=12+randi(stream,5);
            storageBurstStart=14+randi(stream,5);
            localSameUidViolations=0;
            localDuplicateTupleMismatches=0;
            executedSteps=0;
            startRow=row+1;

            for k=1:horizon
                executedSteps=k;
                candidateRow=randi(stream,height(joint)); % consumed even for duplicate
                isDuplicate=(mod(k,25)==0);
                continuationRequired=familyOpen;
                if isDuplicate
                    jointRow=lastJointRow;
                    if jointRow==0, error("duplicate requested before a source tuple exists"); end
                    obsId=k-1;
                else
                    candidateCondition=joint.condition(candidateRow);
                    if familyOpen
                        jointRow=keyToRow(char(activeUid+"|"+candidateCondition));
                        if joint.uid(jointRow)~=activeUid
                            localSameUidViolations=localSameUidViolations+1;
                        end
                    else
                        jointRow=candidateRow;
                        activeUid=joint.uid(jointRow);
                        familySequence=familySequence+1;
                        activeFamilyId=familySequence;
                        familyOpen=true;
                        modelActiveFamily=activeFamilyId;
                    end
                    obsId=k;
                end

                obsValid=true; storageOk=true; metadataOk=true;
                switch fault
                    case "capture"
                        obsValid=~(k>=captureBurstStart && k<captureBurstStart+3);
                    case "storage"
                        storageOk=~(k>=storageBurstStart && k<storageBurstStart+3);
                    case "metadata"
                        candidateMetadataOk=rand(stream)>=0.15;
                        if isDuplicate
                            metadataOk=lastMetadataOk;
                        else
                            metadataOk=candidateMetadataOk;
                        end
                end

                if isDuplicate
                    previousInput=inputData(row,:);
                    tupleNow=[obsId joint.lap_var(jointRow) joint.rms_contrast(jointRow) ...
                        joint.clip_frac(jointRow) joint.damage_score(jointRow) activeFamilyId];
                    tuplePrevious=[previousInput(1:5) previousInput(18)];
                    localDuplicateTupleMismatches=localDuplicateTupleMismatches + ...
                        double(~isequal(tupleNow,tuplePrevious) || ...
                        joint.uid(jointRow)~=meta.uid(row) || ...
                        joint.condition(jointRow)~=meta.condition(row));
                end

                q=isr.qualityScore(joint.lap_var(jointRow), ...
                    joint.rms_contrast(jointRow),joint.clip_frac(jointRow),qReference);
                obs=struct("id",uint64(obsId),"qImage",q, ...
                    "score",joint.damage_score(jointRow),"obsValid",obsValid, ...
                    "storageOk",storageOk,"metadataOk",metadataOk, ...
                    "configValid",true,"planComplete",false);
                [policyState,pOut]=isr.policyStep(policyState,obs,policyCfg);

                if fault=="queue_overflow"
                    linkAvailable=false;
                    badLink=true;
                    uGE=0;
                else
                    uGE=rand(stream);
                    [badLink,linkAvailable]=gilbertElliottStep(badLink,uGE,pGB,pBG);
                end
                hasQueued=~isemptyQueue(queueState);
                ackPulse=hasQueued && linkAvailable && rand(stream)<0.85;
                ackTimeout=hasQueued && (~ackPulse || rand(stream)<0.05);
                [queueState,qOut]=isr.queueStep(queueState,pOut.queueEventId, ...
                    pOut.enqueue,ackPulse,ackTimeout,linkAvailable,queueCfg);

                row=row+1;
                inputData(row,:)=[double(obsId),joint.lap_var(jointRow), ...
                    joint.rms_contrast(jointRow),joint.clip_frac(jointRow), ...
                    joint.damage_score(jointRow),cfgPoint.delta,cfgPoint.marginMin, ...
                    double(obsValid),double(storageOk),double(metadataOk),uGE, ...
                    double(ackPulse),double(ackTimeout),queueMax,pGB,pBG,0,activeFamilyId];
                expected(row,:)=liveExpected(inputData(row,:),q,pOut,queueState,qOut, ...
                    linkAvailable,badLink,modelActiveFamily,outputNames);
                meta.is_duplicate(row)=isDuplicate;
                meta.continuation_required(row)=continuationRequired;
                meta.trial_index(row)=trialIndex;
                meta.trial_step(row)=k;
                meta.configuration(row)=string(cfgPoint.name);
                meta.fault(row)=fault;
                meta.trial(row)=trial;
                meta.family_id(row)=activeFamilyId;
                meta.uid(row)=joint.uid(jointRow);
                meta.condition(row)=joint.condition(jointRow);

                if isDuplicate
                    % The model ignores the replay before changing family state.
                elseif any(pOut.transition==["ACCEPT_POSITIVE","ACCEPT_NEGATIVE","ESCALATE"])
                    familyOpen=false;
                elseif pOut.safeTermination
                    familyOpen=false;
                elseif ~any(pOut.transition==["REOBSERVE","CAPTURE_RETRY","STORAGE_RETRY"])
                    error("Unexpected nonterminal family transition %s",pOut.transition);
                end
                lastJointRow=jointRow;
                lastMetadataOk=metadataOk;
                if pOut.safeTermination, break; end
            end

            sameUidViolations=sameUidViolations+localSameUidViolations;
            duplicateTupleMismatches=duplicateTupleMismatches+localDuplicateTupleMismatches;
            trialDefs(trialIndex)=struct( ...
                "configuration",string(cfgPoint.name),"delta",cfgPoint.delta, ...
                "margin_min",cfgPoint.marginMin,"seed_offset",cfgPoint.seedOffset, ...
                "fault",fault,"trial",trial,"seed",seed, ...
                "reset_row",resetRow,"start_row",startRow,"row_count",executedSteps, ...
                "input_same_uid_retry_violations",localSameUidViolations, ...
                "input_duplicate_tuple_mismatches",localDuplicateTupleMismatches);
        end
    end
end

inputData=inputData(1:row,:);
expected=expected(1:row,:);
names=fieldnames(meta);
for k=1:numel(names), meta.(names{k})=meta.(names{k})(1:row,:); end
resetRows=[trialDefs.reset_row]';
assert(numel(resetRows)==nTrials && numel(unique(resetRows))==nTrials, ...
    "reset rows are not one-to-one with trials");
coverage=zeros(row,1);
for t=1:nTrials
    idx=trialDefs(t).start_row:(trialDefs(t).start_row+trialDefs(t).row_count-1);
    coverage(idx)=coverage(idx)+1;
    assert(inputData(trialDefs(t).reset_row,17)==1, ...
        "trial reset row does not assert reset");
    expectedQMax=16;
    if trialDefs(t).fault=="queue_overflow", expectedQMax=8; end
    assert(all(inputData(idx,14)==expectedQMax),"unexpected QMax in trial slice");
end
assert(all(coverage(meta.is_reset)==0) && all(coverage(~meta.is_reset)==1), ...
    "trial slices overlap or fail to cover every live model row exactly once");
audit=struct("same_uid_retry_violations",sameUidViolations, ...
    "duplicate_tuple_mismatches",duplicateTupleMismatches);
assert(audit.same_uid_retry_violations==0,"same-UID retry input invariant failed");
assert(audit.duplicate_tuple_mismatches==0,"duplicate tuple input invariant failed");
end

function values = resetExpected(inputRow,qReference,outputNames)
q=isr.qualityScore(inputRow(2),inputRow(3),inputRow(4),qReference);
d=isr.monitorDecision(inputRow(5),inputRow(6),inputRow(7),q,0.98,0.998244);
values=zeros(1,numel(outputNames));
values(outputColumn(outputNames,"q_image"))=q;
values(outputColumn(outputNames,"decision_margin"))=d.decisionMargin;
values(outputColumn(outputNames,"fused_reject"))=double(d.fusedReject);
values(outputColumn(outputNames,"selected_q"))=-1;
values(outputColumn(outputNames,"ack_timeout"))=inputRow(13);
values(outputColumn(outputNames,"link_available"))=1;
values(outputColumn(outputNames,"legacy_confidence"))=d.legacyConfidence;
values(outputColumn(outputNames,"legacy_reject"))=double(d.legacyReject);
end

function values = liveExpected(inputRow,q,pOut,queueState,qOut, ...
        linkAvailable,badLink,activeFamilyId,outputNames)
d=isr.monitorDecision(inputRow(5),inputRow(6),inputRow(7),q,0.98,0.998244);
transitionId=transitionToId(pOut.transition);
if pOut.selectedValid
    selectedQ=pOut.selectedQ;
    selectedScore=pOut.selectedScore;
    selectedId=double(pOut.selectedObsId);
else
    selectedQ=-1; selectedScore=0; selectedId=0;
end
if isempty(queueState)
    sentCount=0;
else
    sentCount=double(queueState.sentCount);
end
values=[ ...
    q, ...                                      % q_image
    d.decisionMargin, ...                       % decision_margin
    double(d.fusedReject), ...                  % fused_reject
    double(pOut.consumed), ...                  % consume
    double(pOut.audit), ...                     % audit_record
    double(pOut.imageRetained), ...             % image_retained
    double(pOut.completeRetention), ...          % complete_retained
    double(pOut.damageEvent), ...                % damage_event
    double(pOut.humanReview), ...                % human_review
    double(pOut.safeTermination), ...            % safe_termination
    transitionId,selectedQ,selectedScore,selectedId, ...
    double(pOut.enqueue),double(qOut.queueLen),double(qOut.overflow), ...
    sentCount,double(qOut.headId),double(inputRow(12)~=0 && linkAvailable), ...
    double(inputRow(13)~=0),double(qOut.timeoutIgnoredByAck), ...
    double(qOut.ackProcessed),double(qOut.timeoutProcessed), ...
    double(qOut.enqueued),double(linkAvailable),double(badLink), ...
    d.legacyConfidence,double(d.legacyReject),activeFamilyId,0,0];
assert(numel(values)==numel(outputNames));
end

function matrix = simulateModel(model,inputData,outputNames)
nRows=size(inputData,1);
time=(0:nRows-1)';
external=timeseries(inputData,time);
simIn=Simulink.SimulationInput(model);
simIn=simIn.setExternalInput(external);
simIn=simIn.setModelParameter("StopTime",num2str(nRows-1), ...
    "SaveOutput","on","OutputSaveName","yout","SaveFormat","Dataset", ...
    "ReturnWorkspaceOutputs","on");
simOut=sim(simIn);
dataset=simOut.yout;
if ~isa(dataset,"Simulink.SimulationData.Dataset")
    error("isr:runSimulinkFaultCampaign:MissingYout", ...
        "Expected SimulationOutput.yout Dataset, got %s",class(dataset));
end
if dataset.numElements~=numel(outputNames)
    error("isr:runSimulinkFaultCampaign:OutportCount", ...
        "Expected %d root outports, got %d",numel(outputNames),dataset.numElements);
end
matrix=zeros(nRows,numel(outputNames));
for k=1:numel(outputNames)
    element=dataset{k};
    actualName=string(element.Name);
    if actualName~=outputNames(k)
        error("isr:runSimulinkFaultCampaign:OutportOrder", ...
            "yout element %d is '%s', expected '%s'",k,actualName,outputNames(k));
    end
    data=element.Values.Data;
    data=reshape(data,[],1);
    if numel(data)~=nRows
        error("isr:runSimulinkFaultCampaign:OutportRows", ...
            "Outport %s has %d rows, expected %d",outputNames(k),numel(data),nRows);
    end
    matrix(:,k)=double(data);
end
end

function report = compareTrace(actual,expected,outputNames)
if ~isequal(size(actual),size(expected))
    error("isr:runSimulinkFaultCampaign:TraceSize", ...
        "Actual and expected trace sizes differ.");
end
tolerance=zeros(1,numel(outputNames));
continuous=["q_image","decision_margin","selected_q","selected_score", ...
    "legacy_confidence"];
for name=continuous
    tolerance(outputColumn(outputNames,name))=2e-12;
end
maxAbs=struct();
mismatch=struct();
total=0;
for k=1:numel(outputNames)
    difference=abs(actual(:,k)-expected(:,k));
    bad=~isfinite(difference) | difference>tolerance(k);
    field=char(outputNames(k));
    maxAbs.(field)=max(difference);
    mismatch.(field)=sum(bad);
    total=total+sum(bad);
end
report=struct("totalMismatches",total,"maxAbsBySignal",maxAbs, ...
    "mismatchBySignal",mismatch);
end

function evidence=writeModelEvidence(resultsDir,inputData,modelOutput,meta,trialDefs,outputNames)
nRows=size(inputData,1);
model_row=(1:nRows)';
metadata=table(model_row,meta.trial_index,meta.configuration,meta.fault, ...
    meta.trial,meta.trial_step,meta.is_reset,meta.is_duplicate, ...
    meta.continuation_required,meta.uid,meta.condition, ...
    'VariableNames',{'model_row','trial_index','configuration','fault', ...
    'trial','trial_step','is_reset','is_duplicate','continuation_required', ...
    'dataset_patch_uid','condition'});
inputNames={'frame_id','lap_var','rms_contrast','clip_frac','damage_score', ...
    'delta','margin_min','obs_valid','storage_ok','metadata_ok','u_ge', ...
    'ack_pulse','ack_timeout_pulse','queue_max','p_gb','p_bg','reset', ...
    'family_episode_id'};
stimulus=[metadata array2table(inputData,'VariableNames',inputNames)];
stimulusPath=fullfile(resultsDir,"mil_stimulus_index.csv");
writetable(stimulus,stimulusPath);

traceMetadata=metadata(:,{'model_row','trial_index','configuration','fault', ...
    'trial','trial_step','is_reset'});
trace=[traceMetadata array2table(modelOutput,'VariableNames',cellstr(outputNames))];
tracePath=fullfile(resultsDir,"mil_yout_trace.csv");
writetable(trace,tracePath);

assert(height(stimulus)==nRows && height(trace)==nRows);
assert(numel(trialDefs)==sum(meta.is_reset));
evidence=struct( ...
    "stimulusCsv",string(stimulusPath), ...
    "stimulusRows",height(stimulus),"stimulusColumns",width(stimulus), ...
    "stimulusSha256",fileSha256(stimulusPath), ...
    "youtTraceCsv",string(tracePath), ...
    "youtTraceRows",height(trace),"youtTraceColumns",width(trace), ...
    "youtTraceSha256",fileSha256(tracePath));
end

function [trialTable,summaryTable,configurationTable,transitionTable,checks] = ...
        aggregateModelOutputs(modelOutput,outputNames,trialDefs,configurations, ...
        faults,trialsPerFault,inputAudit)
nTrials=numel(trialDefs);
rows=repmat(emptyTrial(),nTrials,1);
transitionCounts=containers.Map('KeyType','char','ValueType','double');
for t=1:nTrials
    def=trialDefs(t);
    idx=def.start_row:(def.start_row+def.row_count-1);
    y=modelOutput(idx,:);
    transitionIds=uint8(y(:,outputColumn(outputNames,"transition_id")));
    for transitionId=transitionIds'
        transition=transitionFromId(transitionId);
        key=char(def.configuration+"|"+def.fault+"|"+transition);
        if isKey(transitionCounts,key)
            transitionCounts(key)=transitionCounts(key)+1;
        else
            transitionCounts(key)=1;
        end
    end
    consumed=sum(y(:,outputColumn(outputNames,"consume")));
    auditAttempts=sum(y(:,outputColumn(outputNames,"audit_record")));
    imageRetained=sum(y(:,outputColumn(outputNames,"image_retained")));
    completeRetained=sum(y(:,outputColumn(outputNames,"complete_retained")));
    safeTermination=logical(y(end,outputColumn(outputNames,"safe_termination")));
    finalMode=deriveFinalMode(safeTermination,transitionIds(end));
    modelFamilyViolations=sum(y(:,outputColumn(outputNames,"family_violation")));
    modelDuplicateMismatches=sum(y(:,outputColumn(outputNames,"duplicate_tuple_violation")));
    assert(auditAttempts==consumed,"model audit-attempt invariant violated");
    assert(completeRetained<=imageRetained && imageRetained<=auditAttempts, ...
        "model retention flags exceed audit attempts");
    rows(t)=struct( ...
        "configuration",def.configuration,"delta",def.delta, ...
        "margin_min",def.margin_min,"seed_offset",def.seed_offset, ...
        "fault",def.fault,"trial",def.trial,"seed",def.seed, ...
        "steps",def.row_count,"consumed",consumed,"audit_attempts",auditAttempts, ...
        "audit_image_retained",imageRetained, ...
        "audit_complete_retained",completeRetained, ...
        "retention_failures",auditAttempts-imageRetained, ...
        "image_retention_pct",safePercent(imageRetained,auditAttempts), ...
        "complete_retention_pct",safePercent(completeRetained,auditAttempts), ...
        "damage_events",sum(y(:,outputColumn(outputNames,"damage_event"))), ...
        "human_reviews",sum(y(:,outputColumn(outputNames,"human_review"))), ...
        "duplicates_ignored",sum(transitionIds==1), ...
        "queue_overflow_step_count",sum(y(:,outputColumn(outputNames,"queue_overflow"))), ...
        "queue_overflow_total",sum(y(:,outputColumn(outputNames,"queue_overflow"))), ...
        "queue_sent",y(end,outputColumn(outputNames,"queue_sent_count")), ...
        "queue_remaining",y(end,outputColumn(outputNames,"queue_len")), ...
        "ack_timeout_coincidences",sum(y(:,outputColumn(outputNames,"ack_wins"))), ...
        "link_available_pct",100*mean(y(:,outputColumn(outputNames,"link_available"))), ...
        "safe_termination",safeTermination,"final_mode",finalMode, ...
        "result_origin","Simulink SimulationOutput.yout root outports", ...
        "simulink_reset_row",def.reset_row,"simulink_start_row",def.start_row, ...
        "simulink_row_count",def.row_count, ...
        "same_uid_retry_violations",modelFamilyViolations, ...
        "duplicate_tuple_mismatches",modelDuplicateMismatches, ...
        "input_same_uid_retry_violations",def.input_same_uid_retry_violations, ...
        "input_duplicate_tuple_mismatches",def.input_duplicate_tuple_mismatches);
end
trialTable=struct2table(rows);

summaryRows=repmat(emptySummary(),numel(configurations)*numel(faults),1);
sidx=0;
for c=1:numel(configurations)
    for f=1:numel(faults)
        sidx=sidx+1;
        mask=trialTable.delta==configurations(c).delta & trialTable.fault==faults(f);
        t=trialTable(mask,:);
        summaryRows(sidx)=makeSummaryRow(configurations(c),faults(f),t);
    end
end
summaryTable=struct2table(summaryRows);

[transitionTable,transitionTotal]=mapToTransitionTable(transitionCounts);
configurationRows=repmat(emptyConfigurationSummary(),numel(configurations),1);
checkRows=repmat(emptyConfigurationChecks(),numel(configurations),1);
for c=1:numel(configurations)
    cfg=configurations(c);
    t=trialTable(trialTable.delta==cfg.delta,:);
    s=summaryTable(summaryTable.delta==cfg.delta,:);
    tr=transitionTable(transitionTable.delta==cfg.delta,:);
    configurationRows(c)=makeConfigurationRow(cfg,t,tr,numel(faults));
    checkRows(c)=struct( ...
        "configuration",string(cfg.name),"delta",cfg.delta, ...
        "exactTrials",height(t)==numel(faults)*trialsPerFault, ...
        "exactTrialsPerFault",all(s.trials==trialsPerFault), ...
        "auditAttemptsEqualConsumed",all(t.audit_attempts==t.consumed), ...
        "retentionIsModeledSubset",all(t.audit_complete_retained<=t.audit_image_retained ...
            & t.audit_image_retained<=t.audit_attempts), ...
        "duplicatesExercised",sum(t.duplicates_ignored)>0, ...
        "captureSafeTermination",s.safe_termination_count(s.fault=="capture")==trialsPerFault, ...
        "storageSafeTermination",s.safe_termination_count(s.fault=="storage")==trialsPerFault, ...
        "metadataLossExercised",s.mean_complete_retention_pct(s.fault=="metadata")<100, ...
        "linkOutageExercised",s.mean_link_available_pct(s.fault=="link_outage")<95, ...
        "overflowExercised",s.total_overflow(s.fault=="queue_overflow")>0, ...
        "ackPriorityExercised",sum(t.ack_timeout_coincidences)>0, ...
        "sameUidRetryInvariant",sum(t.same_uid_retry_violations)==0, ...
        "duplicateTupleInvariant",sum(t.duplicate_tuple_mismatches)==0, ...
        "transitionsRecorded",sum(tr.count)>0);
end
configurationTable=struct2table(configurationRows);
checkTable=struct2table(checkRows);

legacySeedsExpected=zeros(numel(faults)*trialsPerFault,1);
kSeed=0;
for f=1:numel(faults)
    for trial=1:trialsPerFault
        kSeed=kSeed+1;
        legacySeedsExpected(kSeed)=20260808+100000*f+trial;
    end
end
legacySeedsActual=sort(trialTable.seed(trialTable.delta==0.5));
globalChecks=struct( ...
    "exactTrialCount",height(trialTable)==numel(configurations)*numel(faults)*trialsPerFault, ...
    "twoConfigurations",numel(unique(trialTable.delta))==2, ...
    "allConfigurationAssertions",allConfigurationChecks(checkTable), ...
    "legacyDelta050SeedsPreserved",isequal(sort(legacySeedsExpected),legacySeedsActual), ...
    "pairedCommonRandomNumbers",isequal(sort(trialTable.seed(trialTable.delta==0.3)),legacySeedsActual), ...
    "frozenMarginsPresent",all(abs(configurationTable.margin_min-[0.298584;0.498244])<1e-12), ...
    "transitionTotalEqualsLiveRows",transitionTotal==sum(trialTable.steps), ...
    "executionOriginIsSimulink",all(trialTable.result_origin=="Simulink SimulationOutput.yout root outports"), ...
    "sameUidRetryViolationsZero",sum(trialTable.same_uid_retry_violations)==0 ...
        && inputAudit.same_uid_retry_violations==0, ...
    "duplicateTupleMismatchesZero",sum(trialTable.duplicate_tuple_mismatches)==0 ...
        && inputAudit.duplicate_tuple_mismatches==0);
if ~all(cell2mat(struct2cell(globalChecks)))
    error("isr:runSimulinkFaultCampaign:AggregateInvariant", ...
        "One or more Simulink aggregate checks failed.");
end
checks=struct("global",globalChecks,"byConfiguration",checkTable);
end

function row=makeSummaryRow(cfg,fault,t)
row=struct( ...
    "configuration",string(cfg.name),"delta",cfg.delta,"margin_min",cfg.marginMin, ...
    "fault",fault,"trials",height(t),"total_consumed",sum(t.consumed), ...
    "total_audit_attempts",sum(t.audit_attempts), ...
    "total_image_retained",sum(t.audit_image_retained), ...
    "total_complete_retained",sum(t.audit_complete_retained), ...
    "median_consumed",median(t.consumed), ...
    "mean_image_retention_pct",mean(t.image_retention_pct), ...
    "mean_complete_retention_pct",mean(t.complete_retention_pct), ...
    "total_overflow",sum(t.queue_overflow_total),"total_sent",sum(t.queue_sent), ...
    "mean_queue_remaining",mean(t.queue_remaining), ...
    "safe_termination_count",sum(t.safe_termination), ...
    "safe_termination_pct",100*mean(t.safe_termination), ...
    "total_damage_events",sum(t.damage_events), ...
    "total_human_reviews",sum(t.human_reviews), ...
    "total_duplicates_ignored",sum(t.duplicates_ignored), ...
    "ack_timeout_coincidences",sum(t.ack_timeout_coincidences), ...
    "mean_link_available_pct",mean(t.link_available_pct), ...
    "same_uid_retry_violations",sum(t.same_uid_retry_violations), ...
    "duplicate_tuple_mismatches",sum(t.duplicate_tuple_mismatches));
end

function row=makeConfigurationRow(cfg,t,tr,faultCount)
row=struct( ...
    "configuration",string(cfg.name),"delta",cfg.delta,"margin_min",cfg.marginMin, ...
    "seed_offset",cfg.seedOffset,"trials",height(t),"fault_types",faultCount, ...
    "total_consumed",sum(t.consumed),"total_audit_attempts",sum(t.audit_attempts), ...
    "total_image_retained",sum(t.audit_image_retained), ...
    "total_complete_retained",sum(t.audit_complete_retained), ...
    "weighted_image_retention_pct",safePercent(sum(t.audit_image_retained),sum(t.audit_attempts)), ...
    "weighted_complete_retention_pct",safePercent(sum(t.audit_complete_retained),sum(t.audit_attempts)), ...
    "total_overflow",sum(t.queue_overflow_total),"total_sent",sum(t.queue_sent), ...
    "safe_termination_count",sum(t.safe_termination), ...
    "total_damage_events",sum(t.damage_events), ...
    "total_human_reviews",sum(t.human_reviews), ...
    "total_duplicates_ignored",sum(t.duplicates_ignored), ...
    "ack_timeout_coincidences",sum(t.ack_timeout_coincidences), ...
    "same_uid_retry_violations",sum(t.same_uid_retry_violations), ...
    "duplicate_tuple_mismatches",sum(t.duplicate_tuple_mismatches), ...
    "transition_count",sum(tr.count));
end

function row=emptyTrialDefinition()
row=struct("configuration","","delta",0,"margin_min",0,"seed_offset",0, ...
    "fault","","trial",0,"seed",0,"reset_row",0,"start_row",0, ...
    "row_count",0,"input_same_uid_retry_violations",0, ...
    "input_duplicate_tuple_mismatches",0);
end

function row=emptyTrial()
row=struct("configuration","","delta",0,"margin_min",0,"seed_offset",0, ...
    "fault","","trial",0,"seed",0,"steps",0,"consumed",0, ...
    "audit_attempts",0,"audit_image_retained",0,"audit_complete_retained",0, ...
    "retention_failures",0,"image_retention_pct",0,"complete_retention_pct",0, ...
    "damage_events",0,"human_reviews",0,"duplicates_ignored",0, ...
    "queue_overflow_step_count",0,"queue_overflow_total",0,"queue_sent",0, ...
    "queue_remaining",0,"ack_timeout_coincidences",0,"link_available_pct",0, ...
    "safe_termination",false,"final_mode","","result_origin","", ...
    "simulink_reset_row",0,"simulink_start_row",0,"simulink_row_count",0, ...
    "same_uid_retry_violations",0,"duplicate_tuple_mismatches",0, ...
    "input_same_uid_retry_violations",0,"input_duplicate_tuple_mismatches",0);
end

function row=emptySummary()
row=struct("configuration","","delta",0,"margin_min",0,"fault","", ...
    "trials",0,"total_consumed",0,"total_audit_attempts",0, ...
    "total_image_retained",0,"total_complete_retained",0,"median_consumed",0, ...
    "mean_image_retention_pct",0,"mean_complete_retention_pct",0, ...
    "total_overflow",0,"total_sent",0,"mean_queue_remaining",0, ...
    "safe_termination_count",0,"safe_termination_pct",0, ...
    "total_damage_events",0,"total_human_reviews",0, ...
    "total_duplicates_ignored",0,"ack_timeout_coincidences",0, ...
    "mean_link_available_pct",0,"same_uid_retry_violations",0, ...
    "duplicate_tuple_mismatches",0);
end

function row=emptyConfigurationSummary()
row=struct("configuration","","delta",0,"margin_min",0,"seed_offset",0, ...
    "trials",0,"fault_types",0,"total_consumed",0,"total_audit_attempts",0, ...
    "total_image_retained",0,"total_complete_retained",0, ...
    "weighted_image_retention_pct",0,"weighted_complete_retention_pct",0, ...
    "total_overflow",0,"total_sent",0,"safe_termination_count",0, ...
    "total_damage_events",0,"total_human_reviews",0, ...
    "total_duplicates_ignored",0,"ack_timeout_coincidences",0, ...
    "same_uid_retry_violations",0,"duplicate_tuple_mismatches",0, ...
    "transition_count",0);
end

function row=emptyConfigurationChecks()
row=struct("configuration","","delta",0,"exactTrials",false, ...
    "exactTrialsPerFault",false,"auditAttemptsEqualConsumed",false, ...
    "retentionIsModeledSubset",false,"duplicatesExercised",false, ...
    "captureSafeTermination",false,"storageSafeTermination",false, ...
    "metadataLossExercised",false,"linkOutageExercised",false, ...
    "overflowExercised",false,"ackPriorityExercised",false, ...
    "sameUidRetryInvariant",false,"duplicateTupleInvariant",false, ...
    "transitionsRecorded",false);
end

function tf=allConfigurationChecks(checkTable)
tf=true;
skip=["configuration","delta"];
names=setdiff(string(checkTable.Properties.VariableNames),skip,"stable");
for name=names
    tf=tf && all(logical(checkTable.(name)));
end
end

function names=modelOutputNames()
names=["q_image","decision_margin","fused_reject","consume", ...
    "audit_record","image_retained","complete_retained","damage_event", ...
    "human_review","safe_termination","transition_id","selected_q", ...
    "selected_score","selected_obs_id","enqueue","queue_len", ...
    "queue_overflow","queue_sent_count","queue_head_id","ack_received", ...
    "ack_timeout","ack_wins","ack_processed","timeout_processed", ...
    "queue_enqueued","link_available","link_state","legacy_confidence", ...
    "legacy_reject","active_family_id","family_violation", ...
    "duplicate_tuple_violation"];
end

function descriptions=inputColumnDescription()
descriptions=[ ...
    "1 frame/attempt ID (duplicate detection)", ...
    "2 measured Laplacian variance V", ...
    "3 measured RMS contrast C", ...
    "4 measured clipped-pixel fraction", ...
    "5 damage score", ...
    "6 classifier delta", ...
    "7 minimum decision margin", ...
    "8 observation-valid flag", ...
    "9 storage-success flag", ...
    "10 metadata-success flag", ...
    "11 Gilbert-Elliott random variate", ...
    "12 ACK pulse", ...
    "13 independent ACK-timeout pulse", ...
    "14 FIFO Qmax (8 or 16)", ...
    "15 Gilbert-Elliott pGB", ...
    "16 Gilbert-Elliott pBG", ...
    "17 trial reset", ...
    "18 trial-local inspection episode ID"];
end

function id=transitionToId(name)
switch string(name)
    case "DUPLICATE_IGNORED", id=1;
    case "CAPTURE_RETRY", id=2;
    case "SAFE_CAPTURE", id=3;
    case "STORAGE_RETRY", id=4;
    case "SAFE_STORAGE", id=5;
    case "REOBSERVE", id=6;
    case "ESCALATE", id=7;
    case "ACCEPT_POSITIVE", id=8;
    case "ACCEPT_NEGATIVE", id=9;
    otherwise, id=0;
end
end

function name=transitionFromId(id)
names=["NONE","DUPLICATE_IGNORED","CAPTURE_RETRY","SAFE_CAPTURE", ...
    "STORAGE_RETRY","SAFE_STORAGE","REOBSERVE","ESCALATE", ...
    "ACCEPT_POSITIVE","ACCEPT_NEGATIVE"];
index=double(id)+1;
if index<1 || index>numel(names), name="UNKNOWN"; else, name=names(index); end
end

function mode=deriveFinalMode(safeTermination,transitionId)
if safeTermination
    mode="SAFE_TERMINATION";
elseif transitionId==6
    mode="REOBSERVATION";
elseif transitionId==4
    mode="EVENT_RECORDING";
else
    mode="OBSERVATION";
end
end

function column=outputColumn(outputNames,name)
column=find(outputNames==string(name),1);
if isempty(column), error("Unknown output %s",name); end
end

function [bad,available]=gilbertElliottStep(bad,u,pGB,pBG)
if bad
    if u<pBG, bad=false; end
else
    if u<pGB, bad=true; end
end
available=~bad;
end

function tf=isemptyQueue(state)
tf=isempty(state) || isempty(state.items);
end

function pct=safePercent(numerator,denominator)
if denominator==0, pct=NaN; else, pct=100*numerator/denominator; end
end

function [tableOut,total]=mapToTransitionTable(map)
keysList=string(keys(map));
counts=cell2mat(values(map));
configuration=strings(numel(keysList),1);
delta=zeros(numel(keysList),1);
fault=strings(numel(keysList),1);
transition=strings(numel(keysList),1);
for k=1:numel(keysList)
    parts=split(keysList(k),"|");
    configuration(k)=parts(1);
    if parts(1)=="delta_030", delta(k)=0.30; else, delta(k)=0.50; end
    fault(k)=parts(2);
    transition(k)=parts(3);
end
count=counts(:);
tableOut=sortrows(table(configuration,delta,fault,transition,count), ...
    ["delta","fault","transition"]);
total=sum(count);
end

function value=fileSha256(path)
fid=fopen(path,"r");
if fid<0, error("Cannot read %s",path); end
cleanup=onCleanup(@() fclose(fid));
bytes=fread(fid,Inf,"*uint8");
md=java.security.MessageDigest.getInstance("SHA-256");
md.update(bytes);
digest=typecast(md.digest(),"uint8");
value=lower(string(reshape(dec2hex(digest,2).',1,[])));
end

function closeModel(model)
if bdIsLoaded(model), close_system(model,0); end
end

function writeJson(path,value)
text=jsonencode(value,"PrettyPrint",true);
fid=fopen(path,"w","n","UTF-8");
if fid<0, error("Cannot write %s",path); end
cleanup=onCleanup(@() fclose(fid));
fwrite(fid,text,"char");
end
