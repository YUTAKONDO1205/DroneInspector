function summary = runStateflowEquivalence(resultsDir)
%RUNSTATEFLOWEQUIVALENCE Replay the recorded campaign through the Stateflow model.
%   The stimulus is not regenerated.  runSimulinkFaultCampaign already wrote
%   every root input it applied to inspection_mil.slx into
%   results/mil_stimulus_index.csv and every root outport it observed into
%   results/mil_yout_trace.csv.  This function drives inspection_sf.slx with
%   the identical recorded stimulus and compares all 32 shared outports at
%   every model step.
%
%   The comparison target is therefore the recorded execution of the
%   MATLAB Function implementation, not a re-derivation of it.

arguments
    resultsDir (1,1) string = ""
end

matlabDir = fileparts(mfilename("fullpath"));
if strlength(resultsDir) == 0
    resultsDir = fullfile(matlabDir, "results");
end
addpath(matlabDir);

stimulusPath = fullfile(resultsDir, "mil_stimulus_index.csv");
tracePath = fullfile(resultsDir, "mil_yout_trace.csv");
for p = [stimulusPath, tracePath]
    if ~isfile(p)
        error("isr:runStateflowEquivalence:MissingEvidence", ...
            "%s not found; run runSimulinkFaultCampaign first.", p);
    end
end

stimulus = readtable(stimulusPath, "TextType", "string");
trace = readtable(tracePath, "TextType", "string");
assert(height(stimulus) == height(trace), ...
    "stimulus and trace row counts differ (%d vs %d)", ...
    height(stimulus), height(trace));

inputColumns = ["frame_id", "lap_var", "rms_contrast", "clip_frac", ...
    "damage_score", "delta", "margin_min", "obs_valid", "storage_ok", ...
    "metadata_ok", "u_ge", "ack_pulse", "ack_timeout_pulse", "queue_max", ...
    "p_gb", "p_bg", "reset", "family_episode_id"];
inputData = zeros(height(stimulus), numel(inputColumns));
for k = 1:numel(inputColumns)
    inputData(:, k) = double(stimulus.(inputColumns(k)));
end

sharedOutputs = ["q_image", "decision_margin", "fused_reject", "consume", ...
    "audit_record", "image_retained", "complete_retained", "damage_event", ...
    "human_review", "safe_termination", "transition_id", "selected_q", ...
    "selected_score", "selected_obs_id", "enqueue", "queue_len", ...
    "queue_overflow", "queue_sent_count", "queue_head_id", "ack_received", ...
    "ack_timeout", "ack_wins", "ack_processed", "timeout_processed", ...
    "queue_enqueued", "link_available", "link_state", "legacy_confidence", ...
    "legacy_reject", "active_family_id", "family_violation", ...
    "duplicate_tuple_violation"];
recorded = zeros(height(trace), numel(sharedOutputs));
for k = 1:numel(sharedOutputs)
    recorded(:, k) = double(trace.(sharedOutputs(k)));
end

modelPath = fullfile(matlabDir, "models", "inspection_sf.slx");
buildStateflowSupervisor(modelPath);
load_system(modelPath);
cleanup = onCleanup(@() closeModelQuiet("inspection_sf"));
set_param("inspection_sf", "SimulationCommand", "update");

allOutputs = [sharedOutputs, "state_id"];
actual = simulateStateflowModel("inspection_sf", inputData, allOutputs);

tolerance = zeros(1, numel(sharedOutputs));
continuous = ["q_image", "decision_margin", "selected_q", "selected_score", ...
    "legacy_confidence"];
for name = continuous
    tolerance(sharedOutputs == name) = 2e-12;
end

mismatchBySignal = struct();
maxAbsBySignal = struct();
totalMismatches = 0;
for k = 1:numel(sharedOutputs)
    difference = abs(actual(:, k) - recorded(:, k));
    bad = ~isfinite(difference) | difference > tolerance(k);
    field = char(sharedOutputs(k));
    mismatchBySignal.(field) = sum(bad);
    maxAbsBySignal.(field) = max(difference);
    totalMismatches = totalMismatches + sum(bad);
end

stateId = actual(:, end);
isReset = logical(double(stimulus.is_reset));
liveState = stateId(~isReset);
stateNames = ["NORMAL_INSPECTION", "REOBSERVATION", "CAPTURE_RECOVERY", ...
    "STORAGE_RECOVERY", "SAFE_TERMINATION"];
occupancy = zeros(1, 5);
for k = 1:5
    occupancy(k) = sum(liveState == k);
end
assert(sum(occupancy) == numel(liveState), ...
    "state_id contains a value outside 1..5");

% Cross-check: the state the chart reports must agree with the transition
% identifier produced by the model on the same step.
transitionId = actual(:, sharedOutputs == "transition_id");
expectedState = zeros(size(transitionId));
expectedState(transitionId == 2) = 3;
expectedState(transitionId == 3) = 5;
expectedState(transitionId == 4) = 4;
expectedState(transitionId == 5) = 5;
expectedState(transitionId == 6) = 2;
expectedState(ismember(transitionId, [7 8 9])) = 1;
checkRows = ~isReset & ismember(transitionId, [2 3 4 5 6 7 8 9]);
stateTransitionDisagreements = sum(stateId(checkRows) ~= expectedState(checkRows));

occupancyTable = table(stateNames(:), occupancy(:), ...
    occupancy(:) / numel(liveState), ...
    'VariableNames', {'state', 'live_steps', 'fraction'});
writetable(occupancyTable, fullfile(resultsDir, "stateflow_state_occupancy.csv"));

