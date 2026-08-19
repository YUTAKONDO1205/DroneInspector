function summary = runFlightLoop(resultsDir)
%RUNFLIGHTLOOP Independent MATLAB oracle for the E6 flight-in-the-loop experiment.
%   The primary implementation is _flight_sil/tools/flight_loop.py.  This file is a
%   deliberately separate re-implementation in another language, written against the
%   same specification, so that every published E6 aggregate can be checked the way
%   E1 and E4 are checked: two implementations must agree step by step or the result
%   is withdrawn.
%
%   What is imported and what is re-derived:
%     imported  the measured blur-response surface (blur_response_concrete.csv),
%               and the stimulus (flight_loop_stimulus.csv: station order and the
%               body-rate draw), because MATLAB cannot reproduce numpy's PCG64;
%     re-derived  the manoeuvre model, the smear in pixels, the decision latency,
%               the patch actually imaged by a hold-in-place re-capture, the
%               supervisor decision (through isr.monitorDecision, the paper's own
%               function), the retained tuple, and all time accounting.
%
%   Writes matlab/results/flight_loop_oracle.csv (per-station trace) and
%   flight_loop_oracle_summary.json.  Compare with
%   _flight_sil/tools/compare_flight_oracle.py.

arguments
    resultsDir (1,1) string = ""
end

matlabDir = fileparts(mfilename("fullpath"));
workspaceRoot = fileparts(matlabDir);
if strlength(resultsDir) == 0
    resultsDir = fullfile(matlabDir, "results");
end
if ~isfolder(resultsDir), mkdir(resultsDir); end
addpath(matlabDir);

silDir = fullfile(workspaceRoot, "_flight_sil", "results");
surfacePath = fullfile(silDir, "blur_response_concrete.csv");
stimulusPath = fullfile(silDir, "flight_loop_stimulus.csv");
if ~isfile(surfacePath)
    error("isr:runFlightLoop:MissingSurface", "not found: %s", surfacePath);
end
if ~isfile(stimulusPath)
    error("isr:runFlightLoop:MissingStimulus", "not found: %s", stimulusPath);
end

% ---- constants, mirroring _supplementary/drone_deployment/03 -----------------
P = struct( ...
    "GSD", 2.203e-3, "gatePx", 227, "dS", 0.75, ...
    "aDec", 1.0, "aAcc", 1.0, "tauV", 0.30, ...
    "vRes", 0.110132, ...
    "tIllum", 0.200, "aB", 0.5, ...
    "tExpNom", 0.010, "tExp1px", 3.67e-3, "tExpPhoton", 1.57e-3, ...
    "tRead", 0.020, "tFmt", 0.005, "tQ", 3.865e-3, ...
    "tLogic", 0.001, "tPub", 0.002, ...
    "tInfM7", 0.5917, "tInfNPU", 0.01557, ...
    "qMin", 0.98, "nMax", 2, "vMin", 0.20, ...
    "blurMin", 1, "blurMax", 40);
% omega_res is derived (v_res/d_s), matching 03 line 213, not its rounded print.
P.omegaRes = P.vRes / P.dS;
P.gateExtent = P.gatePx * P.GSD;
P.stationSpacing = P.gateExtent;

% ---- the measured surface as a lookup matrix --------------------------------
surf = readtable(surfacePath, "TextType", "string", "VariableNamingRule", "preserve");
uids = unique(surf.uid);
uids = sort(uids);
nPatch = numel(uids);
levels = (P.blurMin:P.blurMax)';
qMat = nan(nPatch, numel(levels));
sMat = nan(nPatch, numel(levels));
labVec = -ones(nPatch, 1);
[~, patchIdx] = ismember(surf.uid, uids);
lvIdx = surf.blur_px - P.blurMin + 1;
keep = lvIdx >= 1 & lvIdx <= numel(levels);
lin = sub2ind(size(qMat), patchIdx(keep), lvIdx(keep));
qMat(lin) = surf.q_image(keep);
sMat(lin) = surf.damage_score(keep);
labVec(patchIdx(keep)) = surf.label(keep);
if any(isnan(qMat(:))) || any(isnan(sMat(:)))
    error("isr:runFlightLoop:SurfaceHoles", ...
        "surface has %d holes; expected %dx%d complete", ...
        sum(isnan(qMat(:))), nPatch, numel(levels));
end

