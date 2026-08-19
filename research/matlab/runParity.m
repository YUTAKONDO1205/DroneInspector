function summary = runParity(resultsDir)
%RUNPARITY Cross-check Python results and compare delta=0.30/0.50 in MATLAB.
%   The decision-margin threshold is selected post hoc to consume no more
%   clean observations than the fixed q gate (62/1000 in the current data).
%   This is a parity/sensitivity experiment, not an unbiased performance
%   estimate; the JSON records that limitation explicitly.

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

[joint, sourceInfo] = isr.loadJointTable();
isClean = joint.condition == "clean";
isDegraded = ~isClean;
qualityReject = joint.q_image < 0.98;
targetCleanCount = sum(qualityReject & isClean);

deltas = [0.30; 0.50];
n = numel(deltas);
delta = zeros(n,1);
margin_min = zeros(n,1);
n_degraded_positive = zeros(n,1);
n_miss = zeros(n,1);
gate_caught = zeros(n,1);
margin_caught = zeros(n,1);
fused_caught = zeros(n,1);
gate_clean_count = zeros(n,1);
margin_clean_count = zeros(n,1);
gate_clean_pct = zeros(n,1);
margin_clean_pct = zeros(n,1);
gate_degraded_pct = zeros(n,1);
margin_degraded_pct = zeros(n,1);
legacy_applicable = false(n,1);
legacy_tau = repmat(0.998244,n,1);
legacy_caught = nan(n,1);
legacy_clean_count = nan(n,1);
legacy_clean_pct = nan(n,1);
legacy_degraded_pct = nan(n,1);
legacy_union_caught = nan(n,1);

for k = 1:n
    delta(k) = deltas(k);
    margins = abs(joint.damage_score - delta(k));
    margin_min(k) = thresholdWithinBudget(margins(isClean), targetCleanCount);
    marginReject = margins < margin_min(k);
    miss = isDegraded & joint.label == 1 & joint.damage_score < delta(k);

    n_degraded_positive(k) = sum(isDegraded & joint.label == 1);
    n_miss(k) = sum(miss);
    gate_caught(k) = sum(miss & qualityReject);
    margin_caught(k) = sum(miss & marginReject);
    fused_caught(k) = sum(miss & (qualityReject | marginReject));
    gate_clean_count(k) = sum(qualityReject & isClean);
    margin_clean_count(k) = sum(marginReject & isClean);
    gate_clean_pct(k) = 100 * mean(qualityReject(isClean));
    margin_clean_pct(k) = 100 * mean(marginReject(isClean));
    gate_degraded_pct(k) = 100 * mean(qualityReject(isDegraded));
    margin_degraded_pct(k) = 100 * mean(marginReject(isDegraded));

    d = isr.monitorDecision(joint.damage_score, delta(k), margin_min(k), ...
        joint.q_image, 0.98, legacy_tau(k));
    legacy_applicable(k) = d.legacyApplicable;
    if legacy_applicable(k)
        legacy = d.legacyReject;
        legacy_caught(k) = sum(miss & legacy);
        legacy_clean_count(k) = sum(legacy & isClean);
        legacy_clean_pct(k) = 100 * mean(legacy(isClean));
        legacy_degraded_pct(k) = 100 * mean(legacy(isDegraded));
        legacy_union_caught(k) = sum(miss & (qualityReject | legacy));
    end
end

parity = table(delta, margin_min, n_degraded_positive, n_miss, ...
    gate_caught, margin_caught, fused_caught, gate_clean_count, ...
    margin_clean_count, gate_clean_pct, margin_clean_pct, ...
    gate_degraded_pct, margin_degraded_pct, legacy_applicable, legacy_tau, ...
    legacy_caught, legacy_clean_count, legacy_clean_pct, ...
    legacy_degraded_pct, legacy_union_caught);
writetable(parity, fullfile(resultsDir, "parity.csv"));

% Cross-language q_image reconstruction from the saved primitive metrics.
analysisResults = fullfile(workspaceRoot, "_analysis_and_design", "results");
componentPath = fullfile(analysisResults, "components_1000.csv");
calibrationPath = fullfile(analysisResults, "quality_calibration.json");
componentParity = struct("available", false, "rows", 0, "maxAbsError", NaN);
if isfile(componentPath) && isfile(calibrationPath)
    components = readtable(componentPath, "TextType", "string", ...
        "VariableNamingRule", "preserve");
    calibration = jsondecode(fileread(calibrationPath));
    [qRecomputed, ~] = isr.qualityScore(components.lap_var, ...
        components.rms_contrast, components.clip_frac, ...
        calibration.normalization_reference);
    componentParity.available = true;
    componentParity.rows = height(components);
    componentParity.maxAbsError = max(abs(qRecomputed - components.q_image_recomputed));
end

