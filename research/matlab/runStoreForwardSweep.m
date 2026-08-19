function summary = runStoreForwardSweep(resultsDir)
%RUNSTOREFORWARDSWEEP Measure evidence retention against link unavailability.
%   The observation stream is held fixed: columns 1-10, 17 and 18 of the
%   recorded campaign stimulus (frame ID, V, C, clipped fraction, score,
%   delta, margin, capture/storage/metadata flags, reset and episode ID) are
%   replayed unchanged, so every configuration generates exactly the same
%   evidence records.  Only the link and queue columns are regenerated.
%
%   Four evidence-handling policies are compared on identical records.  The
%   arms are crossed over two factors -- queueing and acknowledgement -- so
%   the queue effect is separable from the cost of the ACK protocol:
%
%                   | no acknowledgement | acknowledgement required
%     --------------+--------------------+-------------------------
%     no buffer     | NOQ                | NOQACK
%     bounded FIFO  | (not defined)      | SF8, SF16
%
%     SF16    bounded store-and-forward FIFO, Qmax = 16; the head leaves only
%             on ack_received, so delivery is ACK-gated.
%     SF8     bounded store-and-forward FIFO, Qmax = 8, same ACK gate.
%     NOQ     send-on-generation with no buffer and no acknowledgement; a
%             record produced while the link is down is lost.  Derived from
%             the same simulation as SF16 by counting steps where enqueue and
%             link_available are simultaneously true.
%     NOQACK  send-on-generation with no buffer but the SAME acknowledgement
%             requirement the buffered policies must satisfy: a record counts
%             as delivered only if enqueue and ack_received hold in the same
%             step, and an unacknowledged record is lost because there is no
%             queue to retry from.  ack_received is the model's own
%             link_available AND ack_pulse signal -- the identical signal that
%             gates the FIFO head -- so NOQACK consumes the identical link
%             trace AND the identical ACK trace as SF8/SF16.
%
%   NOQ alone confounds two changes at once (removing the queue and removing
%   the ACK wait), so a buffered-vs-NOQ delivery comparison cannot attribute
%   its sign to the queue.  NOQACK is the ACK-matched baseline that isolates
%   it.  For both unbuffered arms nothing is ever held on board, so their
%   retention and delivery are the same quantity.
%
%   Target stationary unavailability rho is imposed on the Gilbert-Elliott
%   link by pGB = k*rho, pBG = k*(1-rho) with k = 0.20, which fixes the
%   stationary bad-state probability at rho while keeping burst structure
%   comparable across sweep points.  rho = 1 uses the absorbing setting
%   pGB = 1, pBG = 0 already used by the permanent-outage campaign.
%
%   Everything here is a modeled link and a modeled record.  No payload is
%   written, no radio is exercised, and no field measurement is claimed.

arguments
    resultsDir (1,1) string = ""
end

matlabDir = fileparts(mfilename("fullpath"));
if strlength(resultsDir) == 0
    resultsDir = fullfile(matlabDir, "results");
end
addpath(matlabDir);

stimulusPath = fullfile(resultsDir, "mil_stimulus_index.csv");
if ~isfile(stimulusPath)
    error("isr:runStoreForwardSweep:MissingStimulus", ...
        "%s not found; run runSimulinkFaultCampaign first.", stimulusPath);
end
stimulus = readtable(stimulusPath, "TextType", "string");

baseColumns = ["frame_id", "lap_var", "rms_contrast", "clip_frac", ...
    "damage_score", "delta", "margin_min", "obs_valid", "storage_ok", ...
    "metadata_ok", "u_ge", "ack_pulse", "ack_timeout_pulse", "queue_max", ...
    "p_gb", "p_bg", "reset", "family_episode_id"];
baseInput = zeros(height(stimulus), numel(baseColumns));
for k = 1:numel(baseColumns)
    baseInput(:, k) = double(stimulus.(baseColumns(k)));
