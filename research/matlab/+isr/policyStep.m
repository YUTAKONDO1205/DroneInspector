function [state, out] = policyStep(state, observation, config)
%POLICYSTEP Deterministic single-observation supervisor.
%   Guarantees implemented here:
%     * an observation id is consumed at most once;
%     * every consumed observation emits an audit record request;
%     * retry and fault counters saturate instead of wrapping;
%     * re-observation retains a real (q,score,id) tuple from the best-q frame
%       among those whose durable commit succeeded (metadata completeness is
%       reported separately by completeRetention and is not a selection test);
%     * the classification boundary delta and margin monitor are explicit.

arguments
    state
    observation (1,1) struct
    config (1,1) struct = struct()
end

cfg = normalizeConfig(config);
state = normalizeState(state);
obs = normalizeObservation(observation);
out = emptyOutput(state);

if state.safeTermination
    out.transition = "ALREADY_SAFE";
    out.reason = "SAFE_TERMINATION_LATCHED";
    return
end
if state.completed
    out.transition = "ALREADY_COMPLETED";
    out.reason = "PLAN_COMPLETE_LATCHED";
    return
end
if ~obs.configValid
    state.safeTermination = true;
    state.mode = "SAFE_TERMINATION";
    out.safeTermination = true;
    out.transition = "SAFE_CONFIG";
    out.reason = "CONFIG_INVALID";
    return
end
if obs.planComplete
    state.completed = true;
    state.mode = "COMPLETED";
    out.completed = true;
    out.transition = "COMPLETED";
    out.reason = "PLAN_COMPLETE";
    return
end

% The replay handshake: rows must advance monotonically.  A repeated row is
% ignored before any counter, record, or queue request can change.
if state.hasConsumed && obs.id <= state.lastConsumedId
    out.transition = "DUPLICATE_IGNORED";
    out.reason = "OBSERVATION_ALREADY_CONSUMED";
    return
end
state.hasConsumed = true;
state.lastConsumedId = obs.id;
state.consumedCount = satInc(state.consumedCount, intmax("uint32"));
state.auditCount = satInc(state.auditCount, intmax("uint32"));
out.consumed = true;
out.advance = true;
out.audit = true;
out.auditId = obs.id;

if ~obs.obsValid
    state.cameraFailCount = satInc(state.cameraFailCount, cfg.CMax);
    out.humanReview = true;
    out.reason = "CAPTURE_FAIL";
    if state.cameraFailCount >= cfg.CMax
        state.safeTermination = true;
        state.mode = "SAFE_TERMINATION";
        out.safeTermination = true;
        out.transition = "SAFE_CAPTURE";
    else
        state.mode = "OBSERVATION";
        out.transition = "CAPTURE_RETRY";
    end
    out.retryCount = state.reobsCount;
    out.cameraFailCount = state.cameraFailCount;
    return
end
state.cameraFailCount = uint16(0);

if ~obs.storageOk
    state.commitFailCount = satInc(state.commitFailCount, cfg.SMax);
    out.humanReview = true;
    out.reason = "STORAGE_FAIL";
    if state.commitFailCount >= cfg.SMax
        state.safeTermination = true;
        state.mode = "SAFE_TERMINATION";
        out.safeTermination = true;
        out.transition = "SAFE_STORAGE";
    else
        state.mode = "EVENT_RECORDING";
        out.transition = "STORAGE_RETRY";
    end
    out.commitFailCount = state.commitFailCount;
    out.retryCount = state.reobsCount;
    return
end
state.commitFailCount = uint16(0);
out.imageRetained = true;
out.metadataRetained = obs.metadataOk;
out.completeRetention = obs.metadataOk;
out.enqueue = true;              % every persisted audit record enters FIFO
out.queueEventId = obs.id;

% Keep the tuple, not independent maxima.  Ties preserve the earlier frame.
% This runs AFTER the durable commit, not before it: a frame whose commit
% failed returns above, so it can never become the tuple that re-observation
% carries forward.  Selecting one would name evidence that is not in the
% store.  Enforced by TestISRCore/everySelectionNamesACommittedObservation
% and witnessed by TestISRCore/uncommittedFrameNeverBecomesTheRetainedTuple.
if ~state.bestValid || obs.qImage > state.bestQ
    state.bestValid = true;
    state.bestQ = obs.qImage;
    state.bestScore = obs.score;
    state.bestObsId = obs.id;
end

decision = isr.monitorDecision(obs.score, cfg.delta, cfg.marginMin, ...
    obs.qImage, cfg.qMin, cfg.legacyTau);
out.classPositive = logical(decision.classPositive);
out.qualityReject = logical(decision.qualityReject);
out.marginReject = logical(decision.marginReject);
out.fusedReject = logical(decision.fusedReject);
out.decisionMargin = double(decision.decisionMargin);
out.legacyConfidence = double(decision.legacyConfidence);
out.legacyReject = logical(decision.legacyReject);

if ~obs.metadataOk
    out.humanReview = true;
    out.reason = "METADATA_MISSING";
end

if out.fusedReject
    if state.reobsCount < cfg.NMax
        state.reobsCount = satInc(state.reobsCount, cfg.NMax);
        state.mode = "REOBSERVATION";
        out.transition = "REOBSERVE";
        if out.qualityReject && out.marginReject
            out.reason = "QUALITY_AND_MARGIN";
        elseif out.qualityReject
            out.reason = "LOW_QUALITY";
        else
            out.reason = "LOW_DECISION_MARGIN";
        end
    else
        out.humanReview = true;
        state.mode = "OBSERVATION";
        out.transition = "ESCALATE";
        if strlength(out.reason) == 0
            out.reason = "RETRY_EXHAUSTED";
        end
        [state, out] = finalizePair(state, out);
        state.reobsCount = uint16(0);
    end