row30 = find(abs(parity.delta - 0.3) < 1e-12, 1);
row50 = find(abs(parity.delta - 0.5) < 1e-12, 1);
checks = struct( ...
    "delta030Miss88", parity.n_miss(row30) == 88, ...
    "delta030Gate82", parity.gate_caught(row30) == 82, ...
    "delta030Margin81", parity.margin_caught(row30) == 81, ...
    "delta030Union87", parity.fused_caught(row30) == 87, ...
    "delta030CleanGate62", parity.gate_clean_count(row30) == 62, ...
    "delta030CleanMargin62", parity.margin_clean_count(row30) == 62, ...
    "delta030DegradedMargin205875", ...
        abs(parity.margin_degraded_pct(row30)-20.5875) < 5e-9, ...
    "miss125", parity.n_miss(row50) == 125, ...
    "gate116", parity.gate_caught(row50) == 116, ...
    "legacy117", parity.legacy_caught(row50) == 117, ...
    "legacyUnion124", parity.legacy_union_caught(row50) == 124, ...
    "cleanBudget62", parity.legacy_clean_count(row50) == 62, ...
    "legacyDegraded2755", abs(parity.legacy_degraded_pct(row50)-27.55) < 5e-9, ...
    "marginEqualsLegacy", parity.margin_caught(row50) == parity.legacy_caught(row50) ...
        && parity.margin_clean_count(row50) == parity.legacy_clean_count(row50), ...
    "qualityEquationParity", componentParity.available ...
        && componentParity.maxAbsError < 1e-12);
checkValues = cell2mat(struct2cell(checks));
if ~all(checkValues)
    error("isr:runParity:ReferenceMismatch", ...
        "One or more MATLAB/Python parity checks failed.");
end

summary = struct();
summary.schemaVersion = "1.1";
summary.generatedUtc = char(datetime("now", "TimeZone", "UTC", ...
    "Format", "yyyy-MM-dd'T'HH:mm:ss'Z'"));
summary.definition = struct( ...
    "classification", "positive iff score >= delta", ...
    "primaryOutputMonitor", "abs(score-delta) < margin_min", ...
    "inputMonitor", "q_image < 0.98", ...
    "fusion", "quality_reject OR margin_reject", ...
    "legacy", "max(score,1-score) < 0.998244; applicable only at delta=0.5", ...
    "thresholdSelection", "post-hoc on all 1000 clean rows; largest strict threshold not exceeding the gate's 62-row clean budget", ...
    "interpretation", "cross-language parity and delta sensitivity only; not held-out performance");
summary.source = sourceInfo;
summary.componentParity = componentParity;
summary.pythonReference = struct("delta", 0.5, "miss", 125, ...
    "gateCaught", 116, "legacyCaught", 117, "legacyUnionCaught", 124, ...
    "cleanCount", 62, "legacyDegradedPct", 27.55);
summary.regressionReference = struct( ...
    "delta030", struct("delta", 0.3, "miss", 88, "gateCaught", 82, ...
        "marginCaught", 81, "unionCaught", 87, "cleanGateCount", 62, ...
        "cleanMarginCount", 62, "marginDegradedPct", 20.5875), ...
    "delta050", struct("delta", 0.5, "miss", 125, "gateCaught", 116, ...
        "marginCaught", 117, "unionCaught", 124, "cleanGateCount", 62, ...
        "cleanMarginCount", 62, "marginDegradedPct", 27.55));
summary.checks = checks;
summary.rows = table2struct(parity);
writeJson(fullfile(resultsDir, "parity_summary.json"), summary);

fprintf("[parity] delta=0.30: miss=%d gate=%d margin=%d union=%d clean_gate=%d clean_margin=%d degraded_margin=%.4f%%\n", ...
    parity.n_miss(row30), parity.gate_caught(row30), ...
    parity.margin_caught(row30), parity.fused_caught(row30), ...
    parity.gate_clean_count(row30), parity.margin_clean_count(row30), ...
    parity.margin_degraded_pct(row30));
fprintf("[parity] delta=0.50: miss=%d gate=%d margin=%d legacy=%d union=%d clean_gate=%d clean_margin=%d degraded_margin=%.4f%%\n", ...
    parity.n_miss(row50), parity.gate_caught(row50), ...
    parity.margin_caught(row50), parity.legacy_caught(row50), ...
    parity.legacy_union_caught(row50), parity.gate_clean_count(row50), ...
    parity.margin_clean_count(row50), parity.margin_degraded_pct(row50));
fprintf("[parity] q_image max abs error = %.3g\n", componentParity.maxAbsError);
end

function threshold = thresholdWithinBudget(values, targetCount)
values = sort(double(values(:)));
candidates = unique([0; values; 1 + eps(1)]);
counts = arrayfun(@(x) sum(values < x), candidates);
eligible = find(counts <= targetCount);
if isempty(eligible)
    threshold = 0;
    return
end
bestCount = max(counts(eligible));
best = eligible(counts(eligible) == bestCount);
threshold = candidates(best(end));
end

function writeJson(path, value)
text = jsonencode(value, "PrettyPrint", true);
fid = fopen(path, "w", "n", "UTF-8");
if fid < 0, error("isr:runParity:WriteFailed", "Cannot write %s", path); end
cleanup = onCleanup(@() fclose(fid));
fwrite(fid, text, "char");
end