end
isReset = logical(double(stimulus.is_reset));
trialIndex = double(stimulus.trial_index);
configuration = stimulus.configuration;

outputNames = stateflowOutputNames();
modelPath = fullfile(matlabDir, "models", "inspection_sf.slx");
if ~isfile(modelPath)
    buildStateflowSupervisor(modelPath);
end
load_system(modelPath);
cleanup = onCleanup(@() closeQuiet("inspection_sf")); %#ok<NASGU>
set_param("inspection_sf", "SimulationCommand", "update");

rhoGrid = [0, 0.25, 0.50, 0.75, 1.00];
queueSizes = [16, 8];
kRate = 0.20;
ackProbability = 0.85;

rows = table();
crossCheck = struct("performed", false, "rho", 0.5, "queue_max", 16, ...
    "mismatches", NaN);

for q = 1:numel(queueSizes)
    for r = 1:numel(rhoGrid)
        rho = rhoGrid(r);
        queueMax = queueSizes(q);
        [pGB, pBG] = linkParameters(rho, kRate);

        stream = RandStream("mt19937ar", "Seed", ...
            20260828 + 1000 * r + 10 * q);
        input = baseInput;
        input(:, 11) = rand(stream, height(stimulus), 1);
        ackDraw = rand(stream, height(stimulus), 1) < ackProbability;
        input(:, 12) = double(ackDraw);
        input(:, 13) = double(~ackDraw);
        input(:, 14) = queueMax;
        input(:, 15) = pGB;
        input(:, 16) = pBG;
        input(isReset, 11:13) = 0;

        output = simulateModelLocal("inspection_sf", input, outputNames);

        enqueue = output(:, outputNames == "enqueue");
        linkAvailable = output(:, outputNames == "link_available");
        ackReceived = output(:, outputNames == "ack_received");
        overflow = output(:, outputNames == "queue_overflow");
        sentCount = output(:, outputNames == "queue_sent_count");
        queueLen = output(:, outputNames == "queue_len");

        live = ~isReset;
        generated = sum(enqueue(live));
        refused = sum(overflow(live));
        deliveredNoQueue = sum(enqueue(live) & linkAvailable(live));
        % ACK-matched unbuffered baseline: same link trace, same ACK trace,
        % same acknowledgement requirement as the buffered arms, but with no
        % queue to retry from.  ack_received is link_available AND ack_pulse,
        % the identical signal that releases the FIFO head.
        deliveredNoQueueAck = sum(enqueue(live) & ackReceived(live));
        realisedUnavailability = 1 - mean(linkAvailable(live));

        % The ACK gate can only remove deliveries relative to the unmatched
        % baseline; a violation would mean ack_received is not a subset of
        % link_available and the arms would not be matched.
        if deliveredNoQueueAck > deliveredNoQueue
            error("isr:runStoreForwardSweep:AckNotMatched", ...
                "ACK-matched baseline delivered %d > unmatched %d at rho=%.2f", ...
                deliveredNoQueueAck, deliveredNoQueue, rho);
        end

        % Per-trial terminal values: queue_sent_count and queue_len are
        % cleared by the reset sample at the head of every trial.
        lastRow = lastLiveRowPerTrial(trialIndex, isReset);
        delivered = sum(sentCount(lastRow));
        residual = sum(queueLen(lastRow));

        conservation = generated - (delivered + residual + refused);

        perConfiguration = struct();
        for cfg = ["delta_030", "delta_050"]
            mask = live & configuration == cfg;
            maskLast = lastRow(configuration(lastRow) == cfg);
            perConfiguration.(cfg) = struct( ...
                "generated", sum(enqueue(mask)), ...
                "delivered", sum(sentCount(maskLast)), ...
                "residual", sum(queueLen(maskLast)), ...
                "refused", sum(overflow(mask)), ...
                "delivered_no_queue", sum(enqueue(mask) & linkAvailable(mask)), ...
                "delivered_no_queue_ack", sum(enqueue(mask) & ackReceived(mask)));
        end

        rows = [rows; table(string(sprintf("SF%d", queueMax)), queueMax, rho, ...
            pGB, pBG, realisedUnavailability, generated, delivered, residual, ...
            refused, deliveredNoQueue, deliveredNoQueueAck, ...
            (delivered + residual) / generated, delivered / generated, ...
            deliveredNoQueue / generated, deliveredNoQueueAck / generated, ...
            refused / generated, conservation, ...
            perConfiguration.delta_030.generated, ...
            perConfiguration.delta_030.delivered + perConfiguration.delta_030.residual, ...
            perConfiguration.delta_050.generated, ...
            perConfiguration.delta_050.delivered + perConfiguration.delta_050.residual, ...
            'VariableNames', {'policy', 'queue_max', 'target_unavailability', ...
            'p_gb', 'p_bg', 'realised_unavailability', 'records_generated', ...
            'records_delivered', 'records_residual', 'records_refused', ...
            'records_delivered_no_queue', 'records_delivered_no_queue_ack', ...
            'retention_store_forward', ...
            'delivery_store_forward', 'retention_no_queue', ...
            'retention_no_queue_ack', ...
            'loss_store_forward', 'conservation_residual', ...
            'generated_delta030', 'retained_delta030', ...
            'generated_delta050', 'retained_delta050'})]; %#ok<AGROW>

        fprintf("[sfwd] Qmax=%2d rho=%.2f realised=%.4f generated=%d " + ...
            "SF retained=%d (%.4f) SF delivered=%d (%.4f) " + ...
            "NOQ delivered=%d (%.4f) NOQACK delivered=%d (%.4f) refused=%d\n", ...
            queueMax, rho, realisedUnavailability, generated, ...
            delivered + residual, (delivered + residual) / generated, ...
            delivered, delivered / generated, ...
            deliveredNoQueue, deliveredNoQueue / generated, ...
            deliveredNoQueueAck, deliveredNoQueueAck / generated, refused);

        if queueMax == 16 && abs(rho - 0.50) < 1e-12
            crossCheck = runCrossCheck(matlabDir, input, output, outputNames);
        end
    end