else
    if out.classPositive
        out.damageEvent = true;
        out.transition = "ACCEPT_POSITIVE";
        if strlength(out.reason) == 0
            out.reason = "POSITIVE_CLASSIFICATION";
        end
    else
        out.transition = "ACCEPT_NEGATIVE";
        if strlength(out.reason) == 0
            out.reason = "NEGATIVE_CLASSIFICATION";
        end
    end
    state.mode = "OBSERVATION";
    [state, out] = finalizePair(state, out);
    state.reobsCount = uint16(0);
end

out.retryCount = state.reobsCount;
out.cameraFailCount = state.cameraFailCount;
out.commitFailCount = state.commitFailCount;
out.safeTermination = state.safeTermination;
out.completed = state.completed;
end

function [state, out] = finalizePair(state, out)
if state.bestValid
    out.selectedValid = true;
    out.selectedQ = state.bestQ;
    out.selectedScore = state.bestScore;
    out.selectedObsId = state.bestObsId;
    state.lastSelectedQ = state.bestQ;
    state.lastSelectedScore = state.bestScore;
    state.lastSelectedObsId = state.bestObsId;
end
state.bestValid = false;
state.bestQ = -inf;
state.bestScore = NaN;
state.bestObsId = uint64(0);
end

function cfg = normalizeConfig(cfg)
defaults = struct("qMin", 0.98, "delta", 0.5, "marginMin", 0.498244, ...
    "legacyTau", 0.998244, "NMax", uint16(2), "CMax", uint16(3), ...
    "SMax", uint16(3));
names = fieldnames(defaults);
for k = 1:numel(names)
    if ~isfield(cfg, names{k})
        cfg.(names{k}) = defaults.(names{k});
    end
end
validateattributes(cfg.qMin, {'numeric'}, {'scalar', 'real', 'finite', '>=', 0, '<=', 1});
validateattributes(cfg.delta, {'numeric'}, {'scalar', 'real', 'finite', '>=', 0, '<=', 1});
validateattributes(cfg.marginMin, {'numeric'}, {'scalar', 'real', 'finite', '>=', 0, '<=', 1});
validateattributes(cfg.legacyTau, {'numeric'}, {'scalar', 'real', 'finite', '>=', 0.5, '<=', 1});
cfg.NMax = uint16(cfg.NMax);
cfg.CMax = uint16(cfg.CMax);
cfg.SMax = uint16(cfg.SMax);
if cfg.CMax == 0 || cfg.SMax == 0
    error("isr:policyStep:InvalidFaultLimit", "CMax and SMax must be positive.");
end
end

function obs = normalizeObservation(obs)
defaults = struct("id", uint64(1), "qImage", 1, "score", 0, ...
    "obsValid", true, "storageOk", true, "metadataOk", true, ...
    "configValid", true, "planComplete", false);
names = fieldnames(defaults);
for k = 1:numel(names)
    if ~isfield(obs, names{k})
        obs.(names{k}) = defaults.(names{k});
    end
end
obs.id = uint64(obs.id);
validateattributes(obs.qImage, {'numeric'}, {'scalar', 'real', 'finite', '>=', 0, '<=', 1});
validateattributes(obs.score, {'numeric'}, {'scalar', 'real', 'finite', '>=', 0, '<=', 1});
obs.qImage = double(obs.qImage);
obs.score = double(obs.score);
obs.obsValid = logical(obs.obsValid);
obs.storageOk = logical(obs.storageOk);
obs.metadataOk = logical(obs.metadataOk);
obs.configValid = logical(obs.configValid);
obs.planComplete = logical(obs.planComplete);
end

function state = normalizeState(state)
if isempty(state)
    state = struct( ...
        "mode", "OBSERVATION", ...
        "hasConsumed", false, ...
        "lastConsumedId", uint64(0), ...
        "consumedCount", uint32(0), ...
        "auditCount", uint32(0), ...
        "reobsCount", uint16(0), ...
        "cameraFailCount", uint16(0), ...
        "commitFailCount", uint16(0), ...
        "safeTermination", false, ...
        "completed", false, ...
        "bestValid", false, ...
        "bestQ", -inf, ...
        "bestScore", NaN, ...
        "bestObsId", uint64(0), ...
        "lastSelectedQ", NaN, ...
        "lastSelectedScore", NaN, ...
        "lastSelectedObsId", uint64(0));
end
end

function out = emptyOutput(state)
out = struct( ...
    "transition", "NONE", "reason", "", ...
    "consumed", false, "advance", false, ...
    "audit", false, "auditId", uint64(0), ...
    "damageEvent", false, "humanReview", false, ...
    "enqueue", false, "queueEventId", uint64(0), ...
    "classPositive", false, "qualityReject", false, ...
    "marginReject", false, "fusedReject", false, ...
    "decisionMargin", NaN, "legacyConfidence", NaN, ...
    "legacyReject", false, "imageRetained", false, ...
    "metadataRetained", false, "completeRetention", false, ...
    "selectedValid", false, "selectedQ", NaN, ...
    "selectedScore", NaN, "selectedObsId", uint64(0), ...
    "retryCount", state.reobsCount, ...
    "cameraFailCount", state.cameraFailCount, ...
    "commitFailCount", state.commitFailCount, ...
    "safeTermination", state.safeTermination, ...
    "completed", state.completed);
end

function value = satInc(value, limit)
if value < limit
    value = value + cast(1, "like", value);
end
end
