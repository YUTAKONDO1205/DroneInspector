function summary = runDeploymentReplay(resultsDir, opts)
%RUNDEPLOYMENTREPLAY Replay the deployment-format inference log through the model.
%   The recorded campaign stimulus is reused unchanged except for column 5,
%   the damage score, which is replaced by the score the deployment artifact
%   (crack_classifier_mobilenetv2.tflite) produced for the same
%   (dataset patch UID, condition) pair.  V, C and the clipped-pixel fraction
%   are untouched, so the input-quality gate sees identical pixels and any
%   behavioural difference is attributable to the classifier execution format.
%
%   The comparison baseline is the recorded trace of the training-format
%   (Keras) run, results/mil_yout_trace.csv.
%
%   No Spresense execution is involved.  The deployment log was produced on a
%   host CPU; see _analysis_and_design/results/deployment_inference.json.
%
%   The name-value arguments replay a *different* artifact's scores through the
%   identical stimulus and supervisor, so that two artifacts can be compared in
%   the same currency.  E19 uses them to replay the full-integer artifact that
%   E8 executed on the board:
%
%     runDeploymentReplay("", LogPath=".../int8_target_inference.csv", ...
%         ScoreColumn="score_int8", OutputTag="_int8", ...
%         ReplayFormat="TensorFlow Lite mnv2_full_int8_160.tflite (E8 target artifact)")

arguments
    resultsDir (1,1) string = ""
    opts.LogPath (1,1) string = ""
    opts.ScoreColumn (1,1) string = "score_tflite"
    opts.OutputTag (1,1) string = ""
    opts.ReplayFormat (1,1) string = ""
    opts.ClaimBoundary (1,1) string = ""
end

matlabDir = fileparts(mfilename("fullpath"));
if strlength(resultsDir) == 0
    resultsDir = fullfile(matlabDir, "results");
end
addpath(matlabDir);

stimulusPath = fullfile(resultsDir, "mil_stimulus_index.csv");
tracePath = fullfile(resultsDir, "mil_yout_trace.csv");
if strlength(opts.LogPath) == 0
    logPath = fullfile(fileparts(matlabDir), "_analysis_and_design", ...
        "results", "deployment_inference.csv");
else
    logPath = opts.LogPath;
end
for p = [stimulusPath, tracePath, logPath]
    if ~isfile(p)
        error("isr:runDeploymentReplay:Missing", "%s not found.", p);
    end
end

stimulus = readtable(stimulusPath, "TextType", "string");
trace = readtable(tracePath, "TextType", "string");
deployment = readtable(logPath, "TextType", "string");

isReset = logical(double(stimulus.is_reset));
key = stimulus.dataset_patch_uid + "|" + stimulus.condition;
deploymentKey = deployment.uid + "|" + deployment.condition;
scoreColumn = char(opts.ScoreColumn);
if ~ismember(scoreColumn, deployment.Properties.VariableNames)
    error("isr:runDeploymentReplay:MissingColumn", ...
        "%s has no column '%s'.", logPath, scoreColumn);
end
lookup = containers.Map(cellstr(deploymentKey), num2cell(deployment.(scoreColumn)));

inputColumns = ["frame_id", "lap_var", "rms_contrast", "clip_frac", ...
    "damage_score", "delta", "margin_min", "obs_valid", "storage_ok", ...
    "metadata_ok", "u_ge", "ack_pulse", "ack_timeout_pulse", "queue_max", ...
    "p_gb", "p_bg", "reset", "family_episode_id"];
inputData = zeros(height(stimulus), numel(inputColumns));
for k = 1:numel(inputColumns)
    inputData(:, k) = double(stimulus.(inputColumns(k)));
end

replaced = 0;
unmatched = 0;
maxScoreShift = 0;
for r = 1:height(stimulus)
    if isReset(r), continue; end
    k = char(key(r));
    if isKey(lookup, k)
        newScore = lookup(k);
        maxScoreShift = max(maxScoreShift, abs(newScore - inputData(r, 5)));
        inputData(r, 5) = newScore;
        replaced = replaced + 1;
    else
        unmatched = unmatched + 1;
    end