end

writetable(rows, fullfile(resultsDir, "store_forward_sweep.csv"));

conservationViolations = sum(rows.conservation_residual ~= 0);
if conservationViolations ~= 0
    error("isr:runStoreForwardSweep:Conservation", ...
        "%d sweep points violate generated = delivered + residual + refused.", ...
        conservationViolations);
end

summary = struct();
summary.schemaVersion = "1.0";
summary.generatedUtc = char(datetime("now", "TimeZone", "UTC", ...
    "Format", "yyyy-MM-dd'T'HH:mm:ss'Z'"));
summary.model = string(modelPath);
summary.supervisor_implementation = "Stateflow chart";
summary.stimulus = string(stimulusPath);
summary.stimulus_rows = height(stimulus);
summary.live_rows = sum(~isReset);
summary.observation_stream = "columns 1-10, 17, 18 replayed unchanged " + ...
    "from the recorded campaign so record generation is identical at every " + ...
    "sweep point";
summary.link_model = sprintf( ...
    "Gilbert-Elliott, pGB=%.2f*rho, pBG=%.2f*(1-rho); rho=1 uses pGB=1, pBG=0", ...
    kRate, kRate);
summary.ack_model = sprintf( ...
    "ack pulse ~ Bernoulli(%.2f) independent of queue state, ANDed with link availability inside the model; timeout is its complement", ...
    ackProbability);