perConfiguration = table();
configurations = unique(stimulus.configuration(~isReset));
for c = 1:numel(configurations)
    for k = 1:5
        rows = ~isReset & stimulus.configuration == configurations(c);
        perConfiguration = [perConfiguration; table(configurations(c), ...
            stateNames(k), sum(stateId(rows) == k), ...
            'VariableNames', {'configuration', 'state', 'live_steps'})]; %#ok<AGROW>
    end
end
writetable(perConfiguration, ...
    fullfile(resultsDir, "stateflow_state_occupancy_by_configuration.csv"));

chartInfo = stateflowChartInventory("inspection_sf");

summary = struct();
summary.schemaVersion = "1.0";
summary.generatedUtc = char(datetime("now", "TimeZone", "UTC", ...
    "Format", "yyyy-MM-dd'T'HH:mm:ss'Z'"));
summary.model = string(modelPath);
summary.model_sha256 = fileSha256Local(modelPath);
summary.supervisor_implementation = "Stateflow chart";
summary.reference_trace = string(tracePath);
summary.reference_implementation = "MATLAB Function block (inspection_mil.slx)";
summary.compared_outports = numel(sharedOutputs);
summary.compared_rows = size(actual, 1);
summary.live_rows = numel(liveState);
summary.reset_rows = sum(isReset);
summary.total_mismatches = totalMismatches;
summary.mismatches_by_signal = mismatchBySignal;
summary.max_abs_error_by_signal = maxAbsBySignal;
summary.state_transition_disagreements = stateTransitionDisagreements;
summary.stateflow = chartInfo;
summary.state_occupancy = table2struct(occupancyTable);
summary.claim_boundary = "Equivalence is established against the recorded " + ...
    "execution of the MATLAB Function supervisor on one fixed stimulus. " + ...
    "It is not a proof of equivalence for unseen inputs, and no code " + ...
    "generation, SIL, or on-device execution is performed.";

writeJsonLocal(fullfile(resultsDir, "stateflow_equivalence.json"), summary);

fprintf("[stateflow] %d rows x %d shared outports, mismatches=%d\n", ...
    size(actual, 1), numel(sharedOutputs), totalMismatches);
fprintf("[stateflow] chart: %d states, %d transitions, %d junctions\n", ...
    chartInfo.states, chartInfo.transitions, chartInfo.junctions);
disp(occupancyTable);
clear cleanup
closeModelQuiet("inspection_sf");
end

% ------------------------------------------------------------------------
function matrix = simulateStateflowModel(model, inputData, outputNames)
nRows = size(inputData, 1);
time = (0:nRows-1)';
external = timeseries(inputData, time);
simIn = Simulink.SimulationInput(model);
simIn = simIn.setExternalInput(external);
simIn = simIn.setModelParameter("StopTime", num2str(nRows-1), ...
    "SaveOutput", "on", "OutputSaveName", "yout", "SaveFormat", "Dataset", ...
    "ReturnWorkspaceOutputs", "on");
simOut = sim(simIn);
dataset = simOut.yout;
if dataset.numElements ~= numel(outputNames)
    error("isr:runStateflowEquivalence:OutportCount", ...
        "Expected %d root outports, got %d", numel(outputNames), dataset.numElements);
end
matrix = zeros(nRows, numel(outputNames));
for k = 1:numel(outputNames)
    element = dataset{k};
    if string(element.Name) ~= outputNames(k)
        error("isr:runStateflowEquivalence:OutportOrder", ...
            "yout element %d is '%s', expected '%s'", k, element.Name, outputNames(k));
    end
    data = reshape(element.Values.Data, [], 1);
    if numel(data) ~= nRows
        error("isr:runStateflowEquivalence:OutportRows", ...
            "Outport %s has %d rows, expected %d", outputNames(k), numel(data), nRows);
    end
    matrix(:, k) = double(data);
end
end

function info = stateflowChartInventory(model)
root = sfroot;
machine = root.find("-isa", "Stateflow.Machine", "Name", char(model));
chart = machine.find("-isa", "Stateflow.Chart");
chart = chart(arrayfun(@(c) contains(string(c.Path), "Stateflow Supervisor"), chart));
if isempty(chart)
    error("isr:runStateflowEquivalence:NoChart", "Stateflow chart not found.");
end
chart = chart(1);
states = chart.find("-isa", "Stateflow.State");
transitions = chart.find("-isa", "Stateflow.Transition");
junctions = chart.find("-isa", "Stateflow.Junction");
info = struct( ...
    "chart_path", string(chart.Path), ...
    "action_language", string(chart.ActionLanguage), ...
    "update_method", string(chart.ChartUpdate), ...
    "states", numel(states), ...
    "transitions", numel(transitions), ...
    "junctions", numel(junctions), ...
    "state_names", string(arrayfun(@(s) string(s.Name), states)));
end

function value = fileSha256Local(path)
fid = fopen(path, "r");
if fid < 0, error("Cannot read %s", path); end
cleanup = onCleanup(@() fclose(fid)); %#ok<NASGU>
bytes = fread(fid, Inf, "*uint8");
md = java.security.MessageDigest.getInstance("SHA-256");
md.update(bytes);
digest = typecast(md.digest(), "uint8");
value = lower(string(reshape(dec2hex(digest, 2).', 1, [])));
end

function writeJsonLocal(path, value)
text = jsonencode(value, "PrettyPrint", true);
fid = fopen(path, "w", "n", "UTF-8");
if fid < 0, error("Cannot write %s", path); end
cleanup = onCleanup(@() fclose(fid)); %#ok<NASGU>
fwrite(fid, text, "char");
end

function closeModelQuiet(model)
if bdIsLoaded(model)
    close_system(model, 0);
end
end