end
if unmatched ~= 0
    error("isr:runDeploymentReplay:Unmatched", ...
        "%d live stimulus rows had no deployment-format score.", unmatched);
end

outputNames = stateflowOutputNamesLocal();
modelPath = fullfile(matlabDir, "models", "inspection_sf.slx");
if ~isfile(modelPath)
    buildStateflowSupervisor(modelPath);
end
load_system(modelPath);
cleanup = onCleanup(@() closeQuiet("inspection_sf")); %#ok<NASGU>
set_param("inspection_sf", "SimulationCommand", "update");
actual = simulateModelLocal("inspection_sf", inputData, outputNames);

sharedOutputs = outputNames(1:end-1);
recorded = zeros(height(trace), numel(sharedOutputs));
for k = 1:numel(sharedOutputs)
    recorded(:, k) = double(trace.(sharedOutputs(k)));
end

live = ~isReset;
behaviour = ["transition_id", "damage_event", "human_review", "enqueue", ...
    "image_retained", "complete_retained", "safe_termination", ...
    "fused_reject", "consume", "audit_record", "queue_sent_count", ...
    "queue_overflow"];
differing = struct();
anyDifference = false(size(actual, 1), 1);
for name = behaviour
    col = find(sharedOutputs == name);
    d = actual(:, col) ~= recorded(:, col);
    differing.(char(name)) = sum(d & live);
    anyDifference = anyDifference | (d & live);
end

totals = struct();
for name = ["damage_event", "human_review", "enqueue", "safe_termination", ...
        "complete_retained"]
    col = find(sharedOutputs == name);
    totals.(char(name)) = struct( ...
        "training_format", sum(recorded(live, col)), ...
        "deployment_format", sum(actual(live, col)), ...
        "difference", sum(actual(live, col)) - sum(recorded(live, col)));
end

transitionCol = find(sharedOutputs == "transition_id");
transitionNames = ["DUPLICATE_IGNORED", "CAPTURE_RETRY", "SAFE_CAPTURE", ...
    "STORAGE_RETRY", "SAFE_STORAGE", "REOBSERVE", "ESCALATE", ...
    "ACCEPT_POSITIVE", "ACCEPT_NEGATIVE"];
transitionTable = table();
for id = 1:9
    transitionTable = [transitionTable; table(id, transitionNames(id), ...
        sum(recorded(live, transitionCol) == id), ...
        sum(actual(live, transitionCol) == id), ...
        sum(actual(live, transitionCol) == id) - sum(recorded(live, transitionCol) == id), ...
        'VariableNames', {'transition_id', 'transition', 'training_format', ...
        'deployment_format', 'difference'})]; %#ok<AGROW>
end
tag = opts.OutputTag;
writetable(transitionTable, ...
    fullfile(resultsDir, "deployment_replay_transitions" + tag + ".csv"));

perConfiguration = table();
for cfg = ["delta_030", "delta_050"]
    mask = live & stimulus.configuration == cfg;
    perConfiguration = [perConfiguration; table(cfg, sum(mask), ...
        sum(anyDifference & mask), ...
        sum(actual(mask, find(sharedOutputs == "damage_event"))) - ...
            sum(recorded(mask, find(sharedOutputs == "damage_event"))), ...
        sum(actual(mask, find(sharedOutputs == "human_review"))) - ...
            sum(recorded(mask, find(sharedOutputs == "human_review"))), ...
        'VariableNames', {'configuration', 'live_rows', 'rows_with_difference', ...
        'damage_event_difference', 'human_review_difference'})]; %#ok<AGROW>
end
writetable(perConfiguration, ...
    fullfile(resultsDir, "deployment_replay_by_configuration" + tag + ".csv"));

summary = struct();
summary.schemaVersion = "1.0";
summary.generatedUtc = char(datetime("now", "TimeZone", "UTC", ...
    "Format", "yyyy-MM-dd'T'HH:mm:ss'Z'"));
summary.model = string(modelPath);
summary.supervisor_implementation = "Stateflow chart";
summary.baseline_trace = string(tracePath);
summary.baseline_format = "Keras checkpoint ac3081...2e5c (training format)";
if strlength(opts.ReplayFormat) == 0
    summary.replay_format = "TensorFlow Lite crack_classifier_mobilenetv2.tflite";