summary.policies = struct( ...
    "SF16", "bounded FIFO, Qmax=16; head released on ack_received", ...
    "SF8", "bounded FIFO, Qmax=8; head released on ack_received", ...
    "NOQ", "send-on-generation, no buffer, NO acknowledgement; derived " + ...
        "from the SF run by counting steps with enqueue and link_available " + ...
        "both true", ...
    "NOQACK", "send-on-generation, no buffer, acknowledgement REQUIRED; " + ...
        "counted as steps with enqueue and ack_received both true. " + ...
        "ack_received is the same link_available AND ack_pulse signal that " + ...
        "gates the FIFO head, so this arm is matched to SF8/SF16 on the " + ...
        "link trace, the ACK trace and the acknowledgement requirement, " + ...
        "and differs from them only by the absence of the queue");
summary.factorial_design = "2x2 over {no buffer, bounded FIFO} x " + ...
    "{no acknowledgement, acknowledgement required}, with the buffered/no-ACK " + ...
    "cell undefined because a FIFO head needs an ACK to be released. " + ...
    "NOQ vs SF changes two factors at once; NOQACK vs SF changes only the queue.";
summary.conservation_check = "records_generated = records_delivered + " + ...
    "records_residual + records_refused holds at every sweep point";
summary.conservation_violations = conservationViolations;
summary.cross_check = crossCheck;
summary.rows = table2struct(rows);
summary.claim_boundary = "Modeled link, modeled queue, modeled record. " + ...
    "No payload is serialised, no filesystem write or radio transmission is " + ...
    "exercised, and no field communication trial is claimed.";

writeJsonLocal(fullfile(resultsDir, "store_forward_sweep.json"), summary);
disp(rows(:, ["policy", "target_unavailability", "realised_unavailability", ...
    "retention_store_forward", "delivery_store_forward", ...
    "retention_no_queue", "retention_no_queue_ack", "loss_store_forward"]));
closeQuiet("inspection_sf");
end

% ------------------------------------------------------------------------
function [pGB, pBG] = linkParameters(rho, kRate)
if rho >= 1
    pGB = 1.0; pBG = 0.0;
elseif rho <= 0
    pGB = 0.0; pBG = 1.0;
else
    pGB = kRate * rho;
    pBG = kRate * (1 - rho);
end
end

function lastRow = lastLiveRowPerTrial(trialIndex, isReset)
liveRows = find(~isReset);
liveTrials = trialIndex(liveRows);
changePoint = [diff(liveTrials) ~= 0; true];
lastRow = liveRows(changePoint);
end

function report = runCrossCheck(matlabDir, input, referenceOutput, outputNames)
%RUNCROSSCHECK Confirm the MATLAB Function model matches on new stimulus.
milPath = fullfile(matlabDir, "models", "inspection_mil.slx");
if ~isfile(milPath)
    report = struct("performed", false, "reason", "inspection_mil.slx absent");
    return
end
load_system(milPath);
milNames = outputNames(1:end-1);   % inspection_mil has no state_id outport
milOutput = simulateModelLocal("inspection_mil", input, milNames);
difference = abs(milOutput - referenceOutput(:, 1:numel(milNames)));
tolerance = zeros(1, numel(milNames));
for name = ["q_image", "decision_margin", "selected_q", "selected_score", ...
        "legacy_confidence"]
    tolerance(milNames == name) = 2e-12;
end
bad = difference > repmat(tolerance, size(difference, 1), 1);
report = struct("performed", true, "rho", 0.5, "queue_max", 16, ...
    "mismatches", sum(bad(:)), ...
    "note", "Stateflow and MATLAB Function supervisors compared on the " + ...
        "sweep stimulus, which is not the stimulus used for the full " + ...
        "equivalence replay");
closeQuiet("inspection_mil");
end

function names = stateflowOutputNames()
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
    error("isr:runStoreForwardSweep:OutportCount", ...
        "Expected %d root outports, got %d", numel(outputNames), dataset.numElements);
end
matrix = zeros(nRows, numel(outputNames));
for k = 1:numel(outputNames)
    element = dataset{k};
    if string(element.Name) ~= outputNames(k)
        error("isr:runStoreForwardSweep:OutportOrder", ...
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