stim = readtable(stimulusPath, "TextType", "string", "VariableNamingRule", "preserve");
% Python exports 0-based patch indices into its own sorted uid list; the sort is
% identical here, so add one for MATLAB indexing and verify the uid round-trips.
order = double(stim.patch) + 1;
if ~isequal(uids(order), stim.uid)
    error("isr:runFlightLoop:OrderMismatch", ...
        "stimulus patch indices do not resolve to the stimulus uids");
end
if ~isequal(labVec(order), double(stim.label))
    error("isr:runFlightLoop:LabelMismatch", "stimulus labels disagree with the surface");
end
omega = double(stim.omega);
nStations = height(stim);

% ---- arms and configurations ------------------------------------------------
arms = struct( ...
    "name", {"FIXED_0.30", "FIXED_0.60", "PA_1_1", "TEXP_1PX_0.60"}, ...
    "mode", {"fixed", "fixed", "reactive", "fixed"}, ...
    "vMax", {0.30, 0.60, 1.00, 0.60}, ...
    "expA", {0, 0, 1, 0}, ...
    "expB", {0, 0, 1, 0}, ...
    "holdK", {0, 0, 0, 0}, ...
    "tExp", {P.tExpNom, P.tExpNom, P.tExpNom, P.tExp1px});

delta = 0.30;
marginMin = 0.298584;
tau = P.tRead + P.tExpNom + P.tFmt + P.tQ + P.tInfM7 + P.tLogic + P.tPub;

rows = table();
summaryRows = table();

for k = 1:numel(arms)
    arm = arms(k);
    % tau is charged on the frame's own exposure, so a short-exposure arm has a
    % marginally shorter latency; recompute rather than reuse.
    tauArm = arm.tExp + P.tRead + P.tFmt + P.tQ + P.tInfM7 + P.tLogic + P.tPub;

    v = arm.vMax;
    holdLeft = 0;
    elapsed = 0;
    captures = 0; reobs = 0; episodes = 0; escalations = 0;
    accPos = 0; accNeg = 0; silentMiss = 0;
    misattributed = 0; decidedOther = 0; identityLost = 0; damageLost = 0;
    blurSum = 0;

    for i = 1:nStations
        patch = order(i);
        man = manoeuvreLocal(v, P);
        [L, exactPx] = smearLocal(v, omega(i), arm.tExp, P);
        curQ = qMat(patch, L - P.blurMin + 1);
        curS = sMat(patch, L - P.blurMin + 1);
        curPatch = patch;
        captures = captures + 1;
        blurSum = blurSum + exactPx;

        bestQ = curQ; bestS = curS; bestPatch = patch;
        episodeReobs = 0; identityBroken = false;
        dB = v * tauArm + man.xStop;
        overlap = max(0, 1 - dB / P.gateExtent);

        while episodeReobs < P.nMax
            d = isr.monitorDecision(curS, delta, marginMin, curQ, P.qMin);
            if ~d.fusedReject
                break
            end
            episodeReobs = episodeReobs + 1;
            reobs = reobs + 1;
            if overlap >= 0.5
                imaged = patch;
            else
                imaged = order(min(i + 1, nStations));
                identityBroken = true;
            end
            [Lr, exactR] = smearLocal(P.vRes, P.omegaRes, arm.tExp, P);
            curQ = qMat(imaged, Lr - P.blurMin + 1);
            curS = sMat(imaged, Lr - P.blurMin + 1);
            curPatch = imaged;
            captures = captures + 1;
            blurSum = blurSum + exactR;
            if curQ > bestQ
                bestQ = curQ; bestS = curS; bestPatch = imaged;
            end
        end

        if episodeReobs > 0
            episodes = episodes + 1;
            elapsed = elapsed + man.excess + episodeReobs * (P.tIllum + tauArm);
            if identityBroken
                identityLost = identityLost + 1;
            end
            holdLeft = arm.holdK;
        end

        dFinal = isr.monitorDecision(curS, delta, marginMin, curQ, P.qMin);
        escalated = dFinal.fusedReject;
        label = labVec(patch);
        if bestPatch ~= patch, misattributed = misattributed + 1; end
        if curPatch ~= patch, decidedOther = decidedOther + 1; end

        if escalated
            escalations = escalations + 1;
        else
            if dFinal.classPositive
                accPos = accPos + 1;
            else
                accNeg = accNeg + 1;
                if label == 1
                    silentMiss = silentMiss + 1;
                    if curPatch ~= patch
                        damageLost = damageLost + 1;
                    end
                end
            end
        end

        elapsed = elapsed + P.stationSpacing / v;
        rows = [rows; table(string(arm.name), i, patch, label, v, omega(i), L, ...
            exactPx, curQ, curS, bestQ, bestS, episodeReobs, ...
            double(identityBroken), overlap, dB, double(escalated), elapsed, ...
            'VariableNames', {'arm', 'station', 'patch', 'label', 'v', 'omega', ...
            'blur_px', 'blur_px_exact', 'q', 's', 'retained_q', 'retained_s', ...
            'reobs', 'identity_broken', 'overlap', 'd_b_m', 'escalated', ...
            'elapsed_s'})]; %#ok<AGROW>

        [v, holdLeft] = nextSpeedLocal(arm, curQ, curS, holdLeft, P);
    end

    summaryRows = [summaryRows; table(string(arm.name), delta, tauArm, ...
        nStations, captures, reobs, episodes, escalations, accPos, accNeg, ...
        silentMiss, misattributed, decidedOther, identityLost, damageLost, ...
        elapsed, blurSum / captures, ...
        'VariableNames', {'arm', 'delta', 'tau_s', 'stations', 'captures', ...
        'reobservations', 'reobs_episodes', 'escalations', 'accepted_positive', ...
        'accepted_negative', 'silent_miss', 'misattributed_records', ...
        'decided_on_other_patch', 'identity_lost_episodes', ...
        'damage_lost_to_identity', 'elapsed_s', 'mean_blur_px'})]; %#ok<AGROW>