else
    summary.replay_format = opts.ReplayFormat;
end
summary.replay_score_column = opts.ScoreColumn;
summary.deployment_log = string(logPath);
summary.scores_replaced = replaced;
summary.max_input_score_shift = maxScoreShift;
summary.live_rows = sum(live);
summary.rows_with_any_behaviour_difference = sum(anyDifference);
summary.differing_rows_by_signal = differing;
summary.aggregate_totals = totals;
summary.transitions = table2struct(transitionTable);
summary.by_configuration = table2struct(perConfiguration);
if strlength(opts.ClaimBoundary) == 0
    % 2026-08-12: 旧文の後半「firmware capture path does not currently deliver
    % the tensor layout the classifier expects」は E8/E13 で偽になった (機上推論
    % は 12/12 ビット一致で成立し, カメラも実フレームを返す). 残る真の限定は
    % 「この成果物の実行はホスト CPU であり, 機上の時間・電力は測っていない」.
    summary.claim_boundary = "The deployment artifact was executed on a host " + ...
        "CPU, not on Spresense; latency and power on the target are not " + ...
        "measured here. On-device inference itself is not open: E8 ran the " + ...
        "full-integer build on the board, and E19 replayed that build " + ...
        "through this same supervisor.";
else
    summary.claim_boundary = opts.ClaimBoundary;
end

writeJsonLocal(fullfile(resultsDir, "deployment_replay" + tag + ".json"), summary);

fprintf("[deploy] replaced %d live scores, max input shift %.6f\n", ...
    replaced, maxScoreShift);
fprintf("[deploy] %d of %d live rows differ in supervisor behaviour\n", ...
    sum(anyDifference), sum(live));
disp(transitionTable);
disp(perConfiguration);
closeQuiet("inspection_sf");
end

% ------------------------------------------------------------------------
function names = stateflowOutputNamesLocal()
names = ["q_image", "decision_margin", "fused_reject", "consume", ...
    "audit_record", "image_retained", "complete_retained", "damage_event", ...
    "human_review", "safe_termination", "transition_id", "selected_q", ...
    "selected_score", "selected_obs_id", "enqueue", "queue_len", ...
    "queue_overflow", "queue_sent_count", "queue_head_id", "ack_received", ...
    "ack_timeout", "ack_wins", "ack_processed", "timeout_processed", ...
    "queue_enqueued", "link_available", "link_state", "legacy_confidence", ...
    "legacy_reject", "active_family_id", "family_violation", ...
    "duplicate_tuple_violation", "state_id"];
end

function matrix = simulateModelLocal(model, inputData, outputNames)
nRows = size(inputData, 1);
external = timeseries(inputData, (0:nRows-1)');
simIn = Simulink.SimulationInput(model);
simIn = simIn.setExternalInput(external);
simIn = simIn.setModelParameter("StopTime", num2str(nRows-1), ...
    "SaveOutput", "on", "OutputSaveName", "yout", "SaveFormat", "Dataset", ...
    "ReturnWorkspaceOutputs", "on");
simOut = sim(simIn);
dataset = simOut.yout;
if dataset.numElements ~= numel(outputNames)
    error("isr:runDeploymentReplay:OutportCount", ...
        "Expected %d root outports, got %d", numel(outputNames), dataset.numElements);
end
matrix = zeros(nRows, numel(outputNames));
for k = 1:numel(outputNames)
    element = dataset{k};
    if string(element.Name) ~= outputNames(k)
        error("isr:runDeploymentReplay:OutportOrder", ...
            "yout element %d is '%s', expected '%s'", k, element.Name, outputNames(k));
    end
    matrix(:, k) = double(reshape(element.Values.Data, [], 1));
end
end

function writeJsonLocal(path, value)
text = jsonencode(value, "PrettyPrint", true);
fid = fopen(path, "w", "n", "UTF-8");
if fid < 0, error("Cannot write %s", path); end
cleanup = onCleanup(@() fclose(fid)); %#ok<NASGU>
fwrite(fid, text, "char");
end

function closeQuiet(model)
if bdIsLoaded(model), close_system(model, 0); end
end