end

writetable(rows, fullfile(resultsDir, "flight_loop_oracle.csv"));
writetable(summaryRows, fullfile(resultsDir, "flight_loop_oracle_summary.csv"));

summary = struct( ...
    "generated", string(datetime("now", "Format", "uuuu-MM-dd'T'HH:mm:ss")), ...
    "matlabVersion", string(version), ...
    "surface", struct("file", "blur_response_concrete.csv", "patches", nPatch, ...
                      "levels", numel(levels)), ...
    "stations", nStations, "delta", delta, "marginMin", marginMin, ...
    "gateExtent_m", P.gateExtent, "tau_M7_s", tau, ...
    "arms", struct("name", {summaryRows.arm}, "elapsed_s", {summaryRows.elapsed_s}));
fid = fopen(fullfile(resultsDir, "flight_loop_oracle_summary.json"), "w");
fwrite(fid, jsonencode(summary, "PrettyPrint", true));
fclose(fid);

fprintf("runFlightLoop: %d stations x %d arms -> %s\n", nStations, numel(arms), ...
    fullfile(resultsDir, "flight_loop_oracle.csv"));
disp(summaryRows);
end

% -----------------------------------------------------------------------------

function m = manoeuvreLocal(v, P)
if v <= P.vRes
    m = struct("v", v, "v1", v, "tDec", 0, "tSettle", 0, "xStop", 0, ...
        "tAcc", v / P.aAcc, "xAcc", v * v / (2 * P.aAcc), "excess", 0);
    return
end
v1 = min(P.aDec * P.tauV, v);
tDec = (v - v1) / P.aDec;
tSettle = P.tauV * log(v1 / P.vRes);
xStop = (v * v - v1 * v1) / (2 * P.aDec) + P.tauV * (v1 - P.vRes);
tAcc = v / P.aAcc;
xAcc = v * v / (2 * P.aAcc);
m = struct("v", v, "v1", v1, "tDec", tDec, "tSettle", tSettle, "xStop", xStop, ...
    "tAcc", tAcc, "xAcc", xAcc, ...
    "excess", (tDec + tSettle - xStop / v) + (tAcc - xAcc / v));
end

function [L, exactPx] = smearLocal(v, omega, tExp, P)
exactPx = (v * tExp + P.dS * omega * tExp) / P.GSD;
L = min(P.blurMax, max(P.blurMin, round(exactPx)));
end

function [vNext, holdLeft] = nextSpeedLocal(arm, q, s, holdLeft, P)
if arm.mode == "fixed"
    vNext = arm.vMax; holdLeft = 0; return
end
if holdLeft > 0
    vNext = P.vMin; holdLeft = holdLeft - 1; return
end
vNext = arm.vMax * (q ^ arm.expA) * ((1 - s) ^ arm.expB);
vNext = min(arm.vMax, max(P.vMin, vNext));
holdLeft = 0;
end
